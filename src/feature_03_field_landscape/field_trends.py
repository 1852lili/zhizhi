"""Time-aware analysis of evidence-linked research entities and paper cards."""
from collections import Counter, defaultdict
import json
import logging

from src.shared.skill_loader import load_task_skill
from src.feature_02_literature_analysis.feature_02_01_chat.zhizhi_agent import _complete, _settings
from src.feature_02_literature_analysis.feature_02_02_paper_analysis.zhizhi_llm import _json_from_text

_log = logging.getLogger(__name__)
_FIELDS = ('problem', 'method', 'contribution', 'results', 'limitations', 'assumptions')


def _series(paper_ids, papers, years, coverage, recent_year):
    ids = sorted(set(paper_ids) & papers.keys(), key=lambda key: (papers[key]['year'], key))
    counts = Counter(papers[key]['year'] for key in ids)
    early_count = sum(counts[y] for y in years if y < recent_year)
    recent_count = sum(counts[y] for y in years if y >= recent_year)
    early_base = sum(coverage[y] for y in years if y < recent_year)
    recent_base = sum(coverage[y] for y in years if y >= recent_year)
    early_share = early_count / early_base if early_base else None
    recent_share = recent_count / recent_base if recent_base else None
    change = round((recent_share - early_share) * 100, 1) if early_share is not None and recent_share is not None else None
    return {'paperIds': ids, 'count': len(ids), 'earlyCount': early_count, 'recentCount': recent_count,
            'earlyShare': round(early_share * 100, 1) if early_share is not None else None,
            'recentShare': round(recent_share * 100, 1) if recent_share is not None else None,
            'shareChange': change,
            'years': [{'year': y, 'count': counts[y], 'denominator': coverage[y],
                       'paperIds': [key for key in ids if papers[key]['year'] == y]} for y in years]}


def _label(row, early_base, recent_base):
    if early_base < 3 or recent_base < 3 or row['count'] < 2:
        return '证据较少'
    if not row['earlyCount'] and row['recentCount'] >= 2:
        return '近期样本新出现'
    if row['shareChange'] >= 5 and row['recentCount'] >= 2:
        return '近期样本占比上升'
    if row['shareChange'] <= -5 and row['earlyCount'] >= 2:
        return '近期样本占比下降'
    return '近期样本占比变化较小'


def _facts(report, papers):
    facts = {}
    for card in report.get('paperCards') or []:
        paper_id = card.get('paperId')
        if paper_id not in papers or card.get('status') != 'ready':
            continue
        for name in _FIELDS:
            for entry in (card.get('facts') or {}).get(name, [])[:2]:
                if not entry.get('text') or not entry.get('quote'):
                    continue
                fact_id = f't{len(facts)}'
                facts[fact_id] = {'factId': fact_id, 'paperId': paper_id, 'year': papers[paper_id]['year'],
                                  'field': name, 'text': entry['text'], 'quote': entry['quote'],
                                  'sourceUrl': card.get('sourceUrl') or papers[paper_id].get('sourceUrl', '')}
    return facts


def _model_threads(report, papers, facts):
    per_paper = defaultdict(list)
    for fact in facts.values():
        per_paper[fact['paperId']].append(fact)
    by_year = defaultdict(list)
    for paper_id in per_paper:
        by_year[papers[paper_id]['year']].append(paper_id)
    # Choose a balanced, deterministic sample across years rather than filling the context with the latest papers.
    for ids in by_year.values():
        ids.sort(key=lambda key: (-papers[key].get('citedByCount', 0), key))
    selected = []
    while len(selected) < 60 and any(by_year.values()):
        for year in sorted(by_year):
            if by_year[year] and len(selected) < 60:
                selected.append(by_year[year].pop(0))
    if len({papers[key]['year'] for key in selected}) < 2:
        return [], selected
    priority = {'problem': 0, 'method': 1, 'contribution': 2, 'results': 3, 'limitations': 4, 'assumptions': 5}
    offered = {}
    catalog = []
    for paper_id in selected:
        entries = sorted(per_paper[paper_id], key=lambda fact: priority[fact['field']])[:4]
        offered.update((entry['factId'], entry) for entry in entries)
        catalog.append({'paperId': paper_id, 'year': papers[paper_id]['year'], 'title': papers[paper_id]['title'],
                        'facts': [{'factId': entry['factId'], 'field': entry['field'],
                                   'text': entry['text'][:240], 'quote': entry['quote'][:300]} for entry in entries]})
    try:
        message = _complete([{'role': 'system', 'content': load_task_skill('field_research_trajectories')},
                             {'role': 'user', 'content': json.dumps({'topic': report['topic'], 'papers': catalog}, ensure_ascii=False)}],
                            choice='none', tools=[], max_tokens=3000)
        value = _json_from_text(message.get('content') or '')
        threads = []
        for item in value.get('threads') or []:
            name, description = item.get('name'), item.get('description')
            if not isinstance(name, str) or not name.strip() or len(name) > 100 or not isinstance(description, str) or not description.strip() or len(description) > 300:
                continue
            milestones = []
            seen = set()
            for entry in (item.get('milestones') or [])[:8]:
                fact_id = entry.get('factId') if isinstance(entry, dict) else None
                fact = offered.get(fact_id) if isinstance(fact_id, str) else None
                if fact and fact['paperId'] not in seen:
                    milestones.append(fact)
                    seen.add(fact['paperId'])
            if len({fact['year'] for fact in milestones}) >= 2:
                threads.append({'name': name.strip(), 'description': description.strip(),
                                'basis': '模型基于代表性论文知识卡片归纳',
                                'milestones': sorted(milestones, key=lambda fact: (fact['year'], fact['paperId']))})
            if len(threads) >= 6:
                break
        return threads, selected
    except (RuntimeError, ValueError, TypeError, KeyError, AttributeError):
        _log.warning('Research trajectory generation unavailable; using repeated graph entities.')
        return [], selected


