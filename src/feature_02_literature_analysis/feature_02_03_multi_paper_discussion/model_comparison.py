"""Extract and independently review aligned model diagrams for a saved discussion."""
from collections import defaultdict
import logging
import operator
from pathlib import Path
import re
from typing import Annotated, TypedDict
from urllib.parse import unquote

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Send

from src.shared.skill_loader import load_model_comparison_config
from src.feature_02_literature_analysis.feature_02_01_chat.zhizhi_knowledge import _chunks

_log = logging.getLogger(__name__)


class ModelState(TypedDict, total=False):
    papers: list[dict]
    diagrams: Annotated[list[dict], operator.add]
    result: dict


class ModelContext(TypedDict):
    root: Path
    documents: dict[str, dict]
    citations: dict[str, list[dict]]
    config: dict


def _text(value, limit):
    value = ' '.join(value.split()) if isinstance(value, str) else ''
    return value if 0 < len(value) <= limit else ''


def _figures(doc, root, terms, rank):
    """Use original file paths already managed by the local PDF parser."""
    pdf = doc['localPdfUrl']
    document_id = Path(pdf).stem
    directory = (Path(root) / 'data' / 'parsed' / document_id).resolve()
    analysis = doc.get('organizedAnalysis') or {}
    ordered = [item for section in analysis.get('sections', [])
               if section.get('id') in ('method', 'innovation') for item in section.get('media', [])]
    entries = {}
    for item in [*ordered, *(analysis.get('media') or [])]:
        page = item.get('page')
        url = item.get('originalUrl') or item.get('url') or ''
        match = re.fullmatch(r'/api/parsed/' + re.escape(document_id) + r'/([^?#]+)', url)
        caption = _text(str(item.get('caption') or '')[:850], 850)
        if item.get('type') != 'image' or not match or not caption or type(page) is not int or page < 1:
            continue
        path = (directory / unquote(match[1])).resolve()
        if not path.is_relative_to(directory) or not path.is_file() or path.suffix.lower() not in (
            '.png', '.jpg', '.jpeg', '.webp',
        ):
            continue
        entries[url] = {'page': page, 'content': caption, 'imageUrl': url}
    ranked = rank(list(entries.values()), terms, 5)
    return ranked or list(entries.values())[:3]


def _sources(paper, doc, root, citations, terms, rank):
    rows = _chunks(doc, root, for_discussion=True)
    rows = [row for row in rows if type(row['page']) is int and row['page'] > 0]
    chosen = [{'page': item['page'], 'content': item['text']} for item in citations
              if item.get('dimension') in ('method', 'innovation')][:7]
    chosen.extend(rank(rows, terms, 12))
    chosen.extend(_figures(doc, root, terms, rank))
    distinct = {}
    for row in chosen:
        page, text, image = row['page'], row['content'][:1000].strip(), row.get('imageUrl')
        if text:
            distinct[page, text, image] = {
                'page': page, 'title': paper['title'], 'text': text, 'kind': 'figure' if image else 'text',
                'url': f"{doc['localPdfUrl']}#page={page}",
                **({'imageUrl': image} if image else {}),
            }
    return {n: {**item, 'number': n} for n, item in enumerate(distinct.values(), 1)}


def _refs(value, sources):
    if isinstance(value, list):
        return list(dict.fromkeys(ref for ref in value[:5] if type(ref) is int and ref in sources))
    return []


def _extract(value, sources, config):
    arrays = ('nodes', 'edges', 'changes', 'figures')
    if any(not isinstance(value.get(key), list) for key in arrays):
        raise ValueError('结构提取需返回 nodes、edges、changes、figures 数组。')
    allowed_stages = {item['id'] for item in config['stages']}
    nodes, edges, changes = {}, [], []
    for item in value['nodes'][:12]:
        if not isinstance(item, dict):
            continue
        identifier, stage = item.get('id'), item.get('stage')
        label, refs = _text(item.get('label'), 100), _refs(item.get('refs'), sources)
        if (isinstance(identifier, str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,32}', identifier)
            and isinstance(stage, str) and stage in allowed_stages and label and refs):
            nodes.setdefault(identifier, {'id': identifier, 'stage': stage, 'label': label, 'refs': refs})
    seen = set()
    for item in value['edges'][:24]:
        if not isinstance(item, dict):
            continue
        start, end, kind = (item.get(key) for key in ('from', 'to', 'kind'))
        refs = _refs(item.get('refs'), sources)
        if (isinstance(start, str) and isinstance(end, str) and start != end and start in nodes and end in nodes
            and kind in config['relations'] and (start, end) not in seen and refs):
            seen.add((start, end))
            edges.append({'from': start, 'to': end, 'kind': kind, 'refs': refs})
    baseline = value.get('baseline')
    if isinstance(baseline, dict):
        text, refs = _text(baseline.get('text'), 160), _refs(baseline.get('refs'), sources)
        baseline = {'text': text, 'refs': refs} if text and refs else None
    else:
        baseline = None
    if baseline:
        for item in value['changes'][:5]:
            if not isinstance(item, dict):
                continue
            kind, node = item.get('kind'), item.get('nodeId')
            text, refs = _text(item.get('text'), 170), _refs(item.get('refs'), sources)
            if (isinstance(kind, str) and kind in config['changes'] and text and refs
                and (kind == 'removed' and node is None or isinstance(node, str) and node in nodes)):
                changes.append({'kind': kind, 'nodeId': node, 'text': text, 'refs': refs})
    figures = [ref for ref in _refs(value['figures'], sources) if sources[ref]['kind'] == 'figure'][:3]
    return {'nodes': list(nodes.values()), 'edges': edges, 'baseline': baseline, 'changes': changes, 'figures': figures}


