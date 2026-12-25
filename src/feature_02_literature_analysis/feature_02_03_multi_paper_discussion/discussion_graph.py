"""Question-driven research over the papers selected in a field discussion."""
from __future__ import annotations

import json
import logging
import operator
import re
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Send

from src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research_scope import collect_research_scope
from src.shared.skill_loader import load_field_discussion_skill, load_model_comparison_skill, load_research_scope_skill
from src.feature_02_literature_analysis.feature_02_01_chat.zhizhi_agent import _complete
from src.feature_02_literature_analysis.feature_02_01_chat.zhizhi_knowledge import _chunks
from src.feature_02_literature_analysis.feature_02_02_paper_analysis.zhizhi_llm import _json_from_text

_log = logging.getLogger(__name__)
_EXCERPTS_PER_PAPER = 8


class DiscussionState(TypedDict, total=False):
    topic: str
    papers: list[dict]
    citations: list[dict]
    targets: list[dict]
    extracted: Annotated[list[dict], operator.add]
    claims: list[dict]
    gaps: list[dict]
    rejected: int
    reviews: Annotated[list[dict], operator.add]
    result: dict


class DiscussionContext(TypedDict):
    root: Path
    documents: dict[str, dict]
    progress: Callable[[str], None]
    save_scope: Callable[[dict], None]


def _generate(stage, payload, max_tokens, validate):
    if stage == 'scope':
        instructions = load_research_scope_skill()
    elif stage in ('model_extract', 'model_review'):
        instructions = load_model_comparison_skill(stage)
    else:
        instructions = load_field_discussion_skill(stage)
    messages = [
        {'role': 'system', 'content': instructions},
        {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)},
    ]
    for attempt in range(2):
        message = _complete(messages, choice='none', tools=[], max_tokens=max_tokens)
        try:
            return validate(_json_from_text(message.get('content') or ''))
        except ValueError as exc:
            if attempt:
                raise
            messages.append({'role': 'user', 'content': json.dumps(
                {'validationError': str(exc)}, ensure_ascii=False)})


def _strings(value, limit, max_length):
    if (not isinstance(value, list) or not 1 <= len(value) <= limit
        or any(not isinstance(item, str) or not 1 <= len(item.strip()) <= max_length for item in value)):
        raise ValueError('列表长度或内容无效。')
    return list(dict.fromkeys(item.strip() for item in value))


def _chinese(value, limit):
    if (not isinstance(value, str) or len(value) > limit
        or not re.search(r'[\u3400-\u9fff]', value)):
        raise ValueError('中文字段为空或过长。')
    return value.strip()


def _plan(state: DiscussionState, runtime: Runtime[DiscussionContext]):
    runtime.context['progress']('planning')
    papers = state['papers']
    ids = {paper['id'] for paper in papers}

    def validate(value):
        targets = value.get('targets')
        if not isinstance(targets, list) or not 1 <= len(targets) <= 4:
            raise ValueError('targets 必须有 1–4 个取证目标。')
        clean = []
        planned = set()
        for item in targets:
            if not isinstance(item, dict) or not isinstance(item.get('papers'), list) or not item['papers']:
                raise ValueError('取证目标缺少问题或论文。')
            question = _chinese(item.get('question'), 160)
            sources = {}
            for source in item['papers']:
                paper_id = source.get('paperId') if isinstance(source, dict) else None
                if not isinstance(paper_id, str) or paper_id not in ids or paper_id in sources:
                    raise ValueError('取证计划使用了未知或重复的论文 ID。')
                sources[paper_id] = _strings(source.get('terms'), 6, 80)
            planned.update(sources)
            clean.append({'question': question, 'papers': sources})
        if planned != ids:
            raise ValueError('每篇入选论文至少分配一个取证目标。')
        return clean

    catalog = [{'paperId': paper['id'], 'title': paper['title'],
                'singlePaperSummaries': {key: cell['text'] for key, cell in paper['singlePaperCells'].items()}}
               for paper in papers]
    targets = _generate('plan', {'topic': state['topic'], 'papers': catalog}, 1650, validate)
    runtime.context['progress']('gathering')
    return {'targets': targets}


def _dispatch(state: DiscussionState):
    return [Send('gather_paper', {'paper': paper, 'targets': [
        {'question': target['question'], 'terms': target['papers'][paper['id']]}
        for target in state['targets'] if paper['id'] in target['papers']]})
            for paper in state['papers']]


