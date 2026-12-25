"""A separate, metadata-based field landscape over at least twenty papers."""
from __future__ import annotations

import logging
import json
import uuid
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from psycopg.types.json import Jsonb

from src.shared import pg_storage
from src.feature_03_field_landscape import field_paper_cards
from src.feature_03_field_landscape import field_knowledge_graph
from src.feature_03_field_landscape import field_trends
from src.feature_03_field_landscape import field_innovation
from src.feature_03_field_landscape import graph_analysis
from src.feature_03_field_landscape import field_lineage
from src.feature_03_field_landscape import abstract_recovery
from src.feature_03_field_landscape.relevance_screener import core_passages
from src.feature_03_field_landscape import query_optimizer
from src.feature_03_field_landscape.search_workflow import collect, InsufficientPapers, LANDSCAPE_ABSTRACT_TARGET
from src.shared.skill_loader import load_task_skill
from src.feature_02_literature_analysis.feature_02_01_chat.zhizhi_agent import _complete, _settings
from src.feature_02_literature_analysis.feature_02_02_paper_analysis.zhizhi_llm import _json_from_text

_log = logging.getLogger(__name__)
_workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix='field-landscape')




def _owner_space(db, root, space_id):
    owner = pg_storage.owner_for_root(db, root)
    if not isinstance(space_id, str) or not space_id:
        raise ValueError('请先选择研究空间。')
    if not db.execute('SELECT 1 FROM zz_spaces WHERE owner_id=%s AND id=%s', (owner, space_id)).fetchone():
        raise ValueError('研究空间不存在。')
    return owner




def analyze(topic, corpus):
    papers = corpus['papers']
    recent_year = corpus['lastYear'] - 1
    years = Counter(p['year'] for p in papers)
    recent = [p for p in papers if p['year'] >= recent_year]
    venues = Counter((p['venue'], p['venueType']) for p in recent if p['venue'] != '来源未标注')
    topic_papers = defaultdict(list)
    for paper in papers:
        for term in paper['topics']:
            topic_papers[term].append(paper)
    themes = sorted(topic_papers, key=lambda term: (-len(topic_papers[term]), term))[:8]
    totals = corpus.get('yearlyCounts') or {}
    trend = [{'year': year, 'count': totals.get(year, years[year])} for year in range(corpus['firstYear'], corpus['lastYear'] + 1)]
    venue_rows = [{'name': name, 'type': kind, 'count': count,
                   'paperIds': [p['id'] for p in recent if p['venue'] == name and p['venueType'] == kind]}
                  for (name, kind), count in venues.most_common(10)]
    theme_rows = []
    for term in themes:
        linked = topic_papers[term]
        recent_count = sum(p['year'] >= recent_year for p in linked)
        theme_rows.append({'name': term, 'count': len(linked), 'recentCount': recent_count,
                           'paperIds': [p['id'] for p in linked]})
    nodes = [{'id': 'field', 'type': 'field', 'label': topic}]
    edges = []
    for index, theme in enumerate(theme_rows):
        node_id = f'theme:{index}'
        nodes.append({'id': node_id, 'type': 'theme', 'label': theme['name'], 'paperIds': theme['paperIds']})
        edges.append({'from': 'field', 'to': node_id, 'type': 'hasTheme', 'paperIds': theme['paperIds']})
    venue_ids = {}
    for paper in papers:
        nodes.append({'id': paper['id'], 'type': 'paper', 'label': paper['title'], 'year': paper['year'], 'sourceUrl': paper['sourceUrl']})
        if paper['venue'] != '来源未标注':
            if paper['venue'] not in venue_ids:
                venue_ids[paper['venue']] = f'venue:{len(venue_ids)}'
                nodes.append({'id': venue_ids[paper['venue']], 'type': 'venue', 'label': paper['venue']})
            edges.append({'from': paper['id'], 'to': venue_ids[paper['venue']], 'type': 'publishedIn', 'paperIds': [paper['id']]})
        year_id = f"year:{paper['year']}"
        if not any(item['id'] == year_id for item in nodes):
            nodes.append({'id': year_id, 'type': 'year', 'label': str(paper['year'])})
        edges.append({'from': paper['id'], 'to': year_id, 'type': 'publishedInYear', 'paperIds': [paper['id']]})
        for index, theme in enumerate(theme_rows):
            if theme['name'] in paper['topics']:
                edges.append({'from': f'theme:{index}', 'to': paper['id'], 'type': 'classifiedAs', 'paperIds': [paper['id']]})
    # Opportunity cards are research hypotheses. Metadata co-occurrence is never treated as proof of a gap.
    opportunities = []
    for theme in sorted(theme_rows, key=lambda item: (-item['recentCount'], -item['count']))[:3]:
        if theme['recentCount'] == 0:
            continue
        refs = [p for p in recent if p['id'] in theme['paperIds']][:3]
        opportunities.append({
            'title': f"核查“{theme['name']}”方向的未解决问题",
            'basis': f"本次检索样本中，该主题关联 {theme['count']} 篇论文，其中近两年 {theme['recentCount']} 篇。",
            'nextStep': '精读代表论文的局限、基线与消融实验，提出一个可被对照实验否证的改动。',
            'status': '待全文核对的研究假设', 'paperIds': [p['id'] for p in refs]})
    report = {'topic': topic, 'source': '、'.join(corpus.get('sources', ['OpenAIRE'])), 'searchedAs': corpus['query'],
            'unavailableSources': corpus.get('unavailableSources', []),
            'screening': corpus.get('screening'),
            'retrievedAt': corpus['retrievedAt'], 'window': {'fromYear': corpus['firstYear'], 'toYear': corpus['lastYear'],
            'recentFromYear': recent_year}, 'sampleSize': len(papers), 'recentCount': len(recent),
            'trend': trend, 'trendBasis': '同检索条件年度总量' if totals else '本次检索样本年度分布',
            'venues': venue_rows, 'themes': theme_rows,
            'ontology': {'nodeTypes': ['field', 'theme', 'paper', 'venue', 'year'],
                         'edgeTypes': ['hasTheme', 'classifiedAs', 'publishedIn', 'publishedInYear']},
            'graph': {'nodes': nodes, 'edges': edges}, 'opportunities': opportunities, 'papers': papers,
            'methodNote': ('年度数据按相同检索词分年查询。' if totals else '年度数据为本次去重检索样本的分布。') + '当年数据尚未完整；来源和主题仅覆盖本次检索样本。主题关系来自元数据，未核对全文。突破口是待验证假设，需核对实验条件和遗漏文献。'}
    if corpus.get('layers'):
        report['layers'] = corpus['layers']
    return report


