"""Recover missing abstracts across scholarly metadata providers."""
from concurrent.futures import ThreadPoolExecutor
import logging
import json
import os
from io import BytesIO
from threading import Lock
from time import monotonic
import re
import unicodedata
from xml.etree.ElementTree import ParseError
from urllib.parse import quote, urljoin, urlparse

import requests
from pypdf import PdfReader
from bs4 import BeautifulSoup

from src.feature_03_field_landscape import paper_sources
from .query_optimizer import is_english_term

_log = logging.getLogger(__name__)
_cache = {}
_lock = Lock()


def needs_abstract(paper):
    value = (paper.get('abstract') or '').strip()
    return not value or value.endswith(('…', '...', '[truncated]')) or value.startswith('暂无摘要')


def _cache_key(paper):
    return _doi(paper) or _arxiv(paper) or paper.get('id') or (_title(paper), paper['year'])


def restore(papers):
    with _lock:
        for paper in papers:
            if needs_abstract(paper):
                cached = _cache.get(_cache_key(paper))
                if cached and cached[0] > monotonic():
                    _apply([paper], [cached[1]], cached[1]['abstractSource'])


def _remember(paper):
    with _lock:
        if len(_cache) >= 2500:
            _cache.pop(next(iter(_cache)))
        _cache[_cache_key(paper)] = (monotonic() + 86400, dict(paper))


def _doi(paper):
    return re.sub(r'^https?://(?:dx\.)?doi\.org/', '', paper.get('doi') or '', flags=re.I).strip().casefold()


def _arxiv(paper):
    return re.sub(r'v\d+$', '', paper.get('arxivId') or '', flags=re.I).casefold()


def _title(paper):
    return re.sub(r'[^\w]+', '', unicodedata.normalize('NFKC', paper.get('title') or '').casefold())


def _matches(paper, candidate):
    for identifier in (_doi, _arxiv, lambda p: p.get('openaireId'), lambda p: p.get('openalexId'), lambda p: p.get('semanticScholarId')):
        if identifier(paper) and identifier(paper) == identifier(candidate):
            return True
    # Exact normalized title with close publication years permits a preprint /
    # conference version. When both records have authors, require overlap.
    if not _title(paper) or _title(paper) != _title(candidate) or abs(paper['year'] - candidate['year']) > 1:
        return False
    original_authors = {str(a).casefold().strip() for a in paper.get('authors') or []}
    other_authors = {str(a).casefold().strip() for a in candidate.get('authors') or []}
    return not original_authors or not other_authors or bool(original_authors & other_authors)


def _apply(papers, candidates, source):
    recovered = 0
    for paper in papers:
        if not needs_abstract(paper):
            continue
        matches = [item for item in candidates if not needs_abstract(item) and _matches(paper, item)]
        if not matches:
            continue
        candidate = max(matches, key=lambda item: len(item['abstract']))
        if paper.get('abstract') and len(candidate['abstract']) <= len(paper['abstract']) and not paper['abstract'].startswith('暂无摘要'):
            continue
        paper['abstract'] = candidate['abstract']
        paper['abstractSourceUrl'] = candidate.get('abstractSourceUrl') or candidate.get('sourceUrl', '')
        paper['abstractSource'] = source
        paper['sources'] = list(dict.fromkeys([*(paper.get('sources') or []), source]))
        for key in ('openAccessUrl', 'arxivId', 'openaireId', 'semanticScholarId', 'openalexId'):
            if not paper.get(key) and candidate.get(key):
                paper[key] = candidate[key]
        if not paper.get('keywords') and candidate.get('keywords'):
            paper['keywords'] = candidate['keywords']
            paper['keywordSourceUrl'] = candidate.get('keywordSourceUrl', candidate.get('sourceUrl', ''))
        recovered += 1
    return recovered


_PUBLISHER_HOSTS = {'doi.org', 'link.springer.com', 'www.nature.com', 'aclanthology.org', 'openaccess.thecvf.com',
                    'linkinghub.elsevier.com', 'www.sciencedirect.com', 'arxiv.org', 'ieeexplore.ieee.org'}