def _rank(rows, terms, limit):
    keywords = set(term for phrase in terms
                   for term in re.findall(r'[a-z0-9]+(?:[-.][a-z0-9]+)*|[\u3400-\u9fff]+', phrase.lower())
                   if len(term) > 1)
    scored = []
    for item in rows:
        content = item['content'].lower()
        score = sum(2 for term in keywords if term in content)
        score += sum(3 for phrase in terms if ' ' in phrase and phrase.lower() in content)
        if score:
            scored.append((score, item))
    return [item for _, item in sorted(scored, key=lambda row: -row[0])[:limit]]


def _research_scope(state: DiscussionState, runtime: Runtime[DiscussionContext]):
    context = runtime.context
    context['progress']('scope')
    try:
        scope = collect_research_scope(state['papers'], state['citations'], context['documents'],
                                       context['root'], _generate, _rank)
    except (RuntimeError, ValueError):
        _log.warning('Research scope unavailable for this discussion.', exc_info=True)
        scope = {'status': 'unavailable'}
    context['save_scope'](scope)
    return {}


def _gather(state: dict, runtime: Runtime[DiscussionContext]):
    paper = state['paper']
    try:
        rows = _chunks(runtime.context['documents'][paper['id']], runtime.context['root'], for_discussion=True)
        rows = [row for row in rows if type(row['page']) is int and row['page'] > 0]
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        _log.warning('Field discussion could not read one parsed paper.', exc_info=True)
        rows = []
    chosen = {}
    hits = []
    for target in state['targets']:
        matches = _rank(rows, target['terms'], _EXCERPTS_PER_PAPER // len(state['targets']))
        hits.append({'question': target['question'], 'matched': bool(matches)})
        for row in matches:
            chosen[row['page'], row['content']] = row
    evidence = [{'paperId': paper['id'], 'title': paper['title'], 'page': row['page'],
                 'dimension': row['section'], 'text': row['content'],
                 'url': f"{row['sourceUrl']}#page={row['page']}"}
                for row in chosen.values()]
    return {'extracted': [{'paperId': paper['id'], 'hits': hits, 'evidence': evidence}]}


def _synthesis_payload(state):
    # Keep matrix reference IDs stable. Additional research snippets get fresh IDs.
    citations = list(state['citations'])
    ordered = {item['paperId']: item for item in state['extracted']}
    seen = {(item['paperId'], item['page'], re.sub(r'\s+', ' ', item['text']).strip()) for item in citations}
    next_number = max((item['number'] for item in citations), default=0) + 1
    for paper in state['papers']:
        for item in ordered[paper['id']]['evidence']:
            key = (paper['id'], item['page'], item['text'])
            if key in seen:
                continue
            seen.add(key)
            citations.append({**item, 'number': next_number})
            next_number += 1
    return citations, list(ordered.values())


def _validate_synthesis(value, papers, by_number):
    claims, gaps = value.get('claims'), value.get('gaps')
    if not isinstance(claims, list) or len(claims) > 4 or not isinstance(gaps, list) or len(gaps) > 4:
        raise ValueError('claims 和 gaps 都应为数组，每组最多四项。')
    ids = {paper['id'] for paper in papers}

    def paper_ids(item):
        selected = _strings(item.get('paperIds'), len(ids), 120)
        if set(selected) - ids:
            raise ValueError('使用了未入选的论文。')
        return selected

    def claim(item, index):
        refs = item.get('refs')
        selected = paper_ids(item)
        kind, scope = item.get('kind'), item.get('scope')
        if (kind not in ('finding', 'inference', 'proposal')
            or scope not in ('paper', 'comparison', 'all')
            or (scope == 'paper' and len(selected) != 1)
            or (scope == 'comparison' and len(selected) < 2)
            or (scope == 'all' and set(selected) != ids)
            or not isinstance(refs, list) or not 1 <= len(refs) <= 12
            or any(type(ref) is not int or ref not in by_number for ref in refs)
            or {by_number[ref]['paperId'] for ref in refs} != set(selected)):
            raise ValueError('判断范围与逐篇原文引用不一致。')
        return {'index': index, 'title': _chinese(item.get('title'), 80),
                'finding': _chinese(item.get('finding'), 780), 'boundary': _chinese(item.get('boundary'), 320),
                'kind': kind, 'scope': scope, 'paperIds': selected, 'refs': list(dict.fromkeys(refs))}

    clean_claims, clean_gaps = [], []
    for index, item in enumerate(claims):
        if isinstance(item, dict):
            try:
                clean_claims.append(claim(item, index))
            except ValueError:
                continue
    for item in gaps:
        if isinstance(item, dict):
            try:
                clean_gaps.append({'question': _chinese(item.get('question'), 180),
                                   'needed': _chinese(item.get('needed'), 320), 'paperIds': paper_ids(item)})
            except ValueError:
                continue
    if not clean_claims and not clean_gaps:
        raise ValueError('缺少有效的带引用判断或明确的待核查项。')
    return {'claims': clean_claims, 'gaps': clean_gaps, 'rejected': len(claims) - len(clean_claims)}


def _synthesize(state: DiscussionState, runtime: Runtime[DiscussionContext]):
    runtime.context['progress']('synthesizing')
    citations, extracted = _synthesis_payload(state)
    evidence = [{key: item[key] for key in ('number', 'paperId', 'title', 'page', 'dimension', 'text')}
                for item in citations]
    payload = {'topic': state['topic'], 'papers': [{key: paper[key] for key in ('id', 'title')}
               for paper in state['papers']], 'targets': state['targets'],
               'lookup': [{key: item[key] for key in ('paperId', 'hits')} for item in extracted],
               'evidence': evidence}
    by_number = {item['number']: item for item in citations}
    synthesis = _generate('synthesize', payload, 3300,
                          lambda value: _validate_synthesis(value, state['papers'], by_number))
    runtime.context['progress']('reviewing' if synthesis['claims'] else 'saving')
    return {**synthesis, 'citations': citations}


def _dispatch_reviews(state: DiscussionState):
    by_number = {item['number']: item for item in state['citations']}
    return [Send('review_claim', {'topic': state['topic'], 'claim': claim,
                                 'paperIds': [paper['id'] for paper in state['papers']],
                                 'evidence': [by_number[ref] for ref in claim['refs']]})
            for claim in state['claims']] or 'publish'


def _review(state: dict):
    def validate(value):
        if type(value.get('supported')) is not bool or not isinstance(value.get('reason'), str):
            raise ValueError('复核须返回 supported 和 reason。')
        return value['supported']

    try:
        supported = _generate('review', state, 460, validate)
    except (RuntimeError, ValueError):
        _log.warning('Field discussion claim review unavailable.', exc_info=True)
        supported = False
    return {'reviews': [{'claim': state['claim'], 'supported': supported}]}


def _publish(state: DiscussionState, runtime: Runtime[DiscussionContext]):
    runtime.context['progress']('saving')
    accepted = sorted((item['claim'] for item in state.get('reviews', []) if item['supported']),
                      key=lambda item: item['index'])
    direct = accepted[0] if accepted and accepted[0]['index'] == 0 else None
    rejected = state['rejected'] + len(state['claims']) - len(accepted)
    used = {ref for item in accepted for ref in item['refs']}
    matrix_refs = {ref for paper in state['papers'] for refs in paper['cells'].values() for ref in refs}
    retained = used | matrix_refs
    citations = [item for item in state['citations'] if item['number'] in retained]
    return {'result': {'citations': citations, 'deepDiscussion': {
        'answer': direct, 'findings': accepted[1:] if direct else accepted, 'gaps': state['gaps'],
        'omittedClaims': rejected,
    }, 'synthesisStatus': ('checked' if direct and not rejected and not state['gaps'] else 'partial')}}


def build_discussion_graph():
    graph = StateGraph(DiscussionState, context_schema=DiscussionContext)
    graph.add_node('research_scope', _research_scope)
    graph.add_node('plan_evidence', _plan)
    graph.add_node('gather_paper', _gather)
    graph.add_node('synthesize', _synthesize)
    graph.add_node('review_claim', _review)
    graph.add_node('publish', _publish)
    graph.add_edge(START, 'research_scope')
    graph.add_edge('research_scope', 'plan_evidence')
    graph.add_conditional_edges('plan_evidence', _dispatch, ['gather_paper'])
    graph.add_edge('gather_paper', 'synthesize')
    graph.add_conditional_edges('synthesize', _dispatch_reviews, ['review_claim', 'publish'])
    graph.add_edge('review_claim', 'publish')
    graph.add_edge('publish', END)
    return graph.compile()
