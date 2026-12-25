"""Evidence-first literature analysis without paid model calls."""

from __future__ import annotations

import io
import os
import re
from collections import Counter, defaultdict
from pathlib import Path

from pypdf import PdfReader
import requests

MAX_PDF_BYTES = 15 * 1024 * 1024
MAX_PAGES = 120
MAX_TEXT_CHARS = 180_000

CUES = {
    "problem": ("challenge", "problem", "aim", "goal", "difficult", "remain", "需求", "问题", "挑战", "目标"),
    "method": ("we propose", "we present", "we introduce", "method", "approach", "framework", "network", "architecture", "采用", "提出", "方法", "模型"),
    "finding": ("results show", "experiments show", "outperform", "achieve", "improv", "demonstrate", "实验", "结果", "提升", "优于"),
    "limitation": ("limitation", "however", "future work", "remain", "unable", "limited", "局限", "不足", "未来工作", "仍需"),
    "novelty": ("we propose", "we introduce", "novel", "new method", "first to", "提出", "创新", "首次"),
    "evaluation": ("dataset", "datasets", "benchmark", "mAP", "mean average precision", "accuracy", "precision", "recall", "f1", "IoU", "数据集", "基准", "精度", "召回", "指标"),
}
MODEL_CUES = ("architecture", "framework", "pipeline", "overview", "network", "model", "module", "figure 2", "fig. 2", "架构", "模型", "网络", "流程")


def _sentences(text: str, page: int | None) -> list[dict]:
    text = re.sub(r"\s+", " ", text).strip()
    chunks = re.split(r"(?<=[.!?。！？])\s+|(?<=[。！？])", text)
    return [{"text": chunk.strip()[:500], "page": page} for chunk in chunks if len(chunk.strip()) >= 30]


def _pick_sentence(sentences: list[dict], category: str) -> dict | None:
    cues = CUES[category]
    scored = []
    for index, sentence in enumerate(sentences):
        lowered = sentence["text"].lower()
        score = sum(2 if cue.casefold() in lowered else 0 for cue in cues)
        if score:
            scored.append((score, -index, sentence))
    return max(scored, key=lambda item: item[:2])[2] if scored else None


def analyze_paper(paper: dict, *, pages: list[str] | None = None) -> dict:
    """Return extracted evidence; missing categories stay empty rather than guessed."""
    if pages is None:
        summary = str(paper.get("summary") or "")
        sentences = _sentences(summary, None) if not summary.startswith("暂无摘要") else []
        scope = "摘要/概述"
    else:
        sentences = [sentence for number, text in enumerate(pages, start=1) for sentence in _sentences(text, number)]
        scope = "PDF 可提取文本"
    sections = {category: _pick_sentence(sentences, category) for category in CUES}
    model_pages = []
    if pages is not None:
        ranked_pages = []
        for number, text in enumerate(pages, start=1):
            lowered = text.casefold()
            score = sum(2 for cue in MODEL_CUES if cue.casefold() in lowered)
            if score:
                ranked_pages.append((score, number))
        model_pages = [number for _, number in sorted(ranked_pages, key=lambda item: (-item[0], item[1]))[:2]]
    return {
        "id": str(paper.get("id") or "")[:120],
        "title": str(paper.get("title") or "未命名论文")[:500],
        "year": paper.get("year") if isinstance(paper.get("year"), int) else None,
        "firstAuthor": str(paper.get("firstAuthor") or "作者未注明")[:150],
        "sourceUrl": str(paper.get("sourceUrl") or "")[:1000],
        "pdfUrl": str(paper.get("pdfUrl") or "")[:1000],
        "keywords": [str(item)[:100] for item in (paper.get("keywords") or [])[:8] if isinstance(item, str)],
        "scope": scope,
        "pageCount": len(pages) if pages is not None else None,
        "modelPages": model_pages,
        "sections": sections,
    }


def _extract_model_figures(reader: PdfReader, model_pages: list[int], asset_dir: Path | None, asset_prefix: str) -> list[dict]:
    if asset_dir is None or not model_pages:
        return []
    figures = []
    try:
        for page_number in model_pages:
            page = reader.pages[page_number - 1]
            for index, image in enumerate(page.images[:6], start=1):
                suffix = Path(image.name).suffix.lower() or ".png"
                if suffix not in {".png", ".jpg", ".jpeg", ".webp"}:
                    suffix = ".png"
                filename = f"{asset_prefix}_model_p{page_number}_{index}{suffix}"
                (asset_dir / filename).write_bytes(image.data)
                figures.append({"page": page_number, "url": f"/api/uploads/{filename}", "label": f"PDF 第 {page_number} 页提取图 {index}"})
    except (ImportError, AttributeError, OSError):
        return figures
    return figures