def _reviewed(value, candidate):
    if any(not isinstance(value.get(key), list) for key in ('nodes', 'edges', 'changes', 'figures')):
        raise ValueError('结构复核未返回已核实的节点、边、改动及原图清单。')
    if type(value.get('baseline')) is not bool:
        raise ValueError('结构复核须核对基线。')
    nodes = [node for node in candidate['nodes'] if node['id'] in value['nodes']]
    ids = {node['id'] for node in nodes}
    edges = {index for index in value['edges'] if type(index) is int}
    changes = {index for index in value['changes'] if type(index) is int}
    baseline = candidate['baseline'] if value['baseline'] else None
    return {
        'nodes': nodes,
        'edges': [edge for index, edge in enumerate(candidate['edges'])
                  if index in edges and edge['from'] in ids and edge['to'] in ids],
        'baseline': baseline,
        'changes': [change for index, change in enumerate(candidate['changes'])
                    if baseline and index in changes and (change['nodeId'] is None or change['nodeId'] in ids)],
        'figures': [ref for ref in candidate['figures'] if ref in _refs(value['figures'], candidate['figures'])],
    }


def _pack(paper, accepted, sources):
    refs = {ref for kind in ('nodes', 'edges', 'changes') for item in accepted[kind] for ref in item['refs']}
    if accepted['baseline']:
        refs.update(accepted['baseline']['refs'])
    refs.update(accepted['figures'])
    return {**paper, **accepted, 'citations': [sources[ref] for ref in sorted(refs)],
            'status': 'ready' if accepted['edges'] else 'partial' if refs else 'unavailable'}


def build_model_comparison_graph(generate, rank):
    def dispatch(state: ModelState):
        return [Send('compare_paper_model', paper) for paper in state['papers']]

    def work(paper: dict, runtime: Runtime[ModelContext]):
        context = runtime.context
        config = context['config']
        accepted = {'nodes': [], 'edges': [], 'baseline': None, 'changes': [], 'figures': []}
        sources = {}
        try:
            doc = context['documents'].get(paper['id'])
            if doc:
                sources = _sources(paper, doc, context['root'], context['citations'][paper['id']],
                                   config['retrievalTerms'], rank)
            if sources:
                excerpts = [{key: item[key] for key in ('number', 'page', 'kind', 'text')} for item in sources.values()]
                candidate = generate('model_extract', {
                    'modelPaper': paper, 'stages': config['stages'], 'edgeKinds': config['relations'],
                    'changeKinds': config['changes'], 'excerpts': excerpts,
                }, 2300, lambda value: _extract(value, sources, config))
                if candidate['nodes'] or candidate['baseline'] or candidate['figures']:
                    candidate_refs = {item['number'] for item in _pack(paper, candidate, sources)['citations']}
                    accepted = generate('model_review', {
                        'modelReview': candidate, 'excerpts': [item for item in excerpts if item['number'] in candidate_refs],
                    }, 850, lambda value: _reviewed(value, candidate))
        except (OSError, RuntimeError, ValueError, TypeError, AttributeError, KeyError):
            _log.warning('Model comparison could not verify paper %s.', paper['id'], exc_info=True)
        return {'diagrams': [_pack(paper, accepted, sources)]}

    def publish(state: ModelState, runtime: Runtime[ModelContext]):
        results = {item['id']: item for item in state['diagrams']}
        diagrams = [results[paper['id']] for paper in state['papers']]
        statuses = {paper['status'] for paper in diagrams}
        status = 'ready' if statuses == {'ready'} else 'unavailable' if statuses == {'unavailable'} else 'partial'
        config = runtime.context['config']
        return {'result': {'status': status, 'papers': diagrams,
                           'stages': config['stages'], 'changeLabels': config['changes']}}

    graph = StateGraph(ModelState, context_schema=ModelContext)
    graph.add_node('compare_paper_model', work)
    graph.add_node('publish_model_comparison', publish)
    graph.add_conditional_edges(START, dispatch, ['compare_paper_model'])
    graph.add_edge('compare_paper_model', 'publish_model_comparison')
    graph.add_edge('publish_model_comparison', END)
    return graph.compile()


def compare_models(graph, root, report, documents):
    citations = defaultdict(list)
    for citation in report['citations']:
        citations[citation['paperId']].append(citation)
    papers = [{'id': item['id'], 'title': item['title']} for item in report['papers']]
    state = graph.invoke({'papers': papers}, context={
        'root': root, 'documents': documents, 'citations': citations, 'config': load_model_comparison_config(),
    }, config={'max_concurrency': 3})
    return state['result']
