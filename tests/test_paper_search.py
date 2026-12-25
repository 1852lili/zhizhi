from unittest.mock import Mock

from src.feature_01_technical_search import search as technical_search
from src.shared.zhizhi_translation import _translate_cached


def test_normalize_work_uses_real_links_and_abstract():
    work = {
        "id": "https://openalex.org/W123",
        "title": "A temporal localization paper",
        "doi": "https://doi.org/10.1234/example",
        "publication_year": 2024,
        "primary_location": {"source": {"display_name": "Example Journal"}},
        "best_oa_location": {"pdf_url": "https://example.org/paper.pdf"},
        "authorships": [{"author": {"display_name": "Researcher A"}}],
        "abstract_inverted_index": {"A": [0], "method": [1]},
        "keywords": [
            {"display_name": "temporal action localization", "score": 0.99},
            {"display_name": "video understanding", "score": 0.85},
            {"display_name": "temporal action localization", "score": 0.7},
        ],
    }
    paper = technical_search.normalize_work(work)
    assert paper["id"] == "W123"
    assert paper["sourceUrl"] == "https://doi.org/10.1234/example"
    assert paper["pdfUrl"] == "https://example.org/paper.pdf"
    assert paper["summary"] == "A method"
    assert paper["keywords"] == ["temporal action localization", "video understanding"]
    assert paper["firstAuthor"] == "Researcher A"
    assert technical_search.normalize_work({**work, "is_retracted": True}) is None


def test_abstract_preview_shows_more_text_without_cutting_a_word():
    words = ["word"] * 200
    index = {f"word{i}": [i] for i in range(len(words))}
    preview = technical_search._abstract_preview(index)
    assert 650 < len(preview) <= 760
    assert preview.endswith("…")


def test_core_field_term_translates_without_model_call():
    assert _translate_cached("temporal action localization") == "时间动作定位"


def test_technical_search_delegates_to_shared_workflow_and_caches(monkeypatch):
    technical_search._cache.clear()
    corpus = {"query": "temporal action localization", "papers": [
        {"id": "https://openalex.org/W456", "openalexId": "https://openalex.org/W456",
         "title": "Paper", "year": 2025, "venue": "Conference", "openAccessUrl": "https://example.org/paper.pdf",
         "sourceUrl": "https://example.org/paper", "authors": ["Researcher A"]}],
        "sources": ["OpenAlex", "arXiv"], "unavailableSources": [],
        "retrievedAt": "2026-12-20", "screening": {"accepted": 1}}
    collect = Mock(return_value=corpus)
    monkeypatch.setattr(technical_search.search_workflow, "collect", collect)
    result = technical_search.search_papers("时间动作定位", "5", "oa", "recent")
    assert [paper["id"] for paper in result["papers"]] == ["W456"]
    assert result["searchedAs"] == "temporal action localization"
    assert result["source"] == "OpenAlex、arXiv"
    assert collect.call_args.kwargs["require_pdf"] is True
    assert collect.call_args.kwargs["allow_partial"] is True
    assert collect.call_args.kwargs["sort"] == "recent"
    technical_search.search_papers("时间动作定位", "5", "oa", "recent")
    assert collect.call_count == 1