def analyze_pdf(payload: bytes, filename: str, *, asset_dir: Path | None = None, asset_prefix: str = "paper") -> dict:
    if len(payload) > MAX_PDF_BYTES or not payload.startswith(b"%PDF-"):
        raise ValueError("请上传不超过 15 MB 的有效 PDF 文件。")
    try:
        reader = PdfReader(io.BytesIO(payload), strict=False)
        if reader.is_encrypted and not reader.decrypt(""):
            raise ValueError("暂不支持加密 PDF。")
        if not reader.pages or len(reader.pages) > MAX_PAGES:
            raise ValueError("PDF 页数需在 1—120 页之间。")
        pages = []
        total = 0
        for page in reader.pages:
            text = page.extract_text() or ""
            pages.append(text)
            total += len(text)
            if total > MAX_TEXT_CHARS:
                raise ValueError("PDF 可提取文字过多，请选择较短论文。")
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("PDF 解析失败，请检查文件是否损坏。") from exc
    if total < 300:
        raise ValueError("PDF 几乎没有可提取文字，可能是扫描件；当前尚未接入 OCR。")
    title = (reader.metadata.title or "").strip() if reader.metadata else ""
    if not title or len(title) > 300 or title.lower() in {"untitled", "document"}:
        title = Path(filename).stem
    first_pages = " ".join(pages[:2])
    match = re.search(r"\bKeywords?\s*[:：]\s*([^\n.]{8,180})", first_pages, flags=re.IGNORECASE)
    keywords = [part.strip() for part in re.split(r"[,;；，]", match.group(1))][:8] if match else []
    result = analyze_paper({"id": f"upload:{filename}", "title": title, "firstAuthor": "上传文件", "keywords": keywords}, pages=pages)
    result["modelFigures"] = _extract_model_figures(reader, result.get("modelPages") or [], asset_dir, asset_prefix)
    return result


def analyze_remote_paper(paper: dict) -> dict:
    """Prefer the paper's linked open PDF, then fall back to its abstract."""
    pdf_url = str(paper.get("pdfUrl") or "").strip()
    if os.getenv("ZHIZHI_ENABLE_REMOTE_PDF", "0").lower() not in {"1", "true", "yes"}:
        result = analyze_paper(paper)
        result["sourceNote"] = "检索结果当前按摘要预览；如需全文证据，请下载 PDF 后切换到“上传自己的 PDF”。"
        return result
    if not pdf_url.startswith(("https://", "http://")):
        result = analyze_paper(paper)
        result["sourceNote"] = "未提供可访问的 PDF，当前依据检索摘要。"
        return result
    try:
        response = requests.get(
            pdf_url,
            headers={"User-Agent": "ZhizhiResearch/0.1 (academic literature analysis)"},
            timeout=20,
        )
        response.raise_for_status()
        payload = response.content
        if len(payload) > MAX_PDF_BYTES:
            raise ValueError("PDF 超过 15 MB")
        result = analyze_pdf(payload, Path(pdf_url.split("?", 1)[0]).name or "paper.pdf")
        result.update({
            "id": str(paper.get("id") or result["id"])[:120],
            "title": str(paper.get("title") or result["title"])[:500],
            "year": paper.get("year") if isinstance(paper.get("year"), int) else result.get("year"),
            "firstAuthor": str(paper.get("firstAuthor") or result["firstAuthor"])[:150],
            "sourceUrl": str(paper.get("sourceUrl") or "")[:1000],
            "pdfUrl": pdf_url[:1000],
            "keywords": [str(item)[:100] for item in (paper.get("keywords") or result.get("keywords") or [])[:8] if isinstance(item, str)],
            "sourceNote": "已依据开放 PDF 可提取文本分析。",
        })
        return result
    except (requests.RequestException, ValueError, OSError) as exc:
        result = analyze_paper(paper)
        result["sourceNote"] = f"开放 PDF 暂时无法解析，当前依据检索摘要：{str(exc)[:120]}"
        return result


