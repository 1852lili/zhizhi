"""Evidence-based relevance screening of ranked paper candidates."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import logging
import re
from urllib.parse import urlparse

import requests
from pypdf import PdfReader

from src.feature_03_field_landscape.query_optimizer import _TAL, _OTHER, _ask, plan
from src.feature_02_literature_analysis.feature_02_01_chat.zhizhi_agent import _settings

_log = logging.getLogger(__name__)
_EXPLICIT_FULL = re.compile(r'fully[ -]+supervised|full[ -]+supervision|全监督|完全监督', re.I)
_FULL_EVIDENCE = re.compile(r'fully[ -]+supervised|full[ -]+supervision|supervised temporal action (?:locali[sz]ation|detection)|(?:segment|frame|instance)[ -]level (?:annotat|label)|(?:temporal|action|boundary|dense)[ -]+(?:boundary[ -]+)?(?:annotat|label)|dense temporal supervision|ground[ -]truth.{0,55}(?:action|segment|boundar|interval|proposal)|(?:action|segment|boundar|interval).{0,40}ground[ -]truth|(?:start|end).{0,35}(?:end|start).{0,35}(?:annotat|label|train|supervisi)|全监督|完全监督|(?:动作|时间|时序|边界|区间|帧级).{0,12}标注', re.I)
_CHINESE = re.compile(r'[\u3400-\u9fff]')
_STOP = {'a', 'an', 'the', 'of', 'for', 'in', 'and', 'on', 'with', 'to', 'based'}


def _literal_match(query, content):
    if _CHINESE.search(query):
        return re.sub(r'\s+', '', query) in re.sub(r'\s+', '', content)
    words = set(re.findall(r'[a-z0-9]+', query.casefold())) - _STOP
    return bool(words) and words <= set(re.findall(r'[a-z0-9]+', content.casefold()))


def _screen_batch(topic, scope, papers):
    offered = {f'p{index}': paper for index, paper in enumerate(papers)}
    try:
        value = _ask({'task': 'screen', 'topic': topic, 'scope': scope,
                      'papers': [{'paperId': key, 'title': paper['title'], 'abstract': paper.get('abstract', '')[:4500],
                                  **({'evidence': paper['evidence']} if paper.get('evidence') else {})} for key, paper in offered.items()]}, 2400)
        accepted = {}
        for entry in value.get('accepted') or []:
            if not isinstance(entry, dict) or not isinstance(entry.get('paperId'), str):
                continue
            paper = offered.get(entry['paperId'])
            quote, reason = entry.get('quote'), entry.get('reason')
            if not paper or not isinstance(quote, str) or not isinstance(reason, str) or len(quote.strip()) < 8 or not reason.strip():
                continue
            quote = ' '.join(quote.split())
            source = ' '.join((paper['title'] + ' ' + paper.get('abstract', '')[:4500]).split())
            passage = next((item for item in paper.get('evidence', []) if quote in item['text']), None)
            if (quote in source or passage) and (scope != '全监督视频时序动作定位' or _FULL_EVIDENCE.search(quote)):
                accepted[paper['id']] = {'basis': 'fulltext_evidence' if passage else 'model_screened', 'quote': quote, 'reason': reason.strip()[:300], 'status': 'confirmed'}
                if passage:
                    accepted[paper['id']].update(page=passage['page'], evidenceUrl=paper['evidenceUrl'])
            else:
                accepted[paper['id']] = {'status': 'uncertain', 'reason': '相关性判断通过，但尚缺可逐字核对的监督证据'}
        for entry in value.get('uncertain') or []:
            if isinstance(entry, dict) and isinstance(entry.get('paperId'), str) and entry['paperId'] in offered:
                paper = offered[entry['paperId']]
                accepted.setdefault(paper['id'], {'status': 'uncertain', 'reason': str(entry.get('reason') or '摘要证据不足')[:300]})
        for entry in value.get('excluded') or []:
            paper_id = entry.get('paperId') if isinstance(entry, dict) else entry
            if isinstance(paper_id, str) and paper_id in offered:
                accepted.setdefault(offered[paper_id]['id'], None)
        return accepted
    except (RuntimeError, ValueError, TypeError, AttributeError):
        _log.warning('Relevance screening failed; uncertain papers excluded.')
        return {}


def screen(topic, search_plan, papers, cache):
    pending = []
    for paper in papers:
        key = (paper['id'], paper['title'], paper.get('abstract', ''))
        if key in cache:
            continue
        title = paper['title']
        content = title + ' ' + paper.get('abstract', '')
        kind = search_plan['kind']
        if kind.startswith('tal'):
            if not _TAL.search(content):
                cache[key] = None
                continue
            if kind == 'tal' or (re.match(r'^fully supervised temporal action (?:locali[sz]ation|detection)\b', title, re.I) and not _OTHER.search(title)):
                cache[key] = {'basis': 'task_match', 'reason': search_plan['scope']}
                continue
            if _OTHER.search(title):
                cache[key] = None
                continue
            if not paper.get('abstract'):
                cache[key] = {'status': 'uncertain', 'reason': '缺少摘要，监督方式待核验'}
                continue
        elif kind == 'general_literal':
            cache[key] = {'basis': 'literal_match', 'reason': search_plan['scope']} if _literal_match(search_plan['query'], content) else None
            continue
        pending.append((key, paper))
    if pending and all(_settings()):
        batches = [pending[i:i + 10] for i in range(0, len(pending), 10)]
        with ThreadPoolExecutor(max_workers=3) as executor:
            results = executor.map(lambda batch: _screen_batch(topic, search_plan['scope'], [paper for _, paper in batch]), batches)
            for batch, accepted in zip(batches, results):
                for key, paper in batch:
                    if paper['id'] not in accepted and search_plan['kind'] == 'tal_full' and _TAL.search(paper['title']):
                        cache[key] = {'status': 'uncertain', 'reason': '任务标题相关，但模型未返回明确监督方式判断'}
                    else:
                        cache[key] = accepted.get(paper['id'])
    else:
        for key, paper in pending:
            cache[key] = None
    result = []
    for paper in papers:
        decision = cache.get((paper['id'], paper['title'], paper.get('abstract', '')))
        if decision and decision.get('status') != 'uncertain':
            result.append({**paper, 'relevance': decision})
    return result


def _open_pdf_url(paper):
    arxiv_id = paper.get('arxivId') or ''
    if re.fullmatch(r'\d{4}\.\d{4,5}(?:v\d+)?', arxiv_id):
        return f'https://arxiv.org/pdf/{arxiv_id}'
    url = paper.get('openAccessUrl') or ''
    parsed = urlparse(url)
    if parsed.scheme == 'https' and parsed.netloc in ('arxiv.org', 'openaccess.thecvf.com') and ('/pdf/' in parsed.path or parsed.path.endswith('.pdf')):
        return url
    return ''


_CORE_SECTIONS = re.compile(
    r'\b(methodology|our approach|we propose|we introduce|we evaluate|experimental results|'
    r'ablation study|limitations? of (?:our|this)|our (?:main )?limitation|future work)\b'
    r'|本文提出|实验结果|消融实验|局限性|未来工作', re.I)


def _evidence_passages(paper, session, *, core=False):
    url = _open_pdf_url(paper)
    if not url:
        return None
    try:
        with session.get(url, timeout=18, stream=True, allow_redirects=False) as response:
            if response.status_code != 200:
                return None
            payload = bytearray()
            for chunk in response.iter_content(65536):
                payload.extend(chunk)
                if len(payload) > 12 * 1024 * 1024:
                    return None
        reader = PdfReader(BytesIO(payload))
        snippets = []
        for page_num, page in enumerate(reader.pages[:12], 1):
            text = ' '.join((page.extract_text() or '').split())
            if re.match(r'^references\b', text, re.I):
                break
            for match in (_CORE_SECTIONS if core else _FULL_EVIDENCE).finditer(text):
                excerpt = text[max(0, match.start()-240):min(len(text), match.end()+240)].strip()
                priority = bool(re.search(r'\b(train|loss|target|ground.truth|regression|annotat)', excerpt, re.I))
                if core:
                    cue = match.group().lower()
                    section = ('limitations' if re.search('limit|future|局限|未来', cue) else
                               'results' if re.search('evaluat|experiment|ablation|实验', cue) else 'method')
                    if not any(item[1]['section'] == section for item in snippets):
                        snippets.append((True, {'page': page_num, 'text': excerpt, 'section': section}))
                elif not any(item[1]['text'] == excerpt for item in snippets):
                    snippets.append((priority, {'page': page_num, 'text': excerpt}))
        if snippets:
            snippets.sort(key=lambda item: not item[0])
            return {**paper, 'evidenceUrl': url, 'evidence': [item[1] for item in snippets[:3]]}
    except Exception:
        _log.debug('Could not extract supervision evidence from open PDF.', exc_info=True)
    return None


def core_passages(papers, progress, session=requests):
    eligible = [paper for paper in papers if _open_pdf_url(paper)]
    passages = {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for index, item in enumerate(pool.map(lambda p: _evidence_passages(p, session, core=True), eligible), 1):
            if item:
                passages[item['id']] = {'url': item['evidenceUrl'], 'passages': item['evidence']}
            progress(index, len(eligible))
    return passages


def verify_uncertain(topic, search_plan, ranked, cache, session, *, desired, progress=lambda: None):
    if search_plan['kind'] != 'tal_full' or not all(_settings()):
        return []
    eligible = [paper for paper in ranked if (cache.get((paper['id'], paper['title'], paper.get('abstract', ''))) or {}).get('status') == 'uncertain'
                and paper.get('abstract') and _TAL.search(paper['title']) and _open_pdf_url(paper)]
    # Standard TAL papers often describe the architecture and evaluation in
    # the abstract while explaining their annotation scheme in training.
    # Prioritize these cues for evidence lookup, not for acceptance.
    cues = re.compile(r'\b(?:boundary|boundaries|regression|classification|benchmark|training|loss|ground.truth|annotat\w*)\b', re.I)
    eligible.sort(key=lambda paper: -len({match.group(0).casefold() for match in cues.finditer(paper['abstract'])}))
    eligible = eligible[:30]
    confirmed = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for offset in range(0, len(eligible), 5):
            progress()
            enriched = [paper for paper in pool.map(lambda p: _evidence_passages(p, session), eligible[offset:offset+5]) if paper]
            if enriched:
                decisions = _screen_batch(topic, search_plan['scope'], enriched)
                for paper in enriched:
                    decision = decisions.get(paper['id']) or {}
                    if decision.get('status') == 'confirmed':
                        cache[(paper['id'], paper['title'], paper.get('abstract', ''))] = decision
                        confirmed.append({**paper, 'relevance': decision})
            if len(confirmed) >= desired:
                break
    return confirmed
