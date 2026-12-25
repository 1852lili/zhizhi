"""Optional OpenAI-compatible paper analysis with compact evidence prompts."""

from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path

import requests


class LLMUnavailable(RuntimeError):
    pass


def configured() -> bool:
    return bool(os.getenv("LLM_API_KEY") and os.getenv("LLM_MODEL"))


def _json_from_text(text: str) -> dict:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.IGNORECASE)
    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if not match:
        raise ValueError("模型没有返回 JSON。")
    value = json.loads(match.group(0))
    if not isinstance(value, dict):
        raise ValueError("模型返回格式无效。")
    return value


def analyze_paper(paper: dict, asset_dir: Path | None = None) -> dict:
    if not configured():
        raise LLMUnavailable("未配置 LLM_API_KEY 或 LLM_MODEL。")
    base_url = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.getenv("LLM_MODEL")
    evidence = paper.get("sections") or {}
    evidence_text = []
    for label in ("method", "evaluation", "finding", "limitation", "novelty"):
        item = evidence.get(label)
        if item and item.get("text"):
            evidence_text.append(f"{label}: {item['text'][:700]} (page={item.get('page') or 'unknown'})")
    evidence_block = "\n".join(evidence_text)[:4200]
    user_text = (
        "Analyze this research paper using only the supplied evidence. Return JSON only. "
        "Prioritize model architecture, method pipeline, explicit contributions, datasets, metrics, results, and limitations. "
        "Do not invent missing facts. Write Chinese concise fields.\n"
        f"title: {paper.get('title', '')}\nkeywords: {', '.join(paper.get('keywords') or [])}\n"
        f"evidence:\n{evidence_block}\n"
        "JSON schema: {summary:string, method:string, innovations:[string], datasets:[string], results:[string], limitations:[string], evidencePages:[string]}"
    )
    content: list[dict] = [{"type": "text", "text": user_text}]
    figures = paper.get("modelFigures") or []
    if asset_dir and figures:
        figure_path = asset_dir / Path(str(figures[0].get("url") or "")).name
        if figure_path.is_file() and figure_path.stat().st_size <= 4 * 1024 * 1024:
            mime = "image/png" if figure_path.suffix.lower() == ".png" else "image/jpeg"
            encoded = base64.b64encode(figure_path.read_bytes()).decode("ascii")
            content.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}})
    response = requests.post(
        f"{base_url}/chat/completions",
        headers={"Authorization": f"Bearer {os.environ['LLM_API_KEY']}", "Content-Type": "application/json"},
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": "你是严谨的论文研读助手。只依据证据回答，缺失就写未识别。"},
                {"role": "user", "content": content},
            ],
            "temperature": 0.1,
            "max_tokens": 1200,
        },
        timeout=90,
    )
    response.raise_for_status()
    payload = response.json()
    text = payload["choices"][0]["message"]["content"]
    result = _json_from_text(text)
    return {
        "summary": str(result.get("summary") or ""),
        "method": str(result.get("method") or ""),
        "innovations": [str(item) for item in result.get("innovations") or []][:5],
        "datasets": [str(item) for item in result.get("datasets") or []][:8],
        "results": [str(item) for item in result.get("results") or []][:8],
        "limitations": [str(item) for item in result.get("limitations") or []][:5],
        "evidencePages": [str(item) for item in result.get("evidencePages") or []][:8],
        "model": model,
    }