def synthesize(report, *, overview_only=False):
    """Use configured model on abstracts only; preserve the evidence-based fallback."""
    key, base, model = _settings()
    abstracts = [paper for paper in report['papers'] if paper['abstract']]
    if not all((key, base, model)) or len(abstracts) < 12:
        report['synthesisStatus'] = 'metadata_only'
        return report
    recent_year = report['window']['recentFromYear']
    selected = (sorted((paper for paper in abstracts if paper['year'] >= recent_year),
                       key=lambda paper: -paper['citedByCount'])[:20]
                + sorted((paper for paper in abstracts if paper['year'] < recent_year),
                         key=lambda paper: -paper['citedByCount'])[:10])
    catalog = [{'id': paper['id'], 'title': paper['title'], 'year': paper['year'],
                'venue': paper['venue'], 'abstract': paper['abstract'][:850]} for paper in selected]
    allowed = {paper['id'] for paper in selected}
    try:
        payload = {'topic': report['topic'], 'papers': catalog}
        if overview_only and report.get('researchTrends'):
            trends = report['researchTrends']
            payload['researchTrends'] = {'coverage': trends['coverage'], 'threads': [thread['name'] for thread in trends['threads']],
                                         'frontiers': [{key: item[key] for key in ('name', 'state', 'count', 'recentCount')} for item in trends['frontiers']]}
        response = _complete([
            {'role': 'system', 'content': load_task_skill('field_landscape_overview' if overview_only else 'field_landscape')},
            {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)},
        ], choice='none', tools=[], max_tokens=600 if overview_only else 1700)
        value = _json_from_text(response.get('content') or '')
        overview = value.get('overview')
        if not isinstance(overview, str) or not 20 <= len(overview) <= 350:
            raise ValueError('领域观察格式无效。')
        ideas = []
        for item in (value.get('opportunities') or [])[:3]:
            if not isinstance(item, dict):
                continue
            refs = item.get('paperIds')
            if (not isinstance(refs, list) or not 2 <= len(refs) <= 6
                or any(ref not in allowed for ref in refs)):
                continue
            fields = {name: item.get(name) for name in ('title', 'basis', 'nextStep')}
            if any(not isinstance(text, str) or not 8 <= len(text.strip()) <= 400 for text in fields.values()):
                continue
            ideas.append({**fields, 'paperIds': list(dict.fromkeys(refs)),
                          'status': '基于摘要的待验证研究假设'})
        report['overview'] = overview.strip()
        report['synthesisStatus'] = 'abstract_based'
        if ideas and not overview_only:
            report['opportunities'] = ideas
    except (RuntimeError, ValueError, TypeError, KeyError):
        _log.warning('Abstract synthesis unavailable; retaining metadata results.', exc_info=True)
        report['synthesisStatus'] = 'metadata_only'
    return report


