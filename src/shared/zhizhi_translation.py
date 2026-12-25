"""Local English-to-Chinese translation for search result display."""

from __future__ import annotations

import logging
import os
import re
import shutil
import tempfile
from collections import Counter
from functools import lru_cache
from pathlib import Path
from threading import Lock

ROOT = Path(__file__).resolve().parents[2]
# CTranslate2/SentencePiece on Windows may reject non-ASCII model paths.
DEFAULT_RUNTIME = Path(os.environ.get("LOCALAPPDATA", str(ROOT))) / "ZhizhiTranslate" if os.name == "nt" else ROOT / ".argos-runtime"
RUNTIME = Path(os.environ.get("ZHIZHI_TRANSLATION_DIR", str(DEFAULT_RUNTIME)))
os.environ.setdefault("XDG_DATA_HOME", str(RUNTIME / "data"))
os.environ.setdefault("XDG_CONFIG_HOME", str(RUNTIME / "config"))
os.environ.setdefault("XDG_CACHE_HOME", str(RUNTIME / "cache"))
os.environ.setdefault("ARGOS_CHUNK_TYPE", "MINISBD")

_lock = Lock()
_translator = None

# Domain terms are protected before machine translation and restored afterwards.
# This keeps core research terminology stable without calling a large model.
GLOSSARY = {
    "human pose and action recognition": "人体姿态与动作识别",
    "hand gesture recognition systems": "手势识别系统",
    "multimodal machine learning applications": "多模态机器学习应用",
    "advanced neural network applications": "先进神经网络应用",
    "video analysis and summarization": "视频分析与摘要生成",
    "context-aware activity recognition systems": "上下文感知活动识别系统",
    "weakly-supervised temporal action localization": "弱监督时序动作定位",
    "weakly supervised temporal action localization": "弱监督时序动作定位",
    "fully supervised temporal action localization": "全监督时序动作定位",
    "human pose": "人体姿态",
    "hand gesture recognition": "手势识别",
    "multimodal machine learning": "多模态机器学习",
    "context-aware": "上下文感知",
    "activity recognition": "活动识别",
    "video summarization": "视频摘要生成",
    "temporal action proposal generation": "时间动作提案生成",
    "temporal action localization": "时序动作定位",
    "temporal activity detection": "时间动作检测",
    "temporal action detection": "时间动作检测",
    "action proposal generation": "动作提案生成",
    "boundary-matching": "边界匹配",
    "boundary matching": "边界匹配",
    "untrimmed videos": "未剪辑视频",
    "untrimmed video": "未剪辑视频",
    "video understanding": "视频理解",
    "action recognition": "动作识别",
    "self-attention": "自注意力",
    "multi-scale": "多尺度",
    "transformers": "Transformer",
    "transformer": "Transformer",
}


class TranslationUnavailable(RuntimeError):
    """The optional local Argos model is not installed."""


_PROTECTED_TERM = re.compile(
    r'(?i:\b(?:' + '|'.join(re.escape(term) for term in sorted(GLOSSARY, key=len, reverse=True))
    + r')\b)|\b[A-Z][A-Z0-9-]{1,}\b'
)
_TOKEN = re.compile(r'Z\s*Z\s*T\s*E\s*R\s*M\s*(\d+)\s*Z\s*Z', re.I)
_TOKEN_PREFIX = re.compile(r'Z\s*Z\s*T\s*E\s*R\s*M', re.I)
_TAL_TRANSLITERATION = re.compile(r'\b(?:temporal|timoral) action locali[sz]ation\b|\b(?:temporal|timoral) action location\b', re.I)


def _prepare_packages(settings):
    """Reuse the Windows installation or stage the bundled model outside the Chinese project path."""
    packages = settings.package_dirs
    bundled_data = ROOT / ".argos-runtime" / "data" / "argos-translate"
    detector = settings.data_dir / "minisbd" / "en.onnx"
    source = bundled_data / "minisbd" / "en.onnx"
    if not detector.exists() and source.is_file():
        detector.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=detector.parent) as tmp:
            staged = Path(tmp) / detector.name
            shutil.copyfile(source, staged)
            staged.replace(detector)
    local = RUNTIME / "data" / "argos-translate" / "packages"
    if local.is_dir() and local not in packages:
        packages.append(local)
    if any((p / "model" / "model.bin").is_file()
           for folder in packages for p in folder.glob("translate-en_zh*")):
        return
    bundled = bundled_data / "packages"
    model = next((p for p in bundled.glob("translate-en_zh*")
                  if (p / "model" / "model.bin").is_file()), None)
    if model is None:
        return
    local.mkdir(parents=True, exist_ok=True)
    target = local / model.name
    if not target.exists():
        # Keep incomplete copies outside the directory scanned by Argos.
        with tempfile.TemporaryDirectory(dir=local.parent) as tmp:
            staged = Path(tmp) / model.name
            shutil.copytree(model, staged)
            try:
                staged.rename(target)
            except FileExistsError:
                pass  # Another server finished installing the same package.
    if local not in packages:
        packages.append(local)


