"""Technical literature search and result normalization."""
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
import time
import uuid
from datetime import datetime, timezone
from src.feature_03_field_landscape import abstract_recovery, search_workflow
from src.feature_03_field_landscape.query_optimizer import EnglishQueryRequired

CACHE_SECONDS = 30 * 60
_cache = {}
_jobs = {}
_jobs_lock = Lock()
_workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix='technical-search')
_recovery_workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix='abstract-recovery')
_log = logging.getLogger(__name__)


def _abstract_preview(inverted: dict | None, max_chars: int = 760) -> str:
    if not inverted:
        return ""
    positions = [(position, word) for word, indexes in inverted.items() for position in indexes]
    if not positions:
        return ""
    words = [word for _, word in sorted(positions)]
    preview = " ".join(words)
    if len(preview) <= max_chars:
        return preview
    return preview[:max_chars].rsplit(" ", 1)[0] + "…"


def normalize_work(work: dict) -> dict | None:
    """Keep only fields used by the UI; never invent a PDF when none is listed."""
    if work.get("is_retracted") or not work.get("title"):
        return None

    locations = [work.get("best_oa_location"), *(work.get("locations") or [])]
    pdf_url = next((loc.get("pdf_url") for loc in locations if loc and loc.get("pdf_url")), None)
    primary = work.get("primary_location") or {}
    venue = (primary.get("source") or {}).get("display_name") or "来源未注明"
    authors = [entry.get("author", {}).get("display_name") for entry in work.get("authorships") or []]
    authors = [author for author in authors if author]
    keywords = [item.get("display_name", "").strip() for item in work.get("keywords") or [] if isinstance(item, dict)]
    keywords = list(dict.fromkeys(keyword for keyword in keywords if keyword))[:6]
    source_url = work.get("doi") or primary.get("landing_page_url") or work.get("id")
    year = work.get("publication_year")
    if not source_url or not isinstance(year, int):
        return None

    return {
        "id": work.get("id", "").rsplit("/", 1)[-1],
        "title": work["title"],
        "authors": ", ".join(authors[:5]) + (" 等" if len(authors) > 5 else ""),
        "firstAuthor": authors[0] if authors else "作者未注明",
        "year": year,
        "venue": venue,
        "topic": "在线检索",
        "summary": _abstract_preview(work.get("abstract_inverted_index")) or "暂无摘要，请打开论文页面查看。",
        "sourceUrl": source_url,
        "pdfUrl": pdf_url,
        "keywords": keywords,
    }


def normalize_paper(paper):
    authors = paper.get("authors") or []
    full_abstract = paper.get("abstract") or ""
    abstract = full_abstract
    if len(abstract) > 760:
        abstract = abstract[:760].rsplit(" ", 1)[0] + "…"
    return {
        "id": (paper.get("openalexId") or "").rsplit("/", 1)[-1] or paper["id"],
        **{key: paper.get(key) or '' for key in ('doi', 'openaireId', 'arxivId', 'semanticScholarId', 'publisherUrl', 'openalexId')},
        "title": paper["title"], "year": paper["year"], "venue": paper["venue"],
        "authors": ", ".join(authors[:5]) + (" 等" if len(authors) > 5 else ""),
        "firstAuthor": authors[0] if authors else "作者未注明",
        "topic": "在线检索", "summary": abstract or "暂无摘要，请打开论文页面查看。",
        "abstract": full_abstract,
        "abstractSourceUrl": paper.get("abstractSourceUrl") or "",
        "sourceUrl": paper["sourceUrl"], "pdfUrl": paper.get("openAccessUrl") or None,
        "keywords": paper.get("topics") or [], "sources": paper.get("sources") or [],
        "relevance": paper.get("relevance"), "date": paper.get("date") or "",
    }


def search_papers(query: str, year: str, access: str, sort: str, *, progress=lambda info: None) -> dict:
    key = json.dumps([query.casefold(), year, access, sort], ensure_ascii=False)
    cached = _cache.get(key)
    if cached and cached[0] > time.monotonic():
        return cached[1]

    current_year = datetime.now(timezone.utc).year
    first_year = current_year - int(year) + 1 if year in {"5", "10"} else 1900
    corpus = search_workflow.collect(query, first_year=first_year, require_pdf=access == "oa",
                                     allow_partial=True, sort=sort, progress=progress)
    result = {
        "source": "、".join(corpus["sources"]),
        "query": query,
        "searchedAs": corpus["query"],
        "papers": [normalize_paper(paper) for paper in corpus["papers"]],
        "retrievedAt": corpus["retrievedAt"],
        "screening": corpus["screening"],
        "unavailableSources": corpus["unavailableSources"],
    }
    if len(_cache) >= 100:
        _cache.pop(next(iter(_cache)))
    _cache[key] = (time.monotonic() + CACHE_SECONDS, result)
    return result


