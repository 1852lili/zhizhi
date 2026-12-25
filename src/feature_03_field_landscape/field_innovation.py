"""Evidence-backed research hypotheses and bounded literature overlap checks."""
from collections import defaultdict
from datetime import datetime, timezone
import json
import logging
import re
from xml.etree.ElementTree import ParseError

import requests

from src.feature_03_field_landscape import paper_sources as field_paper_sources
from .query_optimizer import is_english_term
from src.shared.skill_loader import load_task_skill
from src.feature_02_literature_analysis.feature_02_01_chat.zhizhi_agent import _complete, _settings
from src.feature_02_literature_analysis.feature_02_02_paper_analysis.zhizhi_llm import _json_from_text

_log = logging.getLogger(__name__)
_FIELDS = ('title', 'gap', 'hypothesis', 'mechanism', 'contribution', 'experiment', 'failureConditions')
_STATES = {'overlap', 'partial', 'different'}


def _normalized(value):
    return ' '.join(value.split())


def _model(task, payload, max_tokens):
    response = _complete([{'role': 'system', 'content': load_task_skill(task)},
                          {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}],
                         choice='none', tools=[], max_tokens=max_tokens)
    return _json_from_text(response.get('content') or '')


def _catalog(report):
    papers = {paper['id']: paper for paper in report['papers']}
    by_year = defaultdict(list)
    for card in report.get('paperCards') or []:
        paper = papers.get(card.get('paperId'))
        if paper and card.get('status') == 'ready':
            by_year[paper['year']].append(card)
    core = set(report.get('layers', {}).get('coreIds', []))
    for cards in by_year.values():
        cards.sort(key=lambda card: (-bool(card.get('facts', {}).get('limitations')), -papers[card['paperId']].get('citedByCount', 0), card['paperId']))
        cards.sort(key=lambda card: card['paperId'] not in core)
    selected = []
    while len(selected) < 40 and any(by_year.values()):
        for year in sorted(by_year):
            if by_year[year] and len(selected) < 40:
                selected.append(by_year[year].pop(0))
    facts, catalog = {}, []
    for card in selected:
        paper = papers[card['paperId']]
        entries = []
        for field in ('problem', 'limitations', 'method', 'assumptions', 'results', 'contribution'):
            for entry in card.get('facts', {}).get(field, [])[:1]:
                if not entry.get('quote') or not entry.get('text'):
                    continue
                fact = {'factId': f'i{len(facts)}', 'paperId': paper['id'], 'title': paper['title'], 'year': paper['year'],
                        'field': field, 'text': entry['text'], 'quote': entry['quote'],
                        'sourceUrl': card.get('sourceUrl') or paper.get('sourceUrl', '')}
                facts[fact['factId']] = fact
                entries.append({'factId': fact['factId'], 'field': field, 'text': fact['text'][:240], 'quote': fact['quote'][:280]})
        source = report.get('coreEvidence', {}).get(paper['id'], {})
        for passage in source.get('passages', []):
            key = f'i{len(facts)}'
            fact = {'factId': key, 'paperId': paper['id'], 'title': paper['title'], 'year': paper['year'],
                    'field': 'passage', 'text': f"正文第 {passage['page']} 页", 'quote': passage['text'],
                    'sourceUrl': source['url'] + f"#page={passage['page']}"}
            facts[key] = fact
            entries.append({k: fact[k] for k in ('factId', 'field', 'text', 'quote')})
        if entries:
            catalog.append({'paperId': paper['id'], 'title': paper['title'], 'year': paper['year'], 'facts': entries})
    return facts, catalog


