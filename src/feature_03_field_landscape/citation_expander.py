"""Expand confirmed papers using scholarly citation APIs without fetching PDFs."""
import re
from urllib.parse import quote

import requests

from src.feature_03_field_landscape import paper_sources


def expand(seeds, first_year, last_year, session, *, progress=lambda info: None):
    candidates, records = [], []
    unavailable = set()

    def retrieve(source, direction, seed, fetch):
        record = {'source': source, 'query': f'{direction}: {seed["title"]}', 'seedId': seed['id'], 'direction': direction}
        records.append(record)
        if source in unavailable:
            record['status'] = 'unavailable'
            return
        progress(record)
        try:
            items = [p for p in fetch() if first_year <= p['year'] <= last_year]
            record['retrieved'] = len(items)
            for paper in items:
                paper['citationExpansion'] = [{'seedId': seed['id'], 'direction': direction}]
            candidates.extend(items)
        except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError) as exc:
            record['status'] = 'unavailable'
            if isinstance(exc, requests.RequestException) and getattr(getattr(exc, 'response', None), 'status_code', None) in (401, 403, 429, 503):
                unavailable.add(source)

    def references(doi):
        response = session.get('https://api.crossref.org/works/' + quote(doi, safe='/'),
                               headers=paper_sources.HEADERS, timeout=10)
        response.raise_for_status()
        refs = (response.json().get('message') or {}).get('reference') or []
        identifiers = list(dict.fromkeys(r['DOI'] for r in refs if r.get('DOI')))[:40]
        return paper_sources.openaire_by_dois(identifiers, first_year, last_year, session)

    for seed in seeds:
        doi = re.sub(r'^https?://(?:dx\.)?doi\.org/', '', seed.get('doi') or '', flags=re.I)
        if doi.startswith('10.'):
            retrieve('Crossref + OpenAIRE', 'references', seed, lambda: references(doi))
    return candidates, records
