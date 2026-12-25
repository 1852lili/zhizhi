"""Fetch real EP patent records from the official EPO Linked Open Data service.

This script is intentionally conservative: it uses the public linked-data API for
light, reproducible collection and records the EPO resource URL for every row.
"""

from __future__ import annotations

import argparse
import csv
import time
from email.utils import parsedate_to_datetime
from pathlib import Path
from xml.etree import ElementTree

import requests

SPARQL_ENDPOINT = "https://data.epo.org/linked-data/query"
PATENT_NS = "http://data.epo.org/linked-data/def/patent/"


def build_query(ipc_prefix: str, row_limit: int) -> str:
    ipc_uri_prefix = ipc_prefix.replace("/", "-")
    return f"""
PREFIX patent: <{PATENT_NS}>
PREFIX vcard: <http://www.w3.org/2006/vcard/ns#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
SELECT DISTINCT ?pub ?number ?date ?title ?kind ?ipc
WHERE {{
  ?pub a patent:Publication ;
       patent:publicationAuthority <http://data.epo.org/linked-data/id/st3/EP> ;
       patent:publicationNumber ?number ;
       patent:publicationDate ?date ;
       patent:publicationKind ?kind ;
       patent:titleOfInvention ?title ;
       patent:classificationIPCInventive ?ipc .
  FILTER(STRSTARTS(STR(?ipc), "http://data.epo.org/linked-data/def/ipc/{ipc_uri_prefix}"))
  FILTER(lang(?title) = "en")
  FILTER(?date >= "2018-01-01"^^xsd:date)
  FILTER(STRENDS(STR(?kind), "_A1") || STRENDS(STR(?kind), "_A2"))
}}
LIMIT {row_limit}
"""


def sparql_bindings(query: str, timeout: int = 90) -> list[dict]:
    response = requests.get(
        SPARQL_ENDPOINT,
        params={"query": query, "format": "application/sparql-results+json"},
        timeout=timeout,
        headers={"User-Agent": "PatentMind-MVP/0.1 (educational research)"},
    )
    response.raise_for_status()
    return response.json()["results"]["bindings"]


def value(binding: dict, key: str) -> str:
    return binding.get(key, {}).get("value", "").strip()


def as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def resource_details(uri: str) -> dict:
    url = uri.replace("http://data.epo.org", "https://data.epo.org") + ".json"
    response = requests.get(
        url,
        timeout=45,
        headers={"User-Agent": "PatentMind-MVP/0.1 (educational research)"},
    )
    response.raise_for_status()
    return response.json()["result"]["primaryTopic"]


def names_from_vcards(value) -> list[str]:
    return sorted({item.get("fn", "").strip() for item in as_list(value) if item.get("fn", "").strip()})


def iso_date(value: str) -> str:
    if not value:
        return ""
    try:
        return parsedate_to_datetime(value).date().isoformat()
    except (TypeError, ValueError):
        return value[:10]


def text_from_xml(xml_url: str) -> tuple[str, str]:
    if not xml_url:
        return "", ""
    response = requests.get(
        xml_url,
        timeout=45,
        headers={"User-Agent": "PatentMind-MVP/0.1 (educational research)"},
    )
    response.raise_for_status()
    root = ElementTree.fromstring(response.content)

    def collect(tag: str) -> str:
        candidates = []
        for node in root.iter():
            if node.tag.split("}")[-1].lower() != tag:
                continue
            lang = (node.attrib.get("lang") or node.attrib.get("language") or "").lower()
            if lang and lang not in {"en", "eng"}:
                continue
            text = " ".join(" ".join(node.itertext()).split())
            if text:
                candidates.append(text)
        return " ".join(dict.fromkeys(candidates))

    return collect("abstract"), collect("claim")


def collect_records(ipc_prefix: str, limit: int, fetch_fulltext: bool = True) -> list[dict]:
    bindings = sparql_bindings(build_query(ipc_prefix, max(limit * 6, 100)))
    grouped: dict[str, dict] = {}
    for binding in bindings:
        number = value(binding, "number")
        kind_uri = value(binding, "kind")
        kind = kind_uri.rsplit("_", 1)[-1] if kind_uri else "A1"
        publication_number = f"EP{number}{kind}"
        record = grouped.setdefault(
            publication_number,
            {
                "publication_number": publication_number,
                "title": value(binding, "title"),
                "abstract": "",
                "claims": "",
                "applicants": "",
                "inventors": "",
                "application_date": "",
                "publication_date": value(binding, "date"),
                "ipc_codes": set(),
                "legal_status": "EPO公开记录（当前法律状态未核验）",
                "citations": "",
                "family_id": "",
                "source_url": value(binding, "pub"),
                "source_type": "EPO Linked Open Data",
                "representations": [],
            },
        )
        ipc = value(binding, "ipc").rsplit("/", 1)[-1].replace("-", "/")
        if ipc:
            record["ipc_codes"].add(ipc)

    records = sorted(grouped.values(), key=lambda row: row["publication_date"], reverse=True)[:limit]
    for index, record in enumerate(records, start=1):
        try:
            details = resource_details(record["source_url"])
            record["applicants"] = ";".join(names_from_vcards(details.get("applicantVC")))
            record["inventors"] = ";".join(names_from_vcards(details.get("inventorVC")))
            application = details.get("application") or {}
            record["application_date"] = iso_date(application.get("filingDate", ""))
            record["representations"] = as_list(details.get("representation"))
            classifications = as_list(details.get("classificationIPCInventive"))
            for item in classifications:
                if isinstance(item, dict):
                    label = item.get("label", "")
                else:
                    label = str(item).rsplit("/", 1)[-1].replace("-", "/")
                if label:
                    record["ipc_codes"].add(label.replace(" ", ""))
        except requests.RequestException:
            pass
        if fetch_fulltext:
            xml_urls = [url for url in record["representations"] if url.lower().endswith(".xml")]
            if xml_urls:
                try:
                    record["abstract"], record["claims"] = text_from_xml(xml_urls[0])
                except (requests.RequestException, ElementTree.ParseError):
                    pass
                time.sleep(0.12)
        record.pop("representations")
        if not record["abstract"]:
            record["abstract"] = record["title"]
        record["ipc_codes"] = ";".join(sorted(item for item in record["ipc_codes"] if item))
        record["source_url"] = record["source_url"].replace("http://", "https://")
        print(f"[{index}/{len(records)}] {record['publication_number']} {record['title'][:70]}")
    return records


def write_csv(records: list[dict], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "publication_number",
        "title",
        "abstract",
        "claims",
        "applicants",
        "inventors",
        "application_date",
        "publication_date",
        "ipc_codes",
        "legal_status",
        "citations",
        "family_id",
        "source_url",
        "source_type",
    ]
    with output.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(records)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ipc", default="H01M10/6", help="IPC prefix, e.g. H01M10/6")
    parser.add_argument("--limit", type=int, default=40)
    parser.add_argument("--output", type=Path, default=Path("data/epo_battery_thermal.csv"))
    parser.add_argument("--no-fulltext", action="store_true")
    args = parser.parse_args()
    records = collect_records(args.ipc, args.limit, fetch_fulltext=not args.no_fulltext)
    if not records:
        raise SystemExit("No EPO records found for the selected IPC prefix.")
    write_csv(records, args.output)
    print(f"Saved {len(records)} official EPO records to {args.output}")


if __name__ == "__main__":
    main()