def _candidates(report):
    facts, catalog = _catalog(report)
    if len(catalog) < 2:
        return [], len(catalog)
    trends = report.get('researchTrends') or {}
    graph = report.get('graph') or {}
    nodes = {node['id']: node for node in graph.get('nodes', [])}
    relevant_ids = {paper['paperId'] for paper in catalog}
    direct = [{'from': nodes[edge['from']]['label'], 'to': nodes[edge['to']]['label'], 'type': edge['type'],
               'paperIds': sorted(set(edge.get('paperIds', [])) & relevant_ids)}
              for edge in graph.get('edges', []) if edge.get('from') in nodes and edge.get('to') in nodes
              and nodes[edge['from']]['type'] == 'method' and edge.get('evidence') and set(edge.get('paperIds', [])) & relevant_ids][:25]
    payload = {'topic': report['topic'], 'papers': catalog, 'relations': direct,
               'paths': [path for path in report.get('graphAnalysis', {}).get('paths', [])
                         if set(path['paperIds']) <= relevant_ids],
               'frontiers': [row['name'] for row in trends.get('frontiers', [])[:8]],
               'threads': [{'name': row['name'], 'description': row['description']} for row in trends.get('threads', [])[:6]]}
    result = _model('field_innovation_candidates', payload, 3500)
    candidates = []
    for item in (result.get('candidates') or [])[:3]:
        if not isinstance(item, dict) or any(not isinstance(item.get(field), str) or not 3 <= len(item[field].strip()) <= 600 for field in _FIELDS):
            continue
        evidence = [facts[key] for key in dict.fromkeys(key for key in (item.get('evidenceIds') or []) if isinstance(key, str) and key in facts)]
        if len({entry['paperId'] for entry in evidence}) < 2 or not any(entry['field'] in ('problem', 'limitations') for entry in evidence):
            continue
        queries = item.get('queries')
        if (not isinstance(queries, list) or len(queries) != 3 or any(not is_english_term(query) or not 5 <= len(query.strip()) <= 120 for query in queries)
            or len({_normalized(query).casefold() for query in queries}) != 3):
            continue
        candidates.append({**{key: item[key].strip() for key in _FIELDS}, 'evidence': evidence,
                           'paperIds': list(dict.fromkeys(entry['paperId'] for entry in evidence)),
                           'queries': [_normalized(query) for query in queries]})
    return candidates, len(catalog)


def _search(query, session, unavailable):
    year = datetime.now(timezone.utc).year
    papers, log = [], []
    for name, provider in (('OpenAIRE', field_paper_sources.openaire), ('arXiv', field_paper_sources.arxiv), ('Crossref', field_paper_sources.crossref)):
        if name in unavailable:
            log.append({'source': name, 'status': 'skipped_unavailable', 'count': 0})
            continue
        try:
            matches = provider(query, 1900, year, session)
            papers.extend(matches)
            log.append({'source': name, 'status': 'ok', 'count': len(matches)})
            if sum(bool(p.get('abstract')) for p in papers) >= 10:
                break
        except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError, ParseError):
            unavailable.add(name)
            log.append({'source': name, 'status': 'unavailable', 'count': 0})
    return papers, log


def _review(candidate, papers, external_ids=()):
    abstracts = [paper for paper in papers if paper.get('abstract')]
    if not abstracts:
        return [], []
    terms = set(re.findall(r'[a-z0-9]+', ' '.join(candidate['queries']).casefold()))
    def rank(paper):
        title = set(re.findall(r'[a-z0-9]+', paper['title'].casefold()))
        abstract = set(re.findall(r'[a-z0-9]+', paper['abstract'].casefold()))
        return (3 * len(terms & title) + len(terms & abstract), paper.get('year', 0))
    abstracts.sort(key=rank, reverse=True)
    external_ids = set(external_ids)
    selected = [paper for paper in abstracts if paper['id'] in external_ids][:10]
    selected += [paper for paper in abstracts if paper['id'] not in external_ids][:15 - len(selected)]
    selected_ids = {paper['id'] for paper in selected}
    selected += [paper for paper in abstracts if paper['id'] not in selected_ids][:15 - len(selected)]
    offered = {f'p{index}': paper for index, paper in enumerate(selected)}
    payload = {'candidate': {key: candidate[key] for key in _FIELDS},
               'papers': [{'paperId': key, 'title': paper['title'], 'year': paper['year'], 'abstract': paper['abstract'][:3500]}
                          for key, paper in offered.items()]}
    reply = _model('field_innovation_review', payload, 2600)
    comparisons = []
    seen = set()
    for item in reply.get('comparisons') or []:
        if not isinstance(item, dict):
            continue
        paper_id, stance, quote, discussion = (item.get(key) for key in ('paperId', 'stance', 'quote', 'discussion'))
        paper = offered.get(paper_id) if isinstance(paper_id, str) else None
        if (paper and paper_id not in seen and stance in _STATES and isinstance(quote, str) and isinstance(discussion, str)
            and 8 <= len(_normalized(quote)) <= 800 and _normalized(quote) in _normalized(paper['abstract'][:3500]) and discussion.strip()):
            seen.add(paper_id)
            comparisons.append({'paperId': paper['id'], 'title': paper['title'], 'year': paper['year'],
                                'sourceUrl': paper.get('abstractSourceUrl') or paper.get('sourceUrl', ''),
                                'stance': stance, 'quote': _normalized(quote), 'discussion': discussion.strip()[:600]})
        if len(comparisons) >= 5:
            break
    unresolved = [item.strip()[:300] for item in (reply.get('unresolved') or []) if isinstance(item, str) and item.strip()][:3]
    return comparisons, unresolved