def build_report(documents: list[dict], query: str = "") -> dict:
    """Compile a transparent graph and directions from document evidence."""
    documents = documents[:20]
    concept_papers: dict[str, list[str]] = defaultdict(list)
    concept_labels: dict[str, str] = {}
    for paper in documents:
        for keyword in paper.get("keywords") or []:
            label = str(keyword).strip()
            key = label.casefold()
            if key and paper["id"] not in concept_papers[key]:
                concept_papers[key].append(paper["id"])
                concept_labels.setdefault(key, label)
    concepts = [
        {"id": key, "label": concept_labels[key], "count": len(ids), "paperIds": ids}
        for key, ids in sorted(concept_papers.items(), key=lambda pair: (-len(pair[1]), pair[0]))[:12]
    ]
    timeline = [
        {"id": paper["id"], "title": paper["title"], "year": paper.get("year"), "scope": paper.get("scope")}
        for paper in sorted(documents, key=lambda item: (item.get("year") or 9999, item["title"]))
    ]
    novelty = [
        {"paperId": paper["id"], "title": paper["title"], "evidence": paper["sections"]["novelty"]}
        for paper in documents if paper.get("sections", {}).get("novelty")
    ][:12]
    limitations = [
        {"paperId": paper["id"], "title": paper["title"], "evidence": paper["sections"]["limitation"]}
        for paper in documents if paper.get("sections", {}).get("limitation")
    ][:8]
    incomplete = [paper["id"] for paper in documents if paper.get("scope") != "PDF 可提取文本"]
    comparison = [
        {
            "paperId": paper["id"],
            "title": paper["title"],
            "year": paper.get("year"),
            "scope": paper.get("scope"),
            "method": paper.get("sections", {}).get("method"),
            "evaluation": paper.get("sections", {}).get("evaluation"),
            "finding": paper.get("sections", {}).get("finding"),
            "limitation": paper.get("sections", {}).get("limitation"),
        }
        for paper in documents
    ]
    evolution = []
    by_year: dict[str, list[dict]] = defaultdict(list)
    for paper in sorted(documents, key=lambda item: (item.get("year") or 9999, item["title"])):
        year = str(paper.get("year") or "年份未知")
        by_year[year].append(paper)
    for year, papers in by_year.items():
        evolution.append({
            "year": year,
            "paperIds": [paper["id"] for paper in papers],
            "labels": list(dict.fromkeys(
                keyword for paper in papers for keyword in (paper.get("keywords") or [])
            ))[:8],
            "methodEvidence": [
                {"paperId": paper["id"], "title": paper["title"], "evidence": paper.get("sections", {}).get("method")}
                for paper in papers if paper.get("sections", {}).get("method")
            ],
        })
    gaps = []
    no_evaluation = [paper for paper in documents if not paper.get("sections", {}).get("evaluation")]
    if no_evaluation:
        gaps.append({
            "title": "评估条件需要补齐",
            "text": f"当前材料中有 {len(no_evaluation)} 篇没有识别到数据集、指标或基准测试证据；不能据此直接比较方法优劣。",
            "paperIds": [paper["id"] for paper in no_evaluation[:6]],
        })
    no_limitations = [paper for paper in documents if not paper.get("sections", {}).get("limitation")]
    if no_limitations:
        gaps.append({
            "title": "局限信息需要人工核对",
            "text": f"当前材料中有 {len(no_limitations)} 篇没有识别到明确局限或未来工作表述；这表示证据未检出，不表示论文没有局限。",
            "paperIds": [paper["id"] for paper in no_limitations[:6]],
        })
    if incomplete:
        gaps.append({
            "title": "全文覆盖不足",
            "text": f"有 {len(incomplete)} 篇尚未取得可提取全文，跨论文结论应先限定为摘要级比较。",
            "paperIds": incomplete[:6],
        })
    directions = []
    if len(concepts) >= 2:
        a, b = concepts[:2]
        directions.append({
            "title": "比较高频主题的方法与评估条件",
            "text": f"围绕“{a['label']}”与“{b['label']}”比较论文采用的方法、数据集和评价指标；先核对原文是否可比。",
            "paperIds": list(dict.fromkeys(a["paperIds"][:2] + b["paperIds"][:2])),
        })
    if limitations:
        directions.append({
            "title": "追踪论文明确提到的局限",
            "text": "从作者写出的局限或未来工作出发，寻找可验证的后续研究问题。",
            "paperIds": [item["paperId"] for item in limitations[:3]],
        })
    if incomplete:
        directions.append({
            "title": "补齐原文证据后再确定创新点",
            "text": f"目前有 {len(incomplete)} 篇仅依据摘要或概述，建议先取得全文，核对实验设置、结果和局限。",
            "paperIds": incomplete[:4],
        })
    topic_labels = [concept["label"] for concept in concepts[:5]]
    fulltext_ratio = f"{len(documents) - len(incomplete)}/{len(documents)}" if documents else "0/0"
    review = {
        "title": f"{query.strip() or '当前论文集'} 文献对比综述",
        "abstract": (
            f"本次综述纳入 {len(documents)} 篇论文，其中 {fulltext_ratio} 具备可提取全文。"
            f"当前材料的高频主题包括：{'、'.join(topic_labels) or '暂无统一主题词'}。"
            "报告只对当前可核对的证据进行归纳；没有识别到的内容不会被补写。"
        ),
        "methodSummary": (
            f"方法路线按年份和论文主题词整理，共形成 {len(evolution)} 个时间节点。"
            "方法演进只表示材料中的时间并列，不自动证明论文之间存在技术继承。"
        ),
        "evaluationSummary": (
            f"当前有 {len(documents) - len(no_evaluation)} 篇论文识别到数据集、指标或基准测试证据。"
            "只有同时具备可比数据集、指标和实验设置时，才适合做性能排序。"
        ),
        "conclusion": (
            "当前报告适合用于调研导航、论文筛选和提出待验证问题；不应直接作为技术优劣、"
            "新颖性或因果关系的最终结论。"
        ),
    }
    return {
        "query": query[:200],
        "documents": documents,
        "concepts": concepts,
        "timeline": timeline,
        "novelty": novelty,
        "limitations": limitations,
        "comparison": comparison,
        "evolution": evolution,
        "gaps": gaps,
        "directions": directions,
        "review": review,
        "count": len(documents),
        "fulltextCount": len(documents) - len(incomplete),
        "method": "规则抽取与主题词共现；不调用大模型，建议仅作研究线索。",
    }