def _recover_and_extract(report, owner, save_progress):
    papers = report['papers']
    existing = {c['paperId']: c for c in report.get('paperCards', [])}
    ready = {key: card for key, card in existing.items() if card.get('status') == 'ready' and any(card.get('facts', {}).values())}
    layers = report.get('layers')
    available_years = {p['year'] for p in papers if not abstract_recovery.needs_abstract(p)}
    missing = sorted((p for p in papers if abstract_recovery.needs_abstract(p)),
                     key=lambda p: p['year'] in available_years)
    # Preserve the agreed abstract-analysis budget for large literature sets.
    budget = max(0, LANDSCAPE_ABSTRACT_TARGET - (len(papers) - len(missing)))
    missing_years = len({p['year'] for p in missing} - available_years)
    limit = min(len(missing), max(budget, missing_years))

    def recovery_progress(info):
        report['abstractProgress'] = info
        save_progress(list(existing.values()))

    report['abstractRecovery'] = abstract_recovery.recover(missing, recovery_progress, limit=limit)
    report.pop('abstractProgress', None)
    if layers:
        available = [p for p in papers if p.get('abstract')]
        representatives = {}
        for paper in available:
            representatives.setdefault(paper['year'], paper)
        ordered = {p['id']: p for p in [*representatives.values(), *available, *papers]}
        chosen = list(dict.fromkeys([*ready, *ordered]))[:max(LANDSCAPE_ABSTRACT_TARGET, len(ready))]
        layers['analysisIds'] = chosen
        layers['abstractAvailable'] = len(available)
        layers['coreIds'] = list(dict.fromkeys([*layers.get('coreIds', []), *[p['id'] for p in available]]))[:20]
    else:
        chosen = [p['id'] for p in papers]
    chosen_set = set(chosen)
    to_extract = [p for p in papers if p['id'] in chosen_set and p['id'] not in ready]
    # Never discard existing successful cards even if a model call now fails.
    def merge(cards):
        current = {c['paperId']: c for c in cards}
        return [ready[key] if key in ready else current[key] for key in chosen if key in ready or key in current]

    extracted = field_paper_cards.extract(to_extract, owner, lambda cards: save_progress(merge(cards))) if to_extract else []
    report['paperCards'] = merge(extracted)
    save_progress(report['paperCards'])
    return len(ready), sum(c['status'] == 'ready' for c in report['paperCards'])


