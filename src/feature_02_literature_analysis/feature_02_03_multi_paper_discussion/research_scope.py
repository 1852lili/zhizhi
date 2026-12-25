"""Build a source-linked scope diagram from the papers in a discussion."""
from collections import defaultdict
import logging
import re
import unicodedata

from src.shared.skill_loader import load_research_scope_config
from src.feature_02_literature_analysis.feature_02_01_chat.zhizhi_knowledge import _chunks

_log = logging.getLogger(__name__)


def _normalized(text):
    return ' '.join(unicodedata.normalize('NFKC', text).casefold().split())


def _label(value, limit):
    if isinstance(value, str):
        value = ' '.join(value.split())
        if 0 < len(value) <= limit:
            return value
    return ''


def _source_catalog(papers, citations, documents, root, terms, rank):
    excerpts = defaultdict(list)
    for citation in citations:
        excerpts[citation['paperId']].append(citation)
    catalog, sources = [], {}
    for paper in papers:
        paper_id = paper['id']
        document = documents[paper_id]
        try:
            chunks = _chunks(document, root, for_discussion=True)
        except (OSError, TypeError, ValueError, AttributeError, KeyError):
            _log.warning('Could not read parsed research scope evidence.', exc_info=True)
            chunks = []
        chunks = [item for item in chunks if type(item['page']) is int and item['page'] > 0]
        prioritized = excerpts[paper_id]
        ranked = rank(chunks, terms, 12)
        candidates = [(row['page'], row['text']) for row in prioritized]
        candidates.extend((row['page'], row['content']) for row in [*chunks[:3], *ranked])
        items = []
        for page, content in dict.fromkeys(candidates):
            number = len(sources) + 1
            item = {'number': number, 'page': page, 'text': content[:1000]}
            sources[number] = {**item, 'paperId': paper_id, 'title': paper['title'],
                               'url': f"{document['localPdfUrl']}#page={page}"}
            items.append(item)
        catalog.append({'paperId': paper_id, 'title': paper['title'], 'excerpts': items})
    return catalog, sources


def _known_source(value, paper_id, sources, literal=''):
    item = sources.get(value) if type(value) is int else None
    if not item or item['paperId'] != paper_id:
        return None
    if literal:
        match = r'(?<!\w)' + re.escape(_normalized(literal)) + r'(?!\w)'
        if not re.search(match, _normalized(item['text'])):
            # CJK text may have no spaces between the name and its surrounding words.
            if not re.search(r'[\u3400-\u9fff]', literal) or _normalized(literal) not in _normalized(item['text']):
                return None
    return value


def _validated_papers(value, papers, sources, supervision):
    result = value.get('papers')
    if not isinstance(result, list) or not 1 <= len(result) <= len(papers):
        raise ValueError('研究范围必须按入选论文返回。')
    submitted = {}
    ids = {paper['id'] for paper in papers}
    for item in result:
        paper_id = item.get('paperId') if isinstance(item, dict) else None
        if not isinstance(paper_id, str) or paper_id not in ids or paper_id in submitted:
            raise ValueError('研究范围引用了无效或重复的论文。')
        submitted[paper_id] = item
    checked = []
    for paper in papers:
        paper_id = paper['id']
        item = submitted.get(paper_id, {})
        task_ref = _known_source(item.get('taskRef'), paper_id, sources)
        raw_path = item.get('path')
        path = [_label(part, 45) for part in raw_path] if isinstance(raw_path, list) else []
        if not task_ref or not 1 <= len(path) <= 4 or not all(path):
            path, task_ref = [], None
        settings = []
        raw_settings = item.get('settings')
        for setting in raw_settings[:4] if isinstance(raw_settings, list) else []:
            if not isinstance(setting, dict):
                continue
            model = _label(setting.get('model'), 55)
            model_ref = _known_source(setting.get('modelRef'), paper_id, sources, model) if model else None
            supervision_ref = _known_source(setting.get('supervisionRef'), paper_id, sources)
            key = setting.get('supervision')
            key = key if supervision_ref and isinstance(key, str) and key in supervision else 'unknown'
            datasets = {}
            raw_datasets = setting.get('datasets')
            for dataset in raw_datasets[:8] if isinstance(raw_datasets, list) else []:
                if not isinstance(dataset, dict):
                    continue
                name = _label(dataset.get('name'), 65)
                dataset_ref = _known_source(dataset.get('ref'), paper_id, sources, name) if name else None
                if dataset_ref:
                    normalized = _normalized(name)
                    entry = datasets.setdefault(normalized, {'key': normalized, 'name': name, 'refs': []})
                    if dataset_ref not in entry['refs']:
                        entry['refs'].append(dataset_ref)
            refs = list(dict.fromkeys(ref for ref in (task_ref, model_ref, supervision_ref) if ref))
            if key != 'unknown' or model_ref or datasets:
                settings.append({'paperId': paper_id, 'title': paper['title'], 'model': model if model_ref else '',
                                 'supervision': key, 'refs': refs, 'datasets': list(datasets.values())})
        checked.append({'id': paper_id, 'title': paper['title'], 'path': path, 'taskRef': task_ref,
                        'settings': settings})
    return checked


def _diagram(papers, sources, supervision):
    known = [paper for paper in papers if paper['path']]
    common = []
    if len(known) == len(papers):
        for level in zip(*(paper['path'] for paper in papers)):
            if len({_normalized(label) for label in level}) != 1:
                break
            common.append(level[0])
    # A shorter task path means unresolved detail; two distinct next labels establish a task split.
    next_labels = {paper['id']: paper['path'][len(common)] for paper in known if len(paper['path']) > len(common)}
    split_tasks = len({_normalized(label) for label in next_labels.values()}) > 1
    groups = {}
    unknown = []
    paths = []
    refs = set()
    for paper in papers:
        if paper['path']:
            paths.append({'paperId': paper['id'], 'title': paper['title'], 'path': paper['path'],
                          'ref': paper['taskRef']})
            refs.add(paper['taskRef'])
        settings = paper['settings'] or [
            {'paperId': paper['id'], 'title': paper['title'], 'model': '', 'supervision': 'unknown',
             'refs': [paper['taskRef']] if paper['taskRef'] else [], 'datasets': []}
        ]
        for entry in settings:
            key = entry['supervision']
            if split_tasks:
                label = next_labels.get(paper['id'])
                key = _normalized(label) if label else 'unknown'
            else:
                label = supervision[key]
            refs.update(entry['refs'])
            for dataset in entry['datasets']:
                refs.update(dataset['refs'])
            if key == 'unknown':
                unknown.append(entry)
            else:
                group = groups.setdefault(key, {'id': key, 'label': label, 'entries': []})
                group['entries'].append(entry)
    return {'status': 'ready' if refs else 'unavailable', 'path': common, 'paths': paths,
            'dimension': '研究任务' if split_tasks else '训练监督', 'groups': list(groups.values()),
            'unknown': unknown, 'citations': [sources[ref] for ref in sorted(refs)]}


def collect_research_scope(papers, citations, documents, root, generate, rank):
    config = load_research_scope_config()
    supervision = config['supervision']
    catalog, sources = _source_catalog(papers, citations, documents, root, config['retrievalTerms'], rank)
    if not sources:
        return {'status': 'unavailable'}
    checked = generate('scope', {'scopePapers': catalog, 'supervision': supervision}, 3450,
                       lambda value: _validated_papers(value, papers, sources, supervision))
    return _diagram(checked, sources, supervision)