def answer_question(question: str, report: dict) -> dict:
    """Return direct evidence snippets instead of unsupported prose."""
    documents = report.get("documents") or []
    if not documents:
        return {"answer": "请先检索或上传论文，并运行文献分析。", "citations": []}
    if any(word in question for word in ("关键词", "检索词", "主题词")):
        concepts = report.get("concepts") or []
        labels = "、".join(item["label"] for item in concepts[:6])
        return {"answer": f"当前资料中出现较多的主题词：{labels or '暂无'}。可用这些词组合检索；它们来自论文元数据，不是新的研究结论。", "citations": []}
    if any(word in question for word in ("方向", "建议", "下一步")):
        directions = report.get("directions") or []
        return {"answer": "；".join(item["text"] for item in directions[:2]) or "当前资料不足，建议先补充可分析的论文。", "citations": []}
    category = "method" if any(word in question for word in ("方法", "技术路线", "怎么做")) else "limitation" if any(word in question for word in ("局限", "不足")) else "finding" if any(word in question for word in ("结果", "结论")) else None
    tokens = set(re.findall(r"[a-zA-Z]{3,}|[\u4e00-\u9fff]{2,}", question.lower()))
    evidence = []
    for paper in documents:
        for kind, item in (paper.get("sections") or {}).items():
            if not item or (category and kind != category):
                continue
            haystack = (paper["title"] + " " + item["text"] + " " + " ".join(paper.get("keywords") or [])).lower()
            score = sum(token in haystack for token in tokens)
            evidence.append((score, paper, item))
    evidence.sort(key=lambda row: row[0], reverse=True)
    citations = [{"paperId": paper["id"], "title": paper["title"], "sourceUrl": paper.get("sourceUrl"), "page": item.get("page"), "text": item["text"]} for _, paper, item in evidence[:3]]
    return {"answer": "找到以下可回到原文核对的证据片段。当前助手只做证据检索，不代替论文结论。" if citations else "当前材料中没有找到明确证据，建议换个问法或补充全文。", "citations": citations}