def _run(root, owner, space_id, record_id, topic):
    result = {}
    def search_progress(info):
        with pg_storage.connect() as db:
            db.execute('''UPDATE zz_field_landscapes SET result=%s,updated_at=now()
                WHERE owner_id=%s AND space_id=%s AND id=%s''',
                (Jsonb({'searchProgress': info}), owner, space_id, record_id))
    def save_progress(cards):
        result['paperCards'] = cards
        with pg_storage.connect() as db:
            db.execute('''UPDATE zz_field_landscapes SET result=%s,updated_at=now()
                WHERE owner_id=%s AND space_id=%s AND id=%s''',
                (Jsonb(result), owner, space_id, record_id))
    def graph_progress(done, total):
        result['graphProgress'] = {'done': done, 'total': total}
        save_progress(result['paperCards'])
    def innovation_progress(stage, done, total):
        result['innovationProgress'] = {'stage': stage, 'done': done, 'total': total}
        save_progress(result['paperCards'])
    try:
        result = analyze(topic, collect(topic, progress=search_progress, layered=True))
        layers = result.get('layers', {})
        _recover_and_extract(result, owner, save_progress)
        def core_progress(done, total):
            result['coreProgress'] = {'done': done, 'total': total}
            save_progress(result['paperCards'])

        facts = {c['paperId']: c['facts'] for c in result['paperCards']}
        needs_evidence = [p for p in result['papers'] if p['id'] in layers.get('coreIds', [])
                          and not all(facts.get(p['id'], {}).get(k) for k in ('method', 'results', 'limitations'))]
        result['coreEvidence'] = core_passages(needs_evidence, core_progress)
        result.pop('coreProgress', None)
        result = field_knowledge_graph.build(result, progress=graph_progress)
        result['graphAnalysis'] = graph_analysis.analyze(result)
        def lineage_progress(done, total):
            result['lineageProgress'] = {'done': done, 'total': total}
            save_progress(result['paperCards'])
        result['lineage'] = field_lineage.build(result, progress=lineage_progress)
        result.pop('lineageProgress', None)
        result['trendProgress'] = 'running'
        save_progress(result['paperCards'])
        result = field_trends.build(result)
        result.pop('trendProgress', None)
        save_progress(result['paperCards'])
        result = synthesize(result, overview_only=True)
        innovation_progress('generating', 0, 0)
        result = field_innovation.build(result, progress=innovation_progress)
        result.pop('innovationProgress', None)
        status, error = 'finished', ''
    except Exception as exc:
        _log.warning('Field landscape failed.', exc_info=True)
        if result:
            status, error = 'finished', '领域研讨部分分析未全部完成，可重新生成以补齐。'
            result['cardError'] = error
            result.pop('coreProgress', None)
            result.pop('abstractProgress', None)
            result.pop('lineageProgress', None)
            result.pop('trendProgress', None)
            result.pop('innovationProgress', None)
        elif isinstance(exc, InsufficientPapers):
            status, error = 'failed', str(exc)
            result = {'screening': exc.screening, 'retrievedPapers': exc.papers}
        else:
            status, error = 'failed', str(exc) if isinstance(exc, ValueError) else '文献来源暂时不可用，请稍后重试。'
    with pg_storage.connect() as db:
        db.execute('''UPDATE zz_field_landscapes SET status=%s,result=%s,error=%s,updated_at=now()
            WHERE owner_id=%s AND space_id=%s AND id=%s''',
            (status, Jsonb(result), error, owner, space_id, record_id))


def start(root, space_id, topic):
    if not isinstance(topic, str) or not 2 <= len(topic.strip()) <= 160:
        raise ValueError('请输入 2–160 字的研究方向。')
    topic = topic.strip()
    with pg_storage.connect() as db:
        owner = _owner_space(db, root, space_id)
        record_id = uuid.uuid4().hex
        db.execute('''INSERT INTO zz_field_landscapes(owner_id,space_id,id,topic,status)
            VALUES(%s,%s,%s,%s,'running')''', (owner, space_id, record_id, topic))
    _workers.submit(_run, root, owner, space_id, record_id, topic)
    return {'id': record_id}


