"""Build a chronological innovation tree with source-checked baseline links."""
from collections import defaultdict
import json
import logging
import re
import requests

from src.shared.skill_loader import load_task_skill
from src.feature_03_field_landscape import paper_sources
from src.feature_02_literature_analysis.feature_02_01_chat.zhizhi_agent import _complete, _settings
from src.feature_02_literature_analysis.feature_02_02_paper_analysis.zhizhi_llm import _json_from_text

_log = logging.getLogger(__name__)
_BASELINE = re.compile(r'\b(?:based on|build(?:s|ing)? (?:on|upon)|built (?:on|upon)|extend(?:s|ed|ing)?|baseline|compare(?:d|s)? (?:with|against)|improv\w* (?:on|upon))\b|基于|基线|改进自|扩展自|对比', re.I)
UNKNOWN = '待确认创新侧重点'
# General technical signals used when the configured model is unavailable.
# All matches require a phrase appearing in the paper title or database tags.
_LOCAL_METHODS = [
    ('综述与研究脉络', r'\bsurvey\b|\breview\b|综述'),
    ('频域建模', r'frequency[ -]domain|fourier|spectral analysis|\bfft\b|频域|傅里叶'),
    ('知识蒸馏', r'knowledge distillation|知识蒸馏'),
    ('扩散模型', r'denoising diffusion|diffusion model|扩散模型'),
    ('开放词汇与提示学习', r'open[ -]vocabulary|prompt[ -]based|prompting strategies|开放词汇|提示学习'),
    ('边界与中心建模', r'boundary (?:analysis|detector|refinement|modeling)|action cent(?:er|re)s?|边界建模|动作中心'),
    ('在线处理与滑动窗口', r'sliding window|online (?:temporal|video|spatio|processing)|滑动窗口|在线处理'),
    ('递归与序列建模', r'gated recurrent|recurrent neural|\blstm\b|门控循环'),
    ('上下文与长程依赖', r'local and global context|long[ -]range dependencies|context cooperation|contextual modeling|长程依赖|上下文建模'),
    ('关系建模与候选精细化', r'relation network|proposal refinement|关系建模|候选精细化'),
    ('注意力机制', r'self[ -]attention|multi[ -]head attention|transformer|自注意力'),
    ('不确定性与证据学习', r'evidential (?:learning|deep learning)|uncertainty modeling|不确定性|证据学习'),
    ('误差估计与校正', r'estimation error|error estimation|error correction|误差估计|误差校正'),
    ('多模态学习', r'cross[ -]modal|multimodal large language model|vision[ -]language model|跨模态|多模态'),
    ('数据集与基准', r'\bdataset\b|\bbenchmark\b|数据集|基准'),
    ('点监督学习', r'point[ -]supervis|点监督'),
    ('弱监督学习', r'weakly[ -]supervis|弱监督'),
    ('半监督与自监督学习', r'semi[ -]supervis|self[ -]supervis|半监督|自监督'),
]


def _norm(text):
    return ' '.join(str(text or '').split())


def _sources(paper, report):
    result = [{'text': paper['title'], 'url': paper.get('sourceUrl', ''), 'kind': 'title'}]
    if paper.get('abstract'):
        result.append({'text': _norm(paper['abstract'])[:6000], 'url': paper.get('abstractSourceUrl') or paper.get('sourceUrl', ''), 'kind': 'abstract'})
    for key, kind in [('keywords', 'keyword'), ('topics', 'topic')]:
        for term in paper.get(key) or []:
            if isinstance(term, str) and term.strip():
                result.append({'text': _norm(term), 'url': paper.get('keywordSourceUrl') or paper.get('sourceUrl', ''), 'kind': kind})
    source = report.get('coreEvidence', {}).get(paper['id'], {})
    for passage in source.get('passages', []):
        result.append({'text': _norm(passage.get('text')), 'url': source.get('url', '') + '#page=' + str(passage['page']),
                       'kind': 'fulltext', 'page': passage['page']})
    return result


def _evidence(quote, sources):
    quote = _norm(quote)
    if not quote:
        return None
    for source in sources:
        if source['kind'] in ('keyword', 'topic'):
            matches = quote.casefold() == source['text'].casefold()
        else:
            matches = len(quote) >= 8 and quote in source['text']
        if matches:
            return {**{key: value for key, value in source.items() if key != 'text'}, 'quote': quote}
    return None


