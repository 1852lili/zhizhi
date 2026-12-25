"""Scholarly database connectors and cross-source deduplication."""
import re
from html import unescape
import xml.etree.ElementTree as ET
from urllib.parse import quote

HEADERS = {'User-Agent': 'ZhizhiResearch/0.1 (field landscape)'}
OPENAIRE_URL = 'https://api.openaire.eu/graph/v4/research-products'
PAPER_TYPES = {'Article': 'journal', 'Conference object': 'conference', 'Preprint': 'preprint', 'Review': 'journal'}


def openaire_paper(work, first_year):
    date = work.get('publicationDate') or ''
    title = ' '.join((work.get('mainTitle') or '').split())
    instances = work.get('instances') or []
    kind = next((PAPER_TYPES[i['type']] for i in instances if i.get('type') in PAPER_TYPES), None)
    if not kind or not title or not work.get('id') or not date[:4].isdigit() or int(date[:4]) < first_year:
        return None
    year = int(date[:4])
    ident = work['id']
    record = 'https://explore.openaire.eu/search/publication?articleId=' + quote(ident, safe='')
    ids = {p['scheme'].lower(): p['value'] for p in reversed(work.get('pids') or []) if p.get('scheme') and p.get('value')}
    doi = ids.get('doi', '')
    urls = [u for i in instances for u in i.get('urls') or [] if u.startswith(('https://', 'http://'))]
    source = 'https://doi.org/' + doi if doi else next(iter(urls), record)
    pdf = next((u for i in instances if (i.get('accessRight') or {}).get('label') in ('OPEN', 'Open Access')
                for u in i.get('urls') or [] if u.startswith(('https://', 'http://')) and
                (re.search(r'\.pdf(?:[?#]|$)', u, re.I) or u.startswith('https://arxiv.org/pdf/'))), '')
    abstract = max((a.strip() for a in work.get('descriptions') or [] if isinstance(a, str)), key=len, default='')
    subjects = [s['subject'] for s in work.get('subjects') or [] if (s.get('subject') or {}).get('value')]
    keywords = list(dict.fromkeys(s['value'] for s in subjects if (s.get('scheme') or '').lower() in ('keyword', 'keywords')))
    impact = (work.get('indicators') or {}).get('citationImpact') or {}
    return {'id': record, 'openaireId': ident, 'title': title, 'year': year, 'date': date,
            'authors': [a['fullName'] for a in work.get('authors') or [] if a.get('fullName')],
            'venue': (work.get('container') or {}).get('name') or '来源未标注', 'venueType': kind, 'venueYear': year,
            'sourceUrl': source, 'openAccessUrl': pdf, 'doi': doi, 'arxivId': ids.get('arxiv', ''),
            'publisherUrl': next((u for u in urls if u.startswith(('https://openaccess.thecvf.com/', 'https://aclanthology.org/'))), ''),
            'topics': list(dict.fromkeys(s['value'] for s in subjects))[:5], 'keywords': keywords,
            'keywordSourceUrl': record, 'abstract': abstract, 'abstractSourceUrl': record if abstract else '',
            'citedByCount': int(impact.get('citationCount') or 0), 'sources': ['OpenAIRE']}


def openaire(query, first_year, last_year, session, *, limit=60, filter_extra=''):
    filters = ['type:publication', 'instances.type:' + '|'.join(PAPER_TYPES),
               f'fromPublicationYear:{first_year}', f'toPublicationYear:{last_year}']
    if filter_extra:
        filters.append(filter_extra)
    params = {'filter': ','.join(filters), 'page_size': limit}
    if query:
        params['search'] = query
    response = session.get(OPENAIRE_URL, params=params, headers=HEADERS, timeout=25)
    response.raise_for_status()
    return [paper for work in response.json().get('results') or [] if isinstance(work, dict)
            and (paper := openaire_paper(work, first_year)) and paper['year'] <= last_year]


def openaire_by_dois(dois, first_year, last_year, session):
    identifiers = {re.sub(r'^https?://(?:dx\.)?doi\.org/', '', doi, flags=re.I).lower() for doi in dois}
    values = [re.sub(r'([\\,|])', r'\\\1', doi) for doi in sorted(identifiers) if doi.startswith('10.')]
    if not values:
        return []
    papers = openaire('', first_year, last_year, session, limit=len(values), filter_extra='pids.value:' + '|'.join(values))
    return [p for p in papers if p['doi'].lower() in identifiers]


def arxiv(query, first_year, last_year, session, *, required_any=()):
    phrase = query.replace('"', ' ')
    constraint = ''
    if required_any:
        terms = [term.replace('"', ' ') for term in required_any]
        constraint = ' AND (' + ' OR '.join(f'abs:"{term}"' for term in terms) + ')'
    response = session.get('https://export.arxiv.org/api/query',
        params={'search_query': f'(ti:"{phrase}" OR abs:"{phrase}"){constraint} AND submittedDate:[{first_year}01010000 TO {last_year}12312359]',
                'start': 0, 'max_results': 100, 'sortBy': 'relevance'}, headers=HEADERS, timeout=20)
    response.raise_for_status()
    return _arxiv_papers(response.content)


def arxiv_by_titles(titles, session):
    # Small batches of exact title phrases also find preprint versions of
    # published papers whose DOI is unavailable on arXiv.
    query = ' OR '.join('ti:"' + title.replace('"', ' ') + '"' for title in titles)
    response = session.get('https://export.arxiv.org/api/query',
        params={'search_query': '(' + query + ')', 'start': 0, 'max_results': min(100, 10 * len(titles))},
        headers=HEADERS, timeout=20)
    response.raise_for_status()
    return _arxiv_papers(response.content)