def rebuild_lineage(root, space_id, record_id, *, rebuild_analysis=False):
    if not isinstance(record_id, str) or not record_id:
        raise ValueError('请选择研讨记录。')
    with pg_storage.connect() as db:
        owner = _owner_space(db, root, space_id)
        row = db.execute('''SELECT result,error FROM zz_field_landscapes
            WHERE owner_id=%s AND space_id=%s AND id=%s AND status='finished' FOR UPDATE''',
            (owner, space_id, record_id)).fetchone()
        if not row or not row['result'].get('papers'):
            raise ValueError('仅可对已有论文的已完成研讨重新归类。')
        result = row['result']
        previous_error = row['error']
        progress_key = 'abstractProgress' if rebuild_analysis else 'lineageProgress'
        result[progress_key] = {'done': 0, 'total': len(result['papers'])}
        db.execute('''UPDATE zz_field_landscapes SET status='running',result=%s,updated_at=now()
            WHERE owner_id=%s AND space_id=%s AND id=%s''', (Jsonb(result), owner, space_id, record_id))

    def persist(status, error):
        with pg_storage.connect() as db:
            db.execute('''UPDATE zz_field_landscapes SET status=%s,result=%s,error=%s,updated_at=now()
                WHERE owner_id=%s AND space_id=%s AND id=%s''', (status, Jsonb(result), error, owner, space_id, record_id))

    def run():
        def progress(done, total):
            result['lineageProgress'] = {'done': done, 'total': total}
            persist('running', previous_error)
        error = previous_error
        try:
            if rebuild_analysis:
                def save_cards(cards):
                    result['paperCards'] = cards
                    persist('running', previous_error)
                before, after = _recover_and_extract(result, owner, save_cards)
                if after > before:
                    field_knowledge_graph.build(result)
                    result['graphAnalysis'] = graph_analysis.analyze(result)
                    field_trends.build(result)
                    synthesize(result, overview_only=True)
                # Rebuild dependent analyses once there are new valid cards.
                if after > before:
                    result['lineage'] = field_lineage.build(result, progress=progress)
                    field_innovation.build(result)
            else:
                result['lineage'] = field_lineage.build(result, progress=progress)
        except Exception:
            _log.warning('Innovation tree rebuild failed.', exc_info=True)
            error = '技术创新归类未完成，可重试。'
        finally:
            result.pop('lineageProgress', None)
            result.pop('abstractProgress', None)
            persist('finished', error)

    _workers.submit(run)
    return {'id': record_id}


def get(root, space_id, record_id=''):
    with pg_storage.connect() as db:
        owner = _owner_space(db, root, space_id)
        db.execute('''UPDATE zz_field_landscapes SET status='interrupted',error='服务中断，请重新生成。'
            WHERE owner_id=%s AND space_id=%s AND status='running'
            AND updated_at < now() - interval '10 minutes' ''', (owner, space_id))
        if record_id:
            row = db.execute('''SELECT id,topic,status,result,error,created_at FROM zz_field_landscapes
                WHERE owner_id=%s AND space_id=%s AND id=%s''', (owner, space_id, record_id)).fetchone()
            if not row:
                raise ValueError('领域态势记录不存在。')
            if (row['status'] == 'finished' and not row['result'].get('screening')
                and query_optimizer._TAL.search(row['topic']) and query_optimizer._FULL.search(row['topic'])
                and not query_optimizer._OTHER.search(row['topic'])):
                row['result']['scopeWarning'] = '这份历史报告生成时未执行全监督时序动作定位的相关性准入规则，可能含其他领域或监督方式的论文。请重新开始研讨。'
            if (row['status'] == 'finished' and row['result'].get('paperCards')
                and not row['result'].get('graphStatus')):
                field_knowledge_graph.build(row['result'], use_model=False)
            if (row['status'] == 'finished' and row['result'].get('graphStatus')
                and not row['result'].get('researchTrends')):
                field_trends.build(row['result'], use_model=False)
                db.execute('''UPDATE zz_field_landscapes SET result=%s,updated_at=now()
                    WHERE owner_id=%s AND space_id=%s AND id=%s''',
                    (Jsonb(row['result']), owner, space_id, record_id))
            if row['status'] == 'finished' and row['result'].get('papers') and not row['result'].get('lineage'):
                row['result']['lineage'] = field_lineage.build(row['result'], use_model=False)
            return {**row, 'created_at': row['created_at'].isoformat()}
        rows = db.execute('''SELECT id,topic,status,error,created_at FROM zz_field_landscapes
            WHERE owner_id=%s AND space_id=%s ORDER BY created_at DESC LIMIT 30''', (owner, space_id)).fetchall()
        return {'records': [{**row, 'created_at': row['created_at'].isoformat()} for row in rows]}