def _baseline(item, sources, papers, child):
    if not isinstance(item, dict):
        return None
    name = _norm(item.get('name'))
    evidence = _evidence(item.get('quote'), sources)
    if not name or not evidence or evidence['kind'] not in ('abstract', 'fulltext') or name.casefold() not in evidence['quote'].casefold() or not _BASELINE.search(evidence['quote']):
        return None
    matches = []
    for paper in papers.values():
        if paper['id'] == child['id'] or paper['year'] > child['year']:
            continue
        title = paper['title']
        if title.casefold() == name.casefold() or (len(name) >= 3 and re.match(r'^' + re.escape(name) + r'\s*[:：]', title, re.I)):
            matches.append(paper['id'])
    relation = '基线对照' if re.search(r'baseline|compar\w*|对比|基线', evidence['quote'], re.I) else '基于或改进'
    return {'name': name, 'paperId': matches[0] if len(matches) == 1 else None, 'evidence': evidence, 'relation': relation}


def _ask(rules, payload, max_tokens):
    response = _complete([{'role': 'system', 'content': rules},
                          {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}],
                         choice='none', tools=[], max_tokens=max_tokens)
    return _json_from_text(response.get('content') or '')


def _taxonomy(value):
    categories = {}
    for item in value.get('branches', []):
        if not isinstance(item, dict):
            continue
        name = _norm(item.get('name'))
        if not name or name == UNKNOWN or len(name) > 45:
            continue
        aliases = item.get('terms') or []
        categories[name] = {'name': name, 'definition': _norm(item.get('definition'))[:200],
                            'terms': [_norm(term)[:100] for term in aliases[:12] if isinstance(term, str) and term.strip()]}
    return list(categories.values())[:40]


def _induce_taxonomy(topic, papers, cards, rules):
    # Every title participates. Short method and keyword hints avoid sending full
    # abstracts twice. Consolidate proposals before assigning any papers.
    summaries = []
    for key, paper in papers.items():
        facts = cards.get(key, {}).get('facts', {})
        summaries.append({'title': paper['title'], 'keywords': (paper.get('keywords') or paper.get('topics') or [])[:8],
                          'methods': [f['text'][:140] for f in facts.get('method', [])[:2]],
                          'hint': '' if facts.get('method') else (paper.get('abstract') or '')[:350]})
    proposals = []
    for offset in range(0, len(summaries), 80):
        try:
            proposals.extend(_taxonomy(_ask(rules, {'stage': 'discover', 'topic': topic, 'papers': summaries[offset:offset+80]}, 2500)))
        except RuntimeError as error:
            _log.warning('Technology taxonomy discovery unavailable for a batch.', exc_info=True)
            if 'HTTP 403' in str(error) or 'HTTP 401' in str(error):
                return []
        except (ValueError, TypeError, KeyError, AttributeError):
            _log.warning('Technology taxonomy discovery unavailable for a batch.', exc_info=True)
    if len(summaries) <= 80:
        return proposals
    if not proposals:
        return []
    try:
        return _taxonomy(_ask(rules, {'stage': 'consolidate', 'topic': topic, 'proposals': proposals}, 3500))
    except (RuntimeError, ValueError, TypeError, KeyError, AttributeError):
        _log.warning('Technology taxonomy consolidation unavailable.', exc_info=True)
        return []


def _recover_metadata(papers):
    """Only retrieve identifiable missing records in batches; no title guessing."""
    by_doi = defaultdict(list)
    for paper in papers:
        doi = re.sub(r'^https?://(?:dx\.)?doi\.org/', '', paper.get('doi') or '', flags=re.I).casefold()
        if doi:
            by_doi[doi].append(paper)
    if not by_doi:
        return set()
    recovered = set()
    first_year = min(p['year'] for p in papers) - 1
    last_year = max(p['year'] for p in papers) + 1
    keys = list(by_doi)
    for offset in range(0, len(keys), 40):
        try:
            records = paper_sources.openaire_by_dois(keys[offset:offset+40], first_year, last_year, requests)
        except (requests.RequestException, ValueError, TypeError, KeyError):
            _log.warning('Metadata recovery unavailable for DOI batch.')
            continue
        for record in records:
            key = re.sub(r'^https?://(?:dx\.)?doi\.org/', '', record.get('doi') or '', flags=re.I).casefold()
            for paper in by_doi.get(key, []):
                if not paper.get('abstract') and record.get('abstract'):
                    paper['abstract'] = record['abstract']
                    paper['abstractSourceUrl'] = record.get('abstractSourceUrl', record['id'])
                    recovered.add(paper['id'])
                if record.get('keywords') and not paper.get('keywords'):
                    paper['keywords'] = record['keywords']
                    paper['keywordSourceUrl'] = record['id']
                    recovered.add(paper['id'])
    return recovered


