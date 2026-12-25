"""Build a typed, evidence-linked research graph from stored contribution cards."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
import json
import logging
from pathlib import Path
import re
import unicodedata

from src.shared.skill_loader import load_task_skill
from src.feature_02_literature_analysis.feature_02_01_chat.zhizhi_agent import _complete, _settings
from src.feature_02_literature_analysis.feature_02_02_paper_analysis.zhizhi_llm import _json_from_text

_log = logging.getLogger(__name__)
_SCHEMA = Path(__file__).resolve().parent / 'ontology' / 'field_landscape.json'


def _key(label):
    normalized = unicodedata.normalize('NFKC', label).casefold()
    normalized = re.sub('[‐‑–—]', '-', normalized)
    return ' '.join(normalized.split()).strip('。.,;； ')


def _aliases(groups, labels):
    # Accept only explicit, unambiguous long-form (ACRONYM) pairs of the same type.
    definitions = defaultdict(set)
    for group in groups:
        for fact in group:
            for label in labels.get(fact['id']) or [fact['text']]:
                match = re.fullmatch(r'([A-Za-z][A-Za-z -]+?)\s*\(([A-Z]{3,10})\)', label)
                if match:
                    name, short = match.groups()
                    if ''.join(w[0] for w in re.findall('[a-zA-Z]+', name)).upper() == short:
                        definitions[fact['type'], _key(short)].add(_key(name))
    aliases = {}
    for (kind, short), names in definitions.items():
        if len(names) == 1:
            name = next(iter(names))
            for key in (short, f'{name} ({short})', f'{name}({short})'):
                aliases[kind, key] = name
    return aliases


def _records(report, schema):
    papers = {paper['id']: paper for paper in report['papers']}
    groups = []
    for card in report.get('paperCards') or []:
        paper_id = card.get('paperId')
        if card.get('status') != 'ready' or paper_id not in papers:
            continue
        facts = []
        for field, definition in schema['cardFields'].items():
            for entry in card.get('facts', {}).get(field, []):
                text, quote = entry.get('text'), entry.get('quote')
                if not isinstance(text, str) or not text.strip() or not isinstance(quote, str) or not quote.strip():
                    continue
                facts.append({'id': f'f{len(groups)}_{len(facts)}', 'paperId': paper_id,
                              'type': definition['type'], 'relation': definition['relation'],
                              'text': text.strip(), 'quote': quote, 'sourceUrl': card.get('sourceUrl', ''),
                              'sourceDepth': card.get('sourceDepth', 'abstract')})
        if facts:
            groups.append(facts)
    return groups


def _interpret(groups, schema, rules):
    facts = {fact['id']: fact for group in groups for fact in group}
    labels, relations = defaultdict(list), []
    if not facts:
        return labels, relations
    direct = {key: value for key, value in schema['relations'].items() if value['from'] == 'method'}
    try:
        payload = {'papers': [[{key: fact[key] for key in ('id', 'type', 'text', 'quote')} for fact in group]
                              for group in groups], 'allowedRelations': direct}
        reply = _complete([{'role': 'system', 'content': rules},
                           {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}],
                          choice='none', tools=[], max_tokens=4000)
        value = _json_from_text(reply.get('content') or '')
        for item in value.get('entities') or []:
            if not isinstance(item, dict):
                continue
            fact_id, label = item.get('factId'), item.get('label')
            if isinstance(fact_id, str) and fact_id in facts and isinstance(label, str) and 1 <= len(label.strip()) <= 100:
                if label.strip() not in labels[fact_id] and len(labels[fact_id]) < 3:
                    labels[fact_id].append(label.strip())
        for item in value.get('relations') or []:
            if not isinstance(item, dict):
                continue
            source_id, target_id, kind, quote = (item.get(key) for key in ('fromFactId', 'toFactId', 'type', 'quote'))
            if not all(isinstance(key, str) for key in (source_id, target_id, kind, quote)):
                continue
            source, target, definition = facts.get(source_id), facts.get(target_id), direct.get(kind)
            if (source and target and definition and source['paperId'] == target['paperId']
                and source['type'] == definition['from'] and target['type'] == definition['to']
                and len(labels[source_id]) == len(labels[target_id]) == 1
                and quote in (source['quote'], target['quote'])):
                relations.append((source_id, target_id, kind, quote))
    except (RuntimeError, ValueError, TypeError, KeyError):
        _log.warning('Research graph term normalization unavailable for one batch; retaining card claims.')
    return labels, relations


def build(report, *, use_model=True, progress=lambda done, total: None):
    schema = json.loads(_SCHEMA.read_text(encoding='utf-8'))
    groups = _records(report, schema)
    labels, interpreted = {}, []
    if groups and use_model and all(_settings()):
        rules = load_task_skill('field_graph_entities')
        batches = [groups[i:i+4] for i in range(0, len(groups), 4)]
        done = 0
        progress(done, len(groups))
        with ThreadPoolExecutor(max_workers=3) as workers:
            futures = {workers.submit(_interpret, batch, schema, rules): batch for batch in batches}
            for future in as_completed(futures):
                batch_labels, relations = future.result()
                labels.update(batch_labels)
                interpreted.extend(relations)
                done += len(futures[future])
                progress(done, len(groups))

    graph = report.get('graph') or {}
    nodes = {item['id']: dict(item) for item in graph.get('nodes', [])
             if item.get('type') in ('field', 'theme', 'paper', 'venue', 'year')}
    nodes.setdefault('field', {'id': 'field', 'type': 'field', 'label': report['topic']})
    edges = {}

    def add_edge(source, target, relation, paper_ids, evidence=()):
        if source not in nodes or target not in nodes:
            return
        definition = schema['relations'].get(relation)
        if not definition or (nodes[source]['type'], nodes[target]['type']) != (definition['from'], definition['to']):
            return
        key = (source, target, relation)
        edge = edges.setdefault(key, {'from': source, 'to': target, 'type': relation, 'paperIds': [], 'evidence': []})
        edge['paperIds'] = list(dict.fromkeys(edge['paperIds'] + list(paper_ids)))
        for entry in evidence:
            if entry not in edge['evidence']:
                edge['evidence'].append(entry)

    for edge in graph.get('edges', []):
        add_edge(edge['from'], edge['to'], edge['type'], edge.get('paperIds', []))
    for paper in report['papers']:
        paper_id = paper['id']
        nodes.setdefault(paper_id, {'id': paper_id, 'type': 'paper', 'label': paper['title'], 'year': paper['year'], 'sourceUrl': paper.get('sourceUrl', '')})
        add_edge('field', paper_id, 'contains', [paper_id])

    aliases = _aliases(groups, labels)
    fact_nodes, facts_by_id = {}, {}
    for group in groups:
        for fact in group:
            facts_by_id[fact['id']] = fact
            evidence = {key: fact[key] for key in ('paperId', 'text', 'quote', 'sourceUrl', 'sourceDepth')}
            fact_nodes[fact['id']] = []
            for label in labels.get(fact['id']) or [fact['text']]:
                canonical = aliases.get((fact['type'], _key(label)), _key(label))
                identity = f"{fact['type']}:{canonical}"
                node_id = 'entity:' + sha256(identity.encode('utf-8')).hexdigest()[:24]
                item = nodes.setdefault(node_id, {'id': node_id, 'type': fact['type'], 'label': label, 'paperIds': [], 'evidence': []})
                if fact['paperId'] not in item['paperIds']:
                    item['paperIds'].append(fact['paperId'])
                if evidence not in item['evidence']:
                    item['evidence'].append(evidence)
                fact_nodes[fact['id']].append(node_id)
                add_edge(fact['paperId'], node_id, fact['relation'], [fact['paperId']], [evidence])
    for source_id, target_id, kind, quote in interpreted:
        source, target = facts_by_id[source_id], facts_by_id[target_id]
        fact = source if source['quote'] == quote else target
        evidence = {key: fact[key] for key in ('paperId', 'text', 'quote', 'sourceUrl', 'sourceDepth')}
        add_edge(fact_nodes[source_id][0], fact_nodes[target_id][0], kind, [fact['paperId']], [evidence])

    report['ontology'] = {'version': schema['version'], 'nodeTypes': list(schema['entities']),
                          'edgeTypes': list(schema['relations']), 'entities': schema['entities'], 'relations': schema['relations']}
    report['graph'] = {'nodes': list(nodes.values()), 'edges': list(edges.values())}
    report['graphStatus'] = 'abstract_based' if groups else 'metadata_only'
    report['graphCoverage'] = {'papersWithFacts': len(groups), 'papers': len(report['papers']),
                               'normalizedFacts': sum(bool(value) for value in labels.values()),
                               'facts': sum(len(group) for group in groups)}
    report.pop('graphProgress', None)
    return report