def warmup_translation():
    """Run real inference once so the first paper reuses a loaded model."""
    try:
        with _lock:
            _get_translator().translate("This is a research paper.")
        print("本地英译中模型已就绪。", flush=True)
    except Exception:
        logging.getLogger(__name__).warning("本地英译中模型预加载失败，翻译时将重试。", exc_info=True)


def _get_translator():
    global _translator
    if _translator is None:
        try:
            from argostranslate import settings, translate
        except ImportError as exc:
            raise TranslationUnavailable("请先安装 Argos Translate。") from exc
        _prepare_packages(settings)
        # Argos caches even an empty scan. Retry after a package becomes available.
        translate.get_installed_languages.cache_clear()
        languages = translate.get_installed_languages()
        english = next((lang for lang in languages if lang.code == "en"), None)
        chinese = next((lang for lang in languages if lang.code == "zh"), None)
        if not english or not chinese:
            raise TranslationUnavailable("未找到本地英译中模型，请联系管理员检查语言包。")
        _translator = english.get_translation(chinese)
        if _translator is None:
            raise TranslationUnavailable("本地英译中模型暂时不可用。")
    return _translator


@lru_cache(maxsize=2000)
def _translate_cached(text: str) -> str:
    if not text:
        return text
    # Numbered scholarly captions must keep their type and number intact.
    # Argos may otherwise transliterate "Fig." as the name "费格".
    caption_match = re.match(r'^\s*\*{0,2}(Fig(?:ure)?|Table)\.?\s*(\d+[A-Za-z]?)\s*[.:：]?\*{0,2}\s*', text, re.I)
    if caption_match:
        label = '表' if caption_match.group(1).lower() == 'table' else '图'
        rest = text[caption_match.end():].strip()
        return f'{label} {caption_match.group(2)}：{_translate_cached(rest)}' if rest else f'{label} {caption_match.group(2)}'
    direct = GLOSSARY.get(text.strip().casefold())
    if direct:
        return direct
    latin_count = sum(char.isascii() and char.isalpha() for char in text)
    han_count = sum("\u4e00" <= char <= "\u9fff" for char in text)
    if not latin_count or han_count >= max(4, latin_count // 2):
        return text
    if len(text) > 260:
        sentences = re.split(r'(?<=[.!?])\s+(?=[A-Z])', text)
        if len(sentences) > 1:
            return ' '.join(_translate_cached(sentence) for sentence in sentences)
    replacements = []
    def protect_term(match):
        token = f"ZZTERM{len(replacements)}ZZ"
        term = match.group(0)
        replacements.append(GLOSSARY.get(term.casefold(), term))
        return token
    protected = _PROTECTED_TERM.sub(protect_term, text)
    translator = _get_translator()
    translated = translator.translate(protected)
    restored = Counter(int(m.group(1)) for m in _TOKEN.finditer(translated))
    if restored == Counter(range(len(replacements))):
        translated = _TOKEN.sub(lambda m: replacements[int(m.group(1))], translated)
        if not _TOKEN_PREFIX.search(translated):
            return translated
    # When the offline model damages or drops a marker, translate the untouched
    # sentence to keep it coherent and prevent marker fragments reaching the reader.
    translated = translator.translate(text)
    if _TOKEN_PREFIX.search(translated):
        raise TranslationUnavailable('未能生成可读的中文译文，请查看原文。')
    if 'temporal action localization' in text.casefold():
        translated = _TAL_TRANSLITERATION.sub(GLOSSARY['temporal action localization'], translated)
    return translated


def translate_paper(paper: dict) -> dict:
    """Translate display fields only; keep source metadata and author names original."""
    with _lock:
        title = _translate_cached(paper["title"])
        if re.match(r"^(A|An) Survey (on|of)\b", paper["title"], flags=re.IGNORECASE):
            title = title.replace("的调查", "综述").replace("调查报告", "综述")
            if title.startswith("关于") and title.endswith("综述"):
                title = title[2:]
        return {
            "title": title,
            "summary": _translate_cached(paper["summary"]),
            "abstract": _translate_cached(paper.get("abstract") or ""),
            "keywords": [_translate_cached(keyword) for keyword in paper["keywords"]],
        }


def translate_texts(texts: list[str]) -> list[str]:
    """Translate paper captions and evidence with the installed offline model."""
    with _lock:
        return [_translate_cached(text) for text in texts]
