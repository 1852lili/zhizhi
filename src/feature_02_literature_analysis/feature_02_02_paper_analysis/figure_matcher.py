"""Rank MinerU figure blocks with Qwen image and text embeddings."""

from __future__ import annotations

import base64
import json
import math
import os
from pathlib import Path
from urllib.parse import quote

import requests


MODEL_FIGURE_QUERY = (
    "A scientific paper's model architecture or method pipeline diagram, showing "
    "network components, modules, connections, arrows and data flow. "
    "论文模型架构图、网络结构图、方法流程图。"
)
MULTIMODAL_ENDPOINT = (
    "https://dashscope.aliyuncs.com/api/v1/services/embeddings/"
    "multimodal-embedding/multimodal-embedding"
)


def _caption(block: dict) -> str:
    captions = block.get("captions") or []
    if isinstance(captions, str):
        return captions.strip()
    return " ".join(str(item.get("content") or "").strip() for item in captions if isinstance(item, dict)).strip()


def _figure_candidates(parsed_dir: Path, structured_path: str) -> list[dict]:
    parsed_dir = Path(parsed_dir).resolve()
    source = (parsed_dir / structured_path).resolve()
    if not source.is_relative_to(parsed_dir.resolve()) or not source.is_file():
        return []
    data = json.loads(source.read_text(encoding="utf-8"))
    candidates = []
    for index, page in enumerate(data.get("pages") or []):
        page_number = int(page.get("page_idx", index)) + 1
        blocks = page.get("blocks") or []
        for block in blocks:
            if not isinstance(block, dict) or str(block.get("type", "")).lower() != "image":
                continue
            caption = _caption(block)
            image_source = str(block.get("image_source") or "")
            image_file = (parsed_dir / image_source).resolve()
            if not image_file.is_relative_to(parsed_dir.resolve()) or not image_file.is_file():
                continue
            if image_file.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"} or image_file.stat().st_size > 10 * 1024 * 1024:
                continue
            candidates.append({"page": page_number, "path": image_file.relative_to(parsed_dir).as_posix(), "caption": caption[:700], "image_file": image_file})
    return candidates


def _image_uri(path: Path) -> str:
    mime = "jpeg" if path.suffix.lower() in {".jpg", ".jpeg"} else path.suffix.lower().lstrip(".")
    return f"data:image/{mime};base64,{base64.b64encode(path.read_bytes()).decode('ascii')}"


def _embed(contents: list[dict], *, key: str, endpoint: str, model: str) -> list[list[float]]:
    if len(contents) > 20:
        raise ValueError("单次图文向量请求超过 20 项")
    response = requests.post(
        endpoint,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json={"model": model, "input": {"contents": contents}, "parameters": {"enable_fusion": False, "dimension": 1024}},
        timeout=60,
    )
    if not response.ok:
        try:
            detail = response.json().get("message", "")
        except ValueError:
            detail = ""
        detail = str(detail).replace(key, "[redacted]")[:180]
        raise ValueError(f"Embedding 接口返回 HTTP {response.status_code}{f'：{detail}' if detail else ''}")
    try:
        data = sorted(response.json()["output"]["embeddings"], key=lambda item: item["index"])
        vectors = [item["embedding"] for item in data]
        if len(vectors) != len(contents) or any(not isinstance(vector, list) for vector in vectors):
            raise ValueError("Embedding 接口返回的向量数量不正确")
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Embedding 接口没有返回有效向量") from exc
    return vectors


def _cosine(left: list[float], right: list[float]) -> float:
    if len(left) != len(right) or not left:
        raise ValueError("Embedding 向量维度不一致")
    numerator = sum(a * b for a, b in zip(left, right))
    denominator = math.sqrt(sum(a * a for a in left) * sum(b * b for b in right))
    return numerator / denominator if denominator else 0.0


def rank_model_figures(parsed_dir: Path, parsed: dict, base_url: str) -> dict:
    """Rank actual MinerU images; captions provide additional evidence."""
    model = os.getenv("EMBEDDING_MODEL", "qwen3-vl-embedding")
    key = os.getenv("EMBEDDING_API_KEY") or os.getenv("DASHSCOPE_API_KEY")
    if not key:
        return {"status": "unavailable", "model": model, "figures": [], "reason": "未配置 EMBEDDING_API_KEY，尚未进行千问向量匹配。"}
    if model != "qwen3-vl-embedding":
        return {"status": "unavailable", "model": model, "figures": [], "reason": "当前图片筛选只支持 qwen3-vl-embedding 图文向量模型。"}
    try:
        candidates = _figure_candidates(parsed_dir, str(parsed.get("structuredContent") or ""))
        if not candidates:
            return {"status": "no_candidates", "model": model, "figures": [], "reason": "MinerU 未找到独立图片，无法确认模型图。"}
        endpoint = os.getenv("EMBEDDING_BASE_URL", MULTIMODAL_ENDPOINT)
        scored = []
        for start in range(0, len(candidates), 5):
            batch = candidates[start:start + 5]
            contents = [{"text": MODEL_FIGURE_QUERY}]
            positions = []
            for candidate in batch:
                image_index = len(contents)
                contents.append({"image": _image_uri(candidate["image_file"])})
                caption_index = None
                if candidate["caption"]:
                    caption_index = len(contents)
                    contents.append({"text": candidate["caption"]})
                positions.append((image_index, caption_index))
            vectors = _embed(contents, key=key, endpoint=endpoint, model=model)
            for candidate, (image_index, caption_index) in zip(batch, positions):
                image_score = _cosine(vectors[0], vectors[image_index])
                caption_score = _cosine(vectors[0], vectors[caption_index]) if caption_index is not None else None
                score = 0.8 * image_score + 0.2 * caption_score if caption_score is not None else image_score
                scored.append((score, image_score, caption_score, candidate))
        ranked = sorted(scored, key=lambda item: item[0], reverse=True)
        minimum = float(os.getenv("MODEL_FIGURE_MIN_SIMILARITY", "0.30"))
        near_best = float(os.getenv("MODEL_FIGURE_MAX_SCORE_GAP", "0.035"))
        best_score = ranked[0][0]
        figures = []
        for score, image_score, caption_score, candidate in ranked:
            if score < minimum or best_score - score > near_best or len(figures) >= 3:
                break
            encoded_path = "/".join(quote(part, safe="") for part in candidate["path"].split("/"))
            figures.append({
                "page": candidate["page"],
                "url": f"{base_url.rstrip('/')}/{encoded_path}",
                "label": f"PDF 第 {candidate['page']} 页 · 图文向量相似度 {score:.2f}",
                "caption": candidate["caption"],
                "score": round(score, 4),
                "imageScore": round(image_score, 4),
                "captionScore": round(caption_score, 4) if caption_score is not None else None,
                "source": "MinerU 图片与图注 + Qwen3-VL 图文向量",
            })
        return {
            "status": "matched" if figures else "low_confidence",
            "model": model,
            "figures": figures,
            "candidates": len(candidates),
            "reason": "" if figures else "图片与模型架构描述的图文相似度不足，未确认模型图。",
        }
    except (OSError, ValueError, requests.RequestException, json.JSONDecodeError) as exc:
        return {"status": "error", "model": model, "figures": [], "reason": f"千问向量匹配失败：{exc}"[:240]}