def build(report, *, use_model=True):
    window = report['window']
    years = list(range(window['fromYear'], window['toYear'] + 1))
    recent_year = window['recentFromYear']
    papers = {paper['id']: paper for paper in report['papers'] if paper['year'] in years}
    facts = _facts(report, papers)
    ready = {card['paperId'] for card in report.get('paperCards') or []
             if card.get('status') == 'ready' and card.get('paperId') in papers and any((card.get('facts') or {}).values())}
    coverage = Counter(papers[key]['year'] for key in ready)
    samples = Counter(paper['year'] for paper in papers.values())
    early_base = sum(coverage[y] for y in years if y < recent_year)
    recent_base = sum(coverage[y] for y in years if y >= recent_year)
    groups = {'method': [], 'problem': []}
    graph = report.get('graph') or {}
    for entity in graph.get('nodes', []):
        if entity.get('type') not in groups:
            continue
        row = _series(set(entity.get('paperIds', [])) & ready, papers, years, coverage, recent_year)
        if not row['count']:
            continue
        row.update(entityId=entity['id'], name=entity['label'], state=_label(row, early_base, recent_base))
        groups[entity['type']].append(row)
    for rows in groups.values():
        rows.sort(key=lambda row: (-row['count'], -row['recentCount'], row['name']))
    frontier = [dict(row, type=kind) for kind, rows in groups.items() for row in rows
                if row['state'] in ('近期样本新出现', '近期样本占比上升')]
    frontier.sort(key=lambda row: (-row['recentCount'], -row['shareChange'], row['name']))

    threads, selected = ([], [])
    if use_model and len(facts) >= 2 and all(_settings()):
        threads, selected = _model_threads(report, papers, facts)
    model_sample_size = len(selected) if threads else 0
    if not threads:
        nodes = {entity['id']: entity for entity in graph.get('nodes', [])}
        for kind in ('problem', 'method'):
            for row in groups[kind]:
                entity = nodes[row['entityId']]
                milestones, seen_years = [], set()
                for entry in sorted(entity.get('evidence', []), key=lambda e: papers.get(e['paperId'], {}).get('year', 0)):
                    paper = papers.get(entry['paperId'])
                    if paper and paper['id'] in ready and paper['year'] not in seen_years and entry.get('quote'):
                        milestones.append({**entry, 'year': paper['year']})
                        seen_years.add(paper['year'])
                if len(milestones) >= 2:
                    threads.append({'name': row['name'], 'description': '该实体在不同年份论文中反复出现，可沿时间查看各论文报告的内容。',
                                    'basis': '图谱同一实体的跨年证据', 'milestones': milestones})
                if len(threads) >= 6:
                    break
            if len(threads) >= 6:
                break
    recent_papers = [paper for paper in papers.values() if paper.get('venueYear', paper['year']) >= recent_year]
    venues = defaultdict(list)
    for paper in recent_papers:
        if paper.get('venueType') in ('conference', 'journal') and paper.get('venue') not in ('', None, '来源未标注'):
            venues[(paper['venueType'], paper['venue'])].append(paper['id'])
    publications = [{'type': kind, 'name': name, 'count': len(ids), 'paperIds': ids,
                     'links': [{'paperId': key, 'year': papers[key].get('venueYear', papers[key]['year']),
                                'url': papers[key].get('venueSourceUrl') or papers[key].get('sourceUrl', '')} for key in ids]}
                    for (kind, name), ids in sorted(venues.items(), key=lambda entry: (-len(entry[1]), entry[0]))]
    report['researchTrends'] = {'coverage': [{'year': y, 'papers': samples[y], 'analyzed': coverage[y]} for y in years],
                                'methods': groups['method'][:15], 'problems': groups['problem'][:15], 'frontiers': frontier[:10],
                                'threads': threads, 'threadSampleSize': model_sample_size, 'recentPublications': publications,
                                'recentUnclassifiedCount': len(recent_papers) - sum(row['count'] for row in publications),
                                'basis': '方法与问题占比按每年具有有效知识卡片的去重论文计算，近两年与前三年比较。检索样本不代表领域全部论文，当年数据可能不完整。'}
    return report
