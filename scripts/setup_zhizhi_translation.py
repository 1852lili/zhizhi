"""Download the English-to-Chinese Argos package into this project."""

from __future__ import annotations

import sys
from pathlib import Path
from dotenv import load_dotenv

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
load_dotenv(root / ".env")
from src.shared.zhizhi_translation import TranslationUnavailable, translate_texts

import argostranslate.package  # noqa: E402


def main() -> None:
    sample = "This is a research paper."
    try:
        result = translate_texts([sample])
    except TranslationUnavailable:
        pass
    else:
        print("英译中模型和分句模型已就绪。", result[0])
        return
    argostranslate.package.update_package_index()
    package = next(
        (item for item in argostranslate.package.get_available_packages()
         if item.from_code == "en" and item.to_code == "zh"),
        None,
    )
    if package is None:
        raise RuntimeError("没有在 Argos 索引中找到英译中语言包。")
    print("正在下载英译中语言包…", flush=True)
    argostranslate.package.install_from_path(package.download())
    print("英译中模型和分句模型已就绪。", translate_texts([sample])[0], flush=True)


if __name__ == "__main__":
    main()