def build(report, *, session=requests, progress=lambda stage, done, total: None):
    output = {'status': 'insufficient_evidence', 'candidates': [], 'analyzedPaperCount': 0,
              'basis': '创新候选基于已有摘要及外部文献核查，仍需全文与实验验证。检索未找到同类工作不能证明原创性。'}
    report['innovation'] = output
    if not all(_settings()):
        output['status'] = 'model_unavailable'
        return report
    try:
        candidates, count = _candidates(report)
        output['analyzedPaperCount'] = count
    except (RuntimeError, ValueError, TypeError, KeyError, AttributeError):
        _log.warning('Innovation candidate generation failed.')
        output['status'] = 'model_failed'
        return report
    if not candidates:
        return report
    unavailable = set()
    output['status'] = 'checking'
    progress('checking', 0, len(candidates))
    year = datetime.now(timezone.utc).year
    for index, candidate in enumerate(candidates, 1):
        external, logs = [], []
        for query in candidate['queries']:
            retrieved, log = _search(query, session, unavailable)
            external.extend(retrieved)
            logs.append({'query': query, 'sources': log})
            progress('searching', index - 1, len(candidates))
        # Merge copies because provider reconciliation mutates records; never modify the saved corpus.
        candidates_papers = [dict(paper) for paper in external]
        candidates_papers += [dict(paper, sources=paper.get('sources', ['本轮语料'])) for paper in report['papers'] if paper.get('abstract')]
        papers = field_paper_sources.merge_papers(candidates_papers, 1900, year)
        external_ids = {paper['id'] for paper in external}
        comparisons, unresolved = [], []
        try:
            comparisons, unresolved = _review(candidate, papers, external_ids)
        except (RuntimeError, ValueError, TypeError, KeyError, AttributeError):
            _log.warning('Innovation overlap review unavailable for one candidate.')
        external_checks = sum(any(source['status'] == 'ok' for source in log['sources']) for log in logs)
        for comparison in comparisons:
            comparison['retrievedExternally'] = comparison['paperId'] in external_ids
        status = ('发现可能高度重合的方案，需调整' if any(row['stance'] == 'overlap' for row in comparisons)
                  else '存在部分重合，需明确差异' if any(row['stance'] == 'partial' for row in comparisons)
                  else '初步存在机制差异，仍需验证' if any(row['retrievedExternally'] for row in comparisons) and external_checks == 3
                  else '相近工作核查证据不足')
        candidate.update(searchLog=logs, checkedAt=datetime.now(timezone.utc).isoformat(), externalSearchCount=external_checks, retrievedCount=len(papers),
                         externalAbstractCount=sum(bool(paper.get('abstract')) for paper in field_paper_sources.merge_papers([dict(p) for p in external], 1900, year)),
                         comparisons=comparisons, unresolved=unresolved, status=status)
        output['candidates'].append(candidate)
        progress('checking', index, len(candidates))
    output['status'] = 'completed'
    return report