def _arxiv_papers(content):
    ns = {'a': 'http://www.w3.org/2005/Atom', 'x': 'http://arxiv.org/schemas/atom'}
    papers = []
    for entry in ET.fromstring(content).findall('a:entry', ns):
        url = entry.findtext('a:id', '', ns).replace('http://', 'https://', 1)
        date = entry.findtext('a:published', '', ns)
        title = ' '.join(entry.findtext('a:title', '', ns).split())
        if not url.startswith('https://arxiv.org/abs/') or not date[:4].isdigit() or not title:
            continue
        abstract = ' '.join(entry.findtext('a:summary', '', ns).split())
        identifier = re.sub(r'v\d+$', '', url.split('/abs/', 1)[1])
        papers.append({'id': url, 'title': title, 'year': int(date[:4]), 'date': date[:10], 'authors': [author.text for author in entry.findall('a:author/a:name', ns) if author.text],
            'venue': 'arXiv', 'venueType': 'preprint', 'sourceUrl': url,
            'openAccessUrl': f'https://arxiv.org/pdf/{identifier}', 'topics': [], 'abstract': abstract,
            'citedByCount': 0, 'doi': entry.findtext('x:doi', '', ns), 'arxivId': identifier,
            'sources': ['arXiv'], 'abstractSourceUrl': url if abstract else ''})
    return papers


def crossref_filters(first_year, last_year):
    return f'from-pub-date:{first_year}-01-01,until-pub-date:{last_year}-12-31,has-abstract:true'


def crossref(query, first_year, last_year, session):
    response = session.get('https://api.crossref.org/works', params={
        'query.bibliographic': query, 'filter': crossref_filters(first_year, last_year),
        'rows': 100, 'select': 'DOI,title,published,container-title,type,abstract,author,is-referenced-by-count'},
        headers=HEADERS, timeout=20)
    response.raise_for_status()
    return _crossref_papers(response.json().get('message', {}).get('items', []))


def crossref_by_doi(doi, session):
    response = session.get('https://api.crossref.org/works/' + quote(doi, safe='/'),
                           headers=HEADERS, timeout=12)
    response.raise_for_status()
    return _crossref_papers([response.json().get('message') or {}])


def _crossref_papers(items):
    papers = []
    for item in items:
        parts = (item.get('published') or {}).get('date-parts') or [[]]
        titles = item.get('title') or []
        doi = item.get('DOI') or ''
        if not parts[0] or not titles or not doi or item.get('type') not in ('journal-article', 'proceedings-article', 'posted-content'):
            continue
        title = titles[0]
        abstract = unescape(re.sub(r'<[^>]+>', ' ', item.get('abstract') or '')).strip()
        url = f'https://doi.org/{doi}'
        kind = {'journal-article': 'journal', 'proceedings-article': 'conference', 'posted-content': 'preprint'}[item['type']]
        papers.append({'id': url, 'authors': [name for a in item.get('author') or []
            if (name := a.get('name') or ' '.join(filter(None, [a.get('given'), a.get('family')])))],
            'title': title, 'year': parts[0][0], 'date': '', 'venueYear': parts[0][0], 'venueSourceUrl': url,
            'venue': (item.get('container-title') or ['来源未标注'])[0], 'venueType': kind,
            'sourceUrl': url, 'openAccessUrl': '', 'topics': [], 'abstract': abstract,
            'citedByCount': item.get('is-referenced-by-count') or 0, 'doi': doi, 'arxivId': '',
            'sources': ['Crossref'], 'abstractSourceUrl': url if abstract else ''})
    return papers


def merge_papers(papers, first_year, last_year):
    result, index = [], {}
    for paper in papers:
        if not first_year <= paper['year'] <= last_year:
            continue
        title = re.sub(r'[^\w]+', '', paper['title'].casefold())
        doi = re.sub(r'^https?://(?:dx\.)?doi\.org/', '', paper.get('doi', ''), flags=re.I).lower()
        arxiv_id = re.sub(r'v\d+$', '', paper.get('arxivId', ''))
        keys = [key for key in [('title', title), ('doi', doi), ('arxiv', arxiv_id)] if key[1]]
        existing = next((index[key] for key in keys if key in index), None)
        if existing is None:
            existing = paper
            result.append(existing)
        else:
            existing['sources'] = list(dict.fromkeys(existing['sources'] + paper['sources']))
            if len(paper['abstract']) > len(existing['abstract']):
                existing['abstract'] = paper['abstract']
                existing['abstractSourceUrl'] = paper.get('abstractSourceUrl', '')
            for field in ('openAccessUrl', 'publisherUrl', 'doi', 'arxivId', 'openaireId', 'authors'):
                if not existing.get(field):
                    existing[field] = paper.get(field, '')
            if existing['venueType'] in ('unknown', 'preprint') and paper['venueType'] in ('conference', 'journal'):
                existing['venue'], existing['venueType'] = paper['venue'], paper['venueType']
                existing['venueYear'] = paper.get('venueYear', paper['year'])
                existing['venueSourceUrl'] = paper.get('venueSourceUrl') or paper.get('sourceUrl', '')
            existing['topics'] = list(dict.fromkeys(existing['topics'] + paper['topics']))
            if paper.get('keywords'):
                existing['keywords'] = list(dict.fromkeys(existing.get('keywords', []) + paper['keywords']))
                existing['keywordSourceUrl'] = existing.get('keywordSourceUrl') or paper.get('keywordSourceUrl') or paper.get('sourceUrl', '')
            existing['citedByCount'] = max(existing['citedByCount'], paper['citedByCount'])
            if paper.get('citationExpansion'):
                expansion = existing.setdefault('citationExpansion', [])
                for item in paper['citationExpansion']:
                    if item not in expansion:
                        expansion.append(item)
        for key in keys:
            index[key] = existing
    return result
