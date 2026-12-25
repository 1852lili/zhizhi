from __future__ import annotations

import csv
import json
from html.parser import HTMLParser
from pathlib import Path


class PatentPageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.mode: str | None = None
        self.buffer: list[str] = []
        self.description: list[str] = []
        self.claims: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = dict(attrs).get("class", "") or ""
        if "description-paragraph" in classes:
            self.mode = "description"
            self.buffer = []
        elif "claim-text" in classes:
            self.mode = "claim"
            self.buffer = []

    def handle_endtag(self, tag: str) -> None:
        if self.mode is None:
            return
        text = "".join(self.buffer).strip()
        if text:
            target = self.description if self.mode == "description" else self.claims
            target.append(text)
        self.mode = None
        self.buffer = []

    def handle_data(self, data: str) -> None:
        if self.mode is not None:
            self.buffer.append(data)


def extract(html_path: Path) -> tuple[str, str]:
    parser = PatentPageParser()
    parser.feed(html_path.read_text(encoding="utf-8"))
    description = "\n".join(parser.description)
    claims = "\n".join(parser.claims)
    return description, claims


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    source_path = root / "data" / "cn_battery_thermal_real.csv"
    data_path = root / "data" / "cn_battery_thermal_real_full.csv"
    html_dir = root / "data" / "fulltext"
    rows = list(csv.DictReader(source_path.open(encoding="utf-8-sig", newline="")))
    for row in rows:
        description, claims = extract(html_dir / f"{row['publication_number']}.html")
        row["description"] = description
        row["claims"] = claims
        row["fulltext_file"] = f"data/fulltext/{row['publication_number']}.pdf"

    fields = list(rows[0])
    with data_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)

    report = {
        row["publication_number"]: {
            "description_chars": len(row["description"]),
            "claims_chars": len(row["claims"]),
            "fulltext_file": row["fulltext_file"],
        }
        for row in rows
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