def _local_taxonomy(papers, sources, rows):
    """Assign provisional directions from explicit titles/keywords globally."""
    used = {}
    for key, paper in papers.items():
        for kind in ('title', 'keyword', 'topic'):
            evidence = [source for source in sources[key] if source['kind'] == kind]
            for name, pattern in _LOCAL_METHODS:
                source = next((source for source in evidence if re.search(pattern, source['text'], re.I)), None)
                if not source:
                    continue
                # Dataset/benchmark terms in database tags alone commonly describe
                # experiments rather than the paper's own contribution.
                if name == '数据集与基准' and kind != 'title':
                    continue
                proof = {**{k: v for k, v in source.items() if k != 'text'}, 'quote': source['text']}
                rows[key].update(branch=name, focus=rows[key]['focus'] or name, focusEvidence=proof, origin='keyword_match')
                used[name] = {'name': name, 'definition': '标题或数据库标签中的明确技术术语，初步归类', 'terms': []}
                break
            else:
                continue
            break
    return list(used.values())


def build(report, *, use_model=True, progress=lambda done, total: None):
    papers = {p['id']: p for p in report.get('papers', [])}
    cards = {c['paperId']: c for c in report.get('paperCards', []) if c.get('status') == 'ready'}
    method_nodes = defaultdict(list)
    for item in report.get('graph', {}).get('nodes', []):
        if item.get('type') == 'method':
            for entry in item.get('evidence', []):
                if entry.get('quote'):
                    method_nodes[entry['paperId']].append(item['label'])
    rows = {}
    sources = {key: _sources(paper, report) for key, paper in papers.items()}
    for key, paper in papers.items():
        facts = cards.get(key, {}).get('facts', {})
        contributions = facts.get('contribution', [])
        methods = facts.get('method', [])
        focus = next(iter(method_nodes[key]), '') or (methods[0]['text'] if methods else '')
        rows[key] = {'paperId': key, 'branch': focus or UNKNOWN, 'innovations': contributions,
                     'focus': focus, 'baseline': None, 'origin': 'card' if focus else 'unclassified'}
    configured = use_model and papers and all(_settings())
    categories = []
    recovered_count = 0
    attempted_recovery = set()
    if configured:
        rules = load_task_skill('field_lineage')
        taxonomy_rules = load_task_skill('field_lineage_taxonomy')
        # Recover records with no abstract before discovering the global categories.
        incomplete = [paper for paper in papers.values() if not paper.get('abstract') and not paper.get('keywords')]
        attempted_recovery = {paper['id'] for paper in incomplete}
        recovered = _recover_metadata(incomplete)
        recovered_count = len(recovered)
        for key in recovered:
            sources[key] = _sources(papers[key], report)
        categories = _induce_taxonomy(report['topic'], papers, cards, taxonomy_rules)
    if configured and categories:
        by_branch = {category['name']: category for category in categories}
        # Reuse card innovations, but apply the same taxonomy even to previously
        # analyzed papers. A specific alias can provide a conservative fallback.
        for row in rows.values():
            row.update(branch=UNKNOWN, origin='unclassified')

        def alias_fallback(key):
            matches = []
            for category in categories:
                for term in category['terms']:
                    if len(term) < 3:
                        continue
                    expression = re.escape(term)
                    if term.isascii():
                        expression = r'(?<!\w)' + expression + r'(?!\w)'
                    pattern = re.compile(expression, re.I)
                    for source in sources[key]:
                        match = pattern.search(source['text'])
                        if match:
                            quote = source['text'] if source['kind'] in ('keyword', 'topic') else _norm(source['text'][max(0, match.start()-40):match.end()+60])
                            matches.append((category['name'], term, {**{k:v for k,v in source.items() if k != 'text'}, 'quote': quote}))
                            break
                    else:
                        continue
                    break
            if len({item[0] for item in matches}) == 1:
                name, term, proof = matches[0]
                rows[key].update(branch=name, focus=rows[key]['focus'] or term, focusEvidence=proof, origin='keyword_match')

        def classify(batch):
            payload = []
            for key in batch:
                paper = papers[key]
                # Existing extracted claims are compact evidence. For other papers use the title/abstract.
                facts = cards.get(key, {}).get('facts', {})
                if facts:
                    excerpts = [f['quote'] for field in ('method', 'contribution') for f in facts.get(field, []) if f.get('quote')]
                    passages = list(dict.fromkeys(excerpts))
                    # Keep any explicit baseline sentence that may have been missed in card extraction.
                    for source in sources[key]:
                        if source['kind'] == 'title':
                            continue
                        for match in _BASELINE.finditer(source['text']):
                            snippet = source['text'][max(0, match.start()-100):match.end()+200]
                            if snippet not in passages:
                                passages.append(snippet)
                            break
                else:
                    passages = [s['text'][:1600] for s in sources[key] if s['kind'] in ('abstract', 'fulltext')]
                payload.append({'paperId': key, 'title': paper['title'], 'year': paper['year'],
                                'keywords': paper.get('keywords') or [], 'topics': paper.get('topics') or [],
                                'abstractAndPassages': passages,
                                'knownMethods': [f['text'] for f in facts.get('method', [])],
                                'knownContributions': [f['text'] for f in facts.get('contribution', [])]})
            try:
                value = _ask(rules, {'stage': 'classify', 'topic': report['topic'], 'branches': categories, 'papers': payload}, 4500)
                for item in value.get('lineage', []):
                    if not isinstance(item, dict) or item.get('paperId') not in batch:
                        continue
                    key = item['paperId']
                    branch = _norm(item.get('branch'))
                    proof = _evidence(item.get('quote'), sources[key])
                    if branch not in by_branch or not proof:
                        continue
                    row = rows[key]
                    row.update(branch=branch, focus=_norm(item.get('focus'))[:240], focusEvidence=proof, origin='classified')
                    if innovation := _norm(item.get('innovation')):
                        innovation_proof = _evidence(item.get('innovationQuote') or item.get('quote'),
                                                     [s for s in sources[key] if s['kind'] in ('abstract', 'fulltext')])
                        if innovation_proof:
                            row['innovations'] = [{'text': innovation[:350], **innovation_proof}]
                    row['baseline'] = _baseline(item.get('baseline'), sources[key], papers, papers[key])
            except (RuntimeError, ValueError, TypeError, KeyError, AttributeError):
                _log.warning('Innovation classification batch unavailable.', exc_info=True)
            for key in batch:
                if rows[key]['origin'] == 'unclassified':
                    alias_fallback(key)

        ids = list(papers)
        for offset in range(0, len(ids), 20):
            classify(ids[offset:offset+20])
            progress(min(offset+20, len(ids)), len(ids))
        missing = [papers[key] for key in ids if key not in attempted_recovery and rows[key]['origin'] == 'unclassified'
                   and (not papers[key].get('abstract') or not papers[key].get('keywords'))]
        recovered = _recover_metadata(missing)
        recovered_count += len(recovered)
        retry = [key for key in ids if key in recovered]
        for key in retry:
            sources[key] = _sources(papers[key], report)
        for offset in range(0, len(retry), 20):
            classify(retry[offset:offset+20])
            progress(len(ids), len(ids))
    elif configured:
        categories = _local_taxonomy(papers, sources, rows)
    # Keep evidenced same-year relationships unless they would create a cycle.
    for key, row in rows.items():
        baseline = row.get('baseline')
        if not baseline or not baseline['paperId']:
            continue
        seen = {key}
        parent = baseline['paperId']
        while parent:
            if parent in seen:
                baseline['paperId'] = None
                break
            seen.add(parent)
            parent = (rows[parent].get('baseline') or {}).get('paperId')
    groups = defaultdict(list)
    for key, row in rows.items():
        groups[row['branch']].append(row)
    return {'branches': [{'name': name, 'papers': sorted(group, key=lambda r: (papers[r['paperId']]['year'], papers[r['paperId']]['title']))}
                         for name, group in sorted(groups.items(), key=lambda pair: (pair[0] == UNKNOWN, -len(pair[1]), pair[0]))],
            'classified': sum(row['origin'] != 'unclassified' for row in rows.values()), 'total': len(rows),
            'modelClassified': sum(row['origin'] == 'classified' for row in rows.values()),
            'taxonomy': categories, 'recoveredCount': recovered_count,
            'mode': ('model' if configured and categories and any(row['origin'] == 'classified' for row in rows.values())
                     else 'keyword_fallback' if configured and categories else 'existing_cards')}