def _public_abstract(paper, session):
    """Read an explicitly labeled, publicly accessible publisher abstract."""
    ident = _arxiv(paper)
    if not ident:
        match = re.fullmatch(r'https://arxiv\.org/pdf/([\w./-]+?)(?:\.pdf)?', paper.get('openAccessUrl') or '')
        if match:
            ident = re.sub(r'v\d+$', '', match.group(1))
    doi = _doi(paper)
    urls = []
    for page in (paper.get('publisherUrl'), paper.get('sourceUrl')):
        if page and page.startswith(('https://openaccess.thecvf.com/', 'https://aclanthology.org/')) and page not in urls:
            urls.append(page)
    if ident and re.fullmatch(r'(?:\d{4}\.\d{4,5}|[a-z-]+/\d{7})', ident):
        urls.append('https://arxiv.org/abs/' + ident)
    if doi.startswith('10.1007/'):
        kind = 'chapter' if doi.startswith('10.1007/978-') else 'article'
        urls.append('https://link.springer.com/' + kind + '/' + quote(doi, safe='/'))
    elif doi.startswith(('10.1016/', '10.1038/', '10.1109/')):
        urls.append('https://doi.org/' + quote(doi, safe='/'))
    for url in urls:
        try:
            for _ in range(4):
                parsed = urlparse(url)
                if parsed.scheme != 'https' or parsed.hostname not in _PUBLISHER_HOSTS or parsed.username or parsed.password or parsed.port not in (None, 443):
                    break
                with session.get(url, headers=paper_sources.HEADERS, timeout=7, allow_redirects=False, stream=True) as response:
                    if response.is_redirect:
                        url = urljoin(url, response.headers['Location'])
                        continue
                    if response.status_code == 202:
                        paper['abstractIssue'] = f'{parsed.hostname} 返回 HTTP 202，未取得正文页面'
                        break
                    response.raise_for_status()
                    if 'html' not in response.headers.get('Content-Type', ''):
                        break
                    raw = bytearray()
                    for chunk in response.iter_content(chunk_size=65536):
                        raw.extend(chunk)
                        if len(raw) > 5_000_000:
                            break
                if len(raw) > 5_000_000:
                    break
                soup = BeautifulSoup(bytes(raw), 'html.parser')
                def meta(*names):
                    for name in names:
                        element = soup.find('meta', attrs={'name': re.compile('^' + re.escape(name) + '$', re.I)})
                        if element and element.get('content'):
                            return ' '.join(element['content'].split())
                    return ''
                citation_doi = meta('citation_doi', 'dc.identifier')
                citation_title = meta('citation_title', 'dc.title')
                if parsed.hostname == 'ieeexplore.ieee.org':
                    # Read only the publisher's JSON record, never execute page scripts.
                    for script in soup.find_all('script', string=re.compile(r'xplGlobal\.document\.metadata\s*=')):
                        try:
                            data, _ = json.JSONDecoder().raw_decode(script.string.split('xplGlobal.document.metadata', 1)[1].split('=', 1)[1].lstrip())
                        except ValueError:
                            continue
                        if isinstance(data, dict) and doi and _doi(data) == doi:
                            value = data.get('abstract')
                            if isinstance(value, str) and len(value.strip()) >= 80:
                                return [{**paper, 'abstract': value.strip(), 'abstractSourceUrl': url}]
                if not citation_title and (title_node := soup.select_one('#papertitle, #title')):
                    citation_title = title_node.get_text(' ', strip=True)
                # Verify identity before reading the explicit abstract block.
                candidate = {**paper, 'doi': citation_doi, 'title': citation_title, 'arxivId': '', 'openaireId': '',
                             'openalexId': '', 'semanticScholarId': ''}
                if not _matches(paper, candidate) and not (parsed.hostname == 'arxiv.org' and parsed.path == '/abs/' + ident and _title(paper) == _title(candidate)):
                    break
                abstract = meta('citation_abstract')
                if not abstract:
                    block = soup.select_one('#abstract, .acl-abstract, #Abs1-content, #Abs1 .c-article-section__content, section[data-title="Abstract"] .c-article-section__content, div.abstract.author, blockquote.abstract')
                    if block:
                        abstract = ' '.join(block.stripped_strings)
                        abstract = re.sub(r'^Abstract\s*:?\s*', '', abstract, flags=re.I)
                if len(abstract) >= 80:
                    return [{**paper, 'abstract': abstract, 'abstractSourceUrl': url}]
                break
        except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError):
            continue
    return []


_PDF_HOSTS = (_PUBLISHER_HOSTS - {'doi.org'}) | {'www.biorxiv.org', 'www.medrxiv.org',
             'pmc.ncbi.nlm.nih.gov', 'europepmc.org', 'proceedings.mlr.press', 'openreview.net'}


def _pdf_abstract(paper, session):
    """Read only an explicitly delimited abstract in a title-matched public PDF."""
    try:
        url = paper.get('openAccessUrl') or ''
        email = os.getenv('UNPAYWALL_EMAIL', '').strip()
        if urlparse(url).netloc not in _PDF_HOSTS and email and _doi(paper):
            response = session.get('https://api.unpaywall.org/v2/' + quote(_doi(paper), safe='/'),
                                   params={'email': email}, timeout=6, allow_redirects=False)
            response.raise_for_status()
            data = response.json()
            if _doi(data) != _doi(paper):
                return []
            url = next((loc['url_for_pdf'] for loc in data.get('oa_locations') or []
                        if urlparse(loc.get('url_for_pdf') or '').netloc in _PDF_HOSTS), '')
        parsed = urlparse(url)
        if parsed.scheme != 'https' or parsed.netloc not in _PDF_HOSTS:
            return []
        with session.get(url, timeout=8, stream=True, allow_redirects=False) as response:
            if response.status_code != 200:
                return []
            payload = bytearray()
            for chunk in response.iter_content(65536):
                payload.extend(chunk)
                if len(payload) > 12 * 1024 * 1024:
                    return []
        if not payload.startswith(b'%PDF-'):
            return []
        reader = PdfReader(BytesIO(payload))
        text = '\n'.join(page.extract_text() or '' for page in reader.pages[:2])
        match = re.search(r'(?im)^\s*abstract\b[\s:—-]+(.{80,6000}?)(?=\n\s*(?:(?:1|I)\.?\s*introduction\b|introduction\b|keywords\b|index terms\b))', text, re.S)
        if not match or not _title(paper) or _title(paper) not in _title({'title': text[:match.start()]}):
            return []
        return [{**paper, 'abstract': ' '.join(match[1].split()), 'abstractSourceUrl': url, 'openAccessUrl': url}]
    except Exception:
        _log.debug('Open PDF abstract unavailable', exc_info=True)
        return []


