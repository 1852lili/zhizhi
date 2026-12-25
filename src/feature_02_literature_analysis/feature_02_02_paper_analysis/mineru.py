"""Local MinerU adapter used by the paper-analysis service.

MinerU owns document layout recognition. This module keeps the application
contract small and stable: parse a local PDF, preserve the original MinerU
artifacts, and return only metadata/relative asset names to the API.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


class MineruParseError(RuntimeError):
    """Raised when MinerU is unavailable or cannot parse a PDF."""


def _mineru_command() -> str:
    configured = os.getenv("MINERU_KIT")
    if configured:
        return configured
    scripts = Path(sys.executable).resolve().parent
    candidate = scripts / ("mineru-kit.exe" if os.name == "nt" else "mineru-kit")
    if candidate.is_file():
        return str(candidate)
    found = shutil.which("mineru-kit")
    if found:
        return found
    raise MineruParseError("未找到 MinerU，请先安装 mineru>=4.0,<5。")


def _first_file(root: Path, name: str) -> Path | None:
    direct = root / name
    if direct.is_file():
        return direct
    matches = list(root.rglob(name))
    return matches[0] if matches else None


def parse_pdf(pdf_path: Path, output_dir: Path, *, pages: str = "all", tier: str = "flash",
              progress=None, diagnostic=None) -> dict:
    """Parse a PDF with local MinerU and preserve its generated artifacts."""
    pdf_path = Path(pdf_path).resolve()
    output_dir = Path(output_dir).resolve()
    if not pdf_path.is_file() or pdf_path.suffix.lower() != ".pdf":
        raise MineruParseError("待解析文件不存在或不是 PDF。")
    output_dir.mkdir(parents=True, exist_ok=True)
    marker = output_dir / "parse_manifest.json"
    if marker.is_file():
        try:
            cached = json.loads(marker.read_text(encoding="utf-8"))
            if cached.get("status") == "completed" and not cached.get("assets"):
                assets = []
                for path in output_dir.rglob("*"):
                    if not path.is_file() or path.name == marker.name:
                        continue
                    suffix = path.suffix.lower()
                    if suffix not in {".md", ".json", ".html", ".csv", ".png", ".jpg", ".jpeg", ".webp"}:
                        continue
                    folder = "图片与图表" if suffix in {".png", ".jpg", ".jpeg", ".webp"} else "表格" if "tables" in path.parts else "解析文件"
                    assets.append({"path": path.relative_to(output_dir).as_posix(), "name": path.name, "folder": folder})
                if any(asset['name'] in {'markdown.md', 'structured_content.json'} for asset in assets):
                    cached['assets'] = assets
                    marker.write_text(json.dumps(cached, ensure_ascii=False, indent=2), encoding="utf-8")
            if cached.get("status") == "completed" and cached.get("assets") and all((output_dir / asset['path']).is_file() for asset in cached['assets']):
                if diagnostic:
                    diagnostic('INFO', 'mineru', '复用已保存的 MinerU 解析产物。')
                return cached
        except (OSError, ValueError):
            pass

    if progress:
        progress('extracting')
    command = [
        _mineru_command(),
        "parse",
        str(pdf_path),
        "-o",
        str(output_dir),
        "-f",
        "zip",
        "--pages",
        pages,
        "--tier",
        tier,
        "--ocr-mode",
        os.getenv("MINERU_OCR_MODE", "auto"),
    ]
    timeout = int(os.getenv("MINERU_TIMEOUT_SECONDS", "900"))
    with tempfile.TemporaryDirectory(prefix="zhizhi-mineru-") as temp_dir:
        command[command.index("-o") + 1] = temp_dir
        try:
            completed = subprocess.run(
                command,
                check=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        except FileNotFoundError as exc:
            raise MineruParseError("MinerU 命令不存在，请检查安装。") from exc
        except subprocess.TimeoutExpired as exc:
            if diagnostic:
                diagnostic('ERROR', 'mineru', f'MinerU 解析超时（阈值 {timeout} 秒）。')
            raise MineruParseError(f"MinerU 解析超时（>{timeout} 秒）。") from exc
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or exc.stdout or "未知错误").strip()[-1200:]
            if diagnostic:
                diagnostic('ERROR', 'mineru', f'MinerU 退出码 {exc.returncode}。{detail}')
            raise MineruParseError(f"MinerU 解析失败：{detail}") from exc

        archives = list(Path(temp_dir).glob("*.zip"))
        if not archives:
            raise MineruParseError("MinerU 未生成解析结果压缩包。")
        with zipfile.ZipFile(archives[0]) as archive:
            archive.extractall(output_dir)

    markdown = _first_file(output_dir, "markdown.md")
    middle_json = _first_file(output_dir, "middle_json.json")
    structured = _first_file(output_dir, "structured_content.json")
    if not markdown and not structured:
        raise MineruParseError("MinerU 结果中没有找到 Markdown 或结构化内容。")

    image_files = sorted(
        path for path in output_dir.rglob("*")
        if path.is_file() and "images" in path.relative_to(output_dir).parts
        and path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
    )
    table_dir = output_dir / "tables"
    table_dir.mkdir(exist_ok=True)
    if structured:
        try:
            parsed_data = json.loads(structured.read_text(encoding="utf-8"))
            found_tables = []
            def collect(value):
                if isinstance(value, dict):
                    if str(value.get("type", "")).lower() in {"table", "table_body"}:
                        content = next((value.get(key) for key in ("html", "table_body", "text", "content") if isinstance(value.get(key), str)), None)
                        if content:
                            found_tables.append(content)
                    for child in value.values():
                        collect(child)
                elif isinstance(value, list):
                    for child in value:
                        collect(child)
            collect(parsed_data)
            for index, content in enumerate(dict.fromkeys(found_tables), 1):
                (table_dir / f"table-{index:02d}.md").write_text(content, encoding="utf-8")
        except (OSError, ValueError, RecursionError):
            pass
    assets = []
    for path in (markdown, middle_json, structured):
        if path and path.is_file():
            assets.append({"path": path.relative_to(output_dir).as_posix(), "folder": "解析文件", "name": path.name})
    for path in image_files:
        assets.append({"path": path.relative_to(output_dir).as_posix(), "folder": "图片与图表", "name": path.name})
    for path in sorted(table_dir.glob("*")):
        if path.is_file() and path.suffix.lower() in {".md", ".html", ".csv"}:
            assets.append({"path": path.relative_to(output_dir).as_posix(), "folder": "表格", "name": path.name})
    package_path = output_dir / "mineru_output.zip"
    manifest = {
        "status": "completed",
        "engine": "MinerU",
        "version": "4.x",
        "source": pdf_path.name,
        "markdown": markdown.relative_to(output_dir).as_posix() if markdown else None,
        "middleJson": middle_json.relative_to(output_dir).as_posix() if middle_json else None,
        "structuredContent": structured.relative_to(output_dir).as_posix() if structured else None,
        "images": len(image_files),
        "tables": len([asset for asset in assets if asset["folder"] == "表格"]),
        "assets": assets,
        "package": package_path.name,
        "stdout": completed.stdout[-1000:],
    }
    marker.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    with zipfile.ZipFile(package_path, "w", compression=zipfile.ZIP_DEFLATED) as package:
        for path in output_dir.rglob("*"):
            if path.is_file() and path.name != package_path.name:
                package.write(path, path.relative_to(output_dir).as_posix())
    return manifest