def start_search(owner, query, year, access, sort):
    criteria = (query, year, access, sort)
    now = time.monotonic()
    with _jobs_lock:
        for job_id, job in list(_jobs.items()):
            if job['status'] != 'running' and now - job['updated'] > CACHE_SECONDS:
                del _jobs[job_id]
        for job_id, job in _jobs.items():
            if job['owner'] == owner and job['criteria'] == criteria and job['status'] != 'failed':
                return {'jobId': job_id}
        if sum(job['owner'] == owner and job['status'] == 'running' for job in _jobs.values()) >= 3:
            raise ValueError('已有多个检索任务正在运行，请稍后重试。')
        job_id = uuid.uuid4().hex
        _jobs[job_id] = {'owner': owner, 'criteria': criteria, 'status': 'running', 'updated': now, 'progress': {}}

    def update(**fields):
        with _jobs_lock:
            _jobs[job_id].update(updated=time.monotonic(), **fields)

    def run():
        try:
            result = search_papers(*criteria, progress=lambda info: update(progress=info))
            update(status='finished', result=result)
        except EnglishQueryRequired as exc:
            update(status='failed', error=str(exc))
        except Exception:
            _log.exception('Technical search failed.')
            update(status='failed', error='论文检索暂时不可用，请稍后重试。')

    _workers.submit(run)
    return {'jobId': job_id}


def search_status(owner, job_id):
    with _jobs_lock:
        job = _jobs.get(job_id)
        if not job or job['owner'] != owner:
            raise ValueError('检索任务不存在，请重新搜索。')
        return {key: job[key] for key in ('status', 'progress', 'result', 'error') if key in job}


def page_abstracts(owner, job_id, indexes):
    """Only retrieve URLs from this user's completed search, never from the browser."""
    with _jobs_lock:
        job = _jobs.get(job_id)
        if not job or job['owner'] != owner or job['status'] != 'finished':
            raise ValueError('检索已过期，请重新检索。')
        papers = job['result']['papers']
        if not 1 <= len(indexes) <= 30 or any(i < 0 or i >= len(papers) for i in indexes):
            raise ValueError('论文序号无效。')
        checked = job.setdefault('checked', set())
        active = job.setdefault('recovering', set())
        pending = [i for i in dict.fromkeys(indexes) if i not in checked and abstract_recovery.needs_abstract(papers[i])]
        if pending and not active:
            batch = pending[:6]
            active.update(batch)

            def recover():
                records = [{**papers[i], 'authors': papers[i]['authors'].split(', '),
                            'openAccessUrl': papers[i].get('pdfUrl') or ''} for i in batch]
                try:
                    info = abstract_recovery.recover(records)
                    failed = [a['source'] for a in info['attempts'] if a.get('status') == 'unavailable']
                    with _jobs_lock:
                        for i, record in zip(batch, records):
                            if not abstract_recovery.needs_abstract(record):
                                papers[i] = {**papers[i], 'abstract': record['abstract'], 'summary': record['abstract'][:760],
                                             'abstractIssue': '', 'abstractSource': record.get('abstractSource'),
                                             'abstractSourceUrl': record.get('abstractSourceUrl'),
                                             'sources': record['sources'], 'pdfUrl': record.get('openAccessUrl')}
                            else:
                                papers[i] = {**papers[i], 'abstractIssue': record.get('abstractIssue') or
                                             ('本批次请求失败：' + '、'.join(failed) if failed else '已查可用来源，未找到完整摘要')}
                except Exception:
                    _log.exception('Page abstract recovery failed')
                    with _jobs_lock:
                        for i in batch:
                            papers[i] = {**papers[i], 'abstractIssue': '补全任务异常，请稍后重试'}
                finally:
                    with _jobs_lock:
                        active.clear()
                        checked.update(batch)
            _recovery_workers.submit(recover)
        return {'pending': len(pending), 'papers': [papers[i] for i in indexes if i not in pending]}


