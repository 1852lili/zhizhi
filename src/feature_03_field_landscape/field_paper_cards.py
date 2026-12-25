"""Extract reusable, source-checked contribution cards from paper abstracts."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import logging

from psycopg.types.json import Jsonb
from src.shared import pg_storage
from src.shared.skill_loader import load_task_skill
from src.feature_02_literature_analysis.feature_02_01_chat.zhizhi_agent import _complete, _settings
from src.feature_02_literature_analysis.feature_02_02_paper_analysis.zhizhi_llm import _json_from_text


FIELDS = ('problem', 'method', 'contribution', 'datasets', 'metrics', 'results', 'limitations', 'assumptions')
BATCH_SIZE = 4
_log = logging.getLogger(__name__)


def _normalized(text):
    return ' '.join(text.split())


def _abstract(paper):
    return _normalized(paper.get('abstract') or '')[:6000]


def fingerprint(paper, rules):
    material = json.dumps([rules, paper['title'], _abstract(paper)], ensure_ascii=False)
    return hashlib.sha256(material.encode('utf-8')).hexdigest()


def _validate(item, paper):
    if not isinstance(item, dict) or not isinstance(item.get('facts'), dict):
        return None
    facts = {}
    abstract = _abstract(paper)
    for field in FIELDS:
        entries = item['facts'].get(field)
        if not isinstance(entries, list):
            return None
        facts[field] = []
        for entry in entries[:3]:
            if not isinstance(entry, dict):
                continue
            text, quote = entry.get('text'), entry.get('quote')
            if not isinstance(text, str) or not isinstance(quote, str):
                continue
            quote = _normalized(quote)
            if 8 <= len(quote) <= 800 and quote in abstract and 1 <= len(text.strip()) <= 350:
                facts[field].append({'text': text.strip(), 'quote': quote})
    if not any(facts.values()):
        return None
    return facts


def _extract_batch(papers, rules):
    accepted = {}
    pending = {paper['id']: paper for paper in papers}
    for _ in range(2):
        if not pending:
            break
        payload = [{'paperId': paper['id'], 'title': paper['title'], 'abstract': _abstract(paper)}
                   for paper in pending.values()]
        try:
            response = _complete([{'role': 'system', 'content': rules},
                                  {'role': 'user', 'content': json.dumps({'papers': payload}, ensure_ascii=False)}],
                                 choice='none', tools=[], max_tokens=3500)
            value = _json_from_text(response.get('content') or '')
            for item in value.get('cards') or []:
                if not isinstance(item, dict) or not isinstance(item.get('paperId'), str):
                    continue
                paper = pending.get(item['paperId'])
                if paper and (facts := _validate(item, paper)):
                    accepted[paper['id']] = facts
                    pending.pop(paper['id'])
        except RuntimeError as error:
            if 'HTTP 403' in str(error) or 'HTTP 401' in str(error):
                _log.warning('Paper-card model access denied; skipping retry.')
                break
            _log.warning('A paper-card batch could not be extracted; remaining papers will be retried.')
        except (ValueError, TypeError, KeyError):
            _log.warning('A paper-card batch could not be extracted; remaining papers will be retried.')
    return accepted


def _cached(owner, fingerprints):
    if not fingerprints:
        return {}
    with pg_storage.connect() as db:
        rows = db.execute('SELECT fingerprint,card FROM zz_field_paper_cards WHERE owner_id=%s AND fingerprint=ANY(%s)',
                          (owner, list(fingerprints))).fetchall()
    return {row['fingerprint']: row['card'] for row in rows}


def _save(owner, fingerprint_value, facts):
    with pg_storage.connect() as db:
        db.execute('''INSERT INTO zz_field_paper_cards(owner_id,fingerprint,card) VALUES(%s,%s,%s)
            ON CONFLICT(owner_id,fingerprint) DO NOTHING''', (owner, fingerprint_value, Jsonb(facts)))


def extract(papers, owner, progress=lambda cards: None):
    """Return one card per input, preserving failed/missing entries and reusable successful facts."""
    rules = load_task_skill('field_paper_cards')
    cards, fingerprints, pending = {}, {}, []
    for paper in papers:
        paper_id = paper['id']
        cards[paper_id] = {'paperId': paper_id, 'sourceDepth': 'abstract' if _abstract(paper) else 'metadata',
                           'sourceUrl': paper.get('abstractSourceUrl') or paper.get('sourceUrl', ''),
                           'status': 'pending' if _abstract(paper) else 'missing_abstract', 'facts': {}}
        if _abstract(paper):
            fingerprints[paper_id] = fingerprint(paper, rules)
    cached = _cached(owner, fingerprints.values())
    configured = all(_settings())
    for paper in papers:
        paper_id = paper['id']
        if paper_id not in fingerprints:
            continue
        facts = cached.get(fingerprints[paper_id])
        if facts:
            cards[paper_id].update(status='ready', facts=facts, cached=True)
        elif configured:
            pending.append(paper)
        else:
            cards[paper_id]['status'] = 'model_unavailable'
    progress(list(cards.values()))
    batches = [pending[i:i+BATCH_SIZE] for i in range(0, len(pending), BATCH_SIZE)]
    with ThreadPoolExecutor(max_workers=3) as workers:
        futures = {workers.submit(_extract_batch, batch, rules): batch for batch in batches}
        for future in as_completed(futures):
            accepted = future.result()
            for paper in futures[future]:
                paper_id = paper['id']
                if facts := accepted.get(paper_id):
                    _save(owner, fingerprints[paper_id], facts)
                    cards[paper_id].update(status='ready', facts=facts, cached=False)
                else:
                    cards[paper_id]['status'] = 'failed'
            progress(list(cards.values()))
    return list(cards.values())