def recover(papers, progress=lambda info: None, *, session=requests, limit=80, quick=False):
    """Try alternative sources in sequence, keeping original paper IDs intact."""
    restore(papers)
    missing = [paper for paper in papers if needs_abstract(paper)][:limit]
    total = len(missing)
    info = {'target': total, 'recovered': 0, 'attempts': []}
    if not missing:
        return info
    first, last = min(p['year'] for p in missing) - 1, max(p['year'] for p in missing) + 1

    def pending():
        return [paper for paper in missing if needs_abstract(paper)]

    failures = set()

    def fetch(source, subset, call):
        if not subset or source in failures:
            return
        progress({**info, 'source': source, 'remaining': len(pending())})
        try:
            candidates = call()
            recovered = _apply(subset, candidates, source)
            info['recovered'] += recovered
            info['attempts'].append({'source': source, 'requested': len(subset), 'recovered': recovered})
        except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError, ParseError):
            failures.add(source)
            info['attempts'].append({'source': source, 'requested': len(subset), 'status': 'unavailable', 'recovered': 0})
            _log.warning('Abstract recovery source unavailable: %s', source)
        progress({**info, 'source': source, 'remaining': len(pending())})

    # Batch lookup when a paper has a persistent identifier. Skip a provider
    # that already supplied the record without an abstract.
    def pages(batch, reader):
        with ThreadPoolExecutor(max_workers=3) as workers:
            return [record for results in workers.map(lambda p: reader(p, session), batch) for record in results]

    conference = [p for p in pending() if p.get('publisherUrl')]
    fetch('会议官网', conference, lambda: pages(conference, _public_abstract))
    openaire = [p for p in pending() if _doi(p) and 'OpenAIRE' not in (p.get('sources') or [])]
    for offset in range(0, len(openaire), 40):
        batch = openaire[offset:offset+40]
        fetch('OpenAIRE', batch, lambda: paper_sources.openaire_by_dois([_doi(p) for p in batch], first, last, session))

    def finish():
        for paper in missing:
            if not needs_abstract(paper):
                _remember(paper)
        info['remaining'] = len(pending())
        return info

    if quick:
        return finish()

    crossref = [p for p in pending() if _doi(p) and 'Crossref' not in (p.get('sources') or [])]
    def crossref_batch(batch):
        records = []
        def retrieve(paper):
            try:
                return paper_sources.crossref_by_doi(_doi(paper), session)
            except (requests.RequestException, ValueError, TypeError, KeyError):
                return []
        with ThreadPoolExecutor(max_workers=3) as workers:
            for result in workers.map(retrieve, batch):
                records.extend(result)
        return records
    for offset in range(0, len(crossref), 12):
        batch = crossref[offset:offset+12]
        fetch('Crossref', batch, lambda: crossref_batch(batch))

    # Try the same complete title against the preprint corpus, including papers
    # with a different publication DOI. Validate the returned identity again.
    arxiv = [p for p in pending() if is_english_term(p['title']) and 'arXiv' not in (p.get('sources') or [])]
    for offset in range(0, len(arxiv), 5):
        batch = arxiv[offset:offset+5]
        fetch('arXiv', batch, lambda: paper_sources.arxiv_by_titles([p['title'] for p in batch], session))

    # For records with no persistent ID, exact-title matching provides one
    # further chance to obtain an abstract from the remaining providers.
    for source, search in [('OpenAIRE', paper_sources.openaire),
                           ('Crossref', paper_sources.crossref)]:
        for paper in pending():
            if not is_english_term(paper['title']) or source in (paper.get('sources') or []) or _doi(paper) or _arxiv(paper):
                continue
            fetch(source, [paper], lambda: search(paper['title'], paper['year']-1, paper['year']+1, session))
    # Public publisher pages can expose the real author abstract even when
    # the bibliographic record does not contain it.
    publisher = [p for p in pending() if _doi(p).startswith(('10.1007/', '10.1016/', '10.1038/', '10.1109/'))
                 or _arxiv(p) or (p.get('openAccessUrl') or '').startswith('https://arxiv.org/pdf/')]
    for offset in range(0, len(publisher), 12):
        batch = publisher[offset:offset+12]
        fetch('出版社/预印本原文页面', batch, lambda: pages(batch, _public_abstract))
    pdfs = [p for p in pending() if p.get('openAccessUrl') or (_doi(p) and os.getenv('UNPAYWALL_EMAIL'))]
    fetch('公开 PDF', pdfs, lambda: pages(pdfs, _pdf_abstract))
    return finish()
