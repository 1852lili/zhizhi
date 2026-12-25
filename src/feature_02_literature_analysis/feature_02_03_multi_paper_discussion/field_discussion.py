"""Space-scoped comparison and evidence-checked research directions."""
from concurrent.futures import ThreadPoolExecutor
import logging
from pathlib import Path
import re
import time
import uuid

from psycopg.types.json import Jsonb

from src.shared import pg_storage
from src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.discussion_graph import _generate, _rank, build_discussion_graph
from src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.model_comparison import build_model_comparison_graph, compare_models
from src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research import MAX_PAPERS
from src.shared.skill_loader import load_field_matrix, load_model_comparison_config

_workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix='field-discussion')
_model_workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix='model-comparison')
_log = logging.getLogger(__name__)
_graph = build_discussion_graph()
_model_graph = build_model_comparison_graph(_generate, _rank)
_MODEL_JOB_TIMEOUT = 600


def _space(db, root, space_id):
    owner = pg_storage.owner_for_root(db, root)
    row = db.execute('SELECT name FROM zz_spaces WHERE owner_id=%s AND id=%s',
                     (owner, space_id)).fetchone()
    if not row:
        raise ValueError('研究空间不存在。')
    return owner, row['name']


def _catalog(db, root, owner, space_id, selected=None):
    matrix = load_field_matrix()
    files = db.execute("""SELECT id,name FROM zz_files WHERE owner_id=%s AND space_id=%s
        AND folder='原始资料' AND right(lower(name),4)='.pdf' ORDER BY position""", (owner, space_id))
    papers = {row['id']: {'id': row['id'], 'filename': row['name'], 'title': row['name'],
                         'ready': False} for row in files}
    reports = db.execute("""SELECT report FROM zz_sessions
        WHERE owner_id=%s AND space_id=%s AND jsonb_typeof(report)='object'
        ORDER BY position DESC""", (owner, space_id))
    if selected is not None:
        papers = {key: paper for key, paper in papers.items() if key in selected}
    for row in reports:
        for doc in (row['report'].get('documents') or []):
            paper = papers.get(doc.get('workspaceFileId'))
            if not paper or paper['ready']:
                continue
            url = doc.get('localPdfUrl') or ''
            if not re.fullmatch(r'/api/uploads/[a-f0-9]{24}\.pdf', url):
                continue
            if not (Path(root) / 'data' / 'uploads' / Path(url).name).is_file():
                continue
            evidence = _evidence(doc, matrix)
            if evidence:
                paper.update(title=doc.get('title') or paper['filename'], ready=True,
                             url=url, year=doc.get('year'), evidence=evidence,
                             singlePaperCells=_single_paper_cells(doc, matrix), document=doc)
    return papers


def _evidence(doc, matrix):
    result = {}
    sections = {item.get('id'): item for item in
                (doc.get('organizedAnalysis') or {}).get('sections', [])}
    for column in matrix['columns']:
        key = column['id']
        candidates = list(sections.get(key, {}).get('evidence') or [])
        if not doc.get('sourceNote'):
            candidates.extend((doc.get('sections') or {}).get(name) for name in column['fallbackSections'])
        for item in candidates:
            if not item:
                continue
            page = item.get('page')
            text = str(item.get('text') or item.get('caption') or '').strip()
            if type(page) is int and page > 0 and text:
                entry = {'page': page, 'text': text[:matrix['generation']['excerptLength']]}
                excerpts = result.setdefault(key, [])
                if entry not in excerpts:
                    excerpts.append(entry)
                if len(excerpts) == column['excerptLimit']:
                    break
    return result


def _single_paper_cells(doc, matrix):
    organized = doc.get('organizedAnalysis') or {}
    if organized.get('status') not in (None, 'completed'):
        return {}
    marker = re.compile(r'\[(p\d+b\d+)\]')
    limits = matrix['generation']
    cells = {}
    for section in organized.get('sections', []):
        original = section.get('text')
        if not isinstance(original, str):
            continue
        sources = {item['id']: item for item in [*section.get('evidence', []), *section.get('media', [])]
                   if item.get('id') and type(item.get('page')) is int and item['page'] > 0
                   and (item.get('text') or item.get('caption'))}
        sentences, source_ids = [], []
        for sentence in re.split(r'(?<=[。！？])\s*|\n+', original.strip()):
            plain = marker.sub('', sentence).strip()
            if len(''.join(sentences)) + len(plain) > limits['maxLength']:
                break
            if re.search(r'[\u3400-\u9fff]', plain):
                sentences.append(plain)
                source_ids.extend(marker.findall(sentence))
            if len(sentences) == 2:
                break
        chosen = [sources[key] for key in dict.fromkeys(source_ids) if key in sources] if source_ids else list(sources.values())
        if not sentences or not chosen:
            continue
        limit = max(limits['citationLimit'], len(set(source_ids)))
        cells[section['id']] = {
            'text': ''.join(sentences),
            'evidence': [{'page': item['page'],
                          'text': str(item.get('text') or item.get('caption'))[:limits['excerptLength']],
                          'title': doc['title'], 'url': f"{doc['localPdfUrl']}#page={item['page']}"}
                         for item in chosen[:limit]],
        }
    return cells


def _comparison(papers):
    citations, rows = [], []
    for paper in papers:
        cells = {}
        for key, excerpts in paper['evidence'].items():
            cells[key] = []
            for excerpt in excerpts:
                number = len(citations) + 1
                cells[key].append(number)
                citations.append({**excerpt, 'number': number, 'paperId': paper['id'],
                                  'title': paper['title'], 'dimension': key,
                                  'url': f"{paper['url']}#page={excerpt['page']}"})
        rows.append({'id': paper['id'], 'title': paper['title'], 'year': paper['year'], 'cells': cells,
                     'singlePaperCells': paper.get('singlePaperCells', {})})
    return {'papers': rows, 'citations': citations, 'landscape': [], 'opportunities': [],
            'synthesisStatus': 'pending', 'stage': 'queued', 'researchScope': {'status': 'pending'}}


def _matrix_view(report, previous_papers=None):
    spec = load_field_matrix()
    columns = [{key: column[key] for key in ('id', 'label')} for column in spec['columns']]
    claims = {(item['paperId'], item['dimension']): item for item in report.get('comparison', [])}
    evidence = {item['number']: item for item in report['citations']}
    next_number = max(evidence, default=0) + 1
    rules = {column['id']: column for column in spec['columns']}
    rows = []
    for paper in report['papers']:
        cells = []
        source_cells = paper.get('singlePaperCells')
        if source_cells is None:
            source_cells = (previous_papers or {}).get(paper['id'], {}).get('singlePaperCells', {})
        for column in columns:
            key = column['id']
            source = source_cells.get(key)
            if source:
                refs = []
                for citation in source['evidence']:
                    evidence[next_number] = {**citation, 'number': next_number}
                    refs.append(next_number)
                    next_number += 1
                cells.append({'kind': 'single-paper', 'text': source['text'], 'refs': refs})
                continue
            explanation = claims.get((paper['id'], key), {})
            refs = [number for number in (explanation.get('refs') or paper['cells'].get(key, []))
                    if number in evidence]
            if not refs:
                kind, text = 'missing', spec['display']['missingText']
            elif explanation.get('claim'):
                kind, text = 'summary', explanation['claim']
            elif rules[key].get('showRawExcerpt', True):
                kind, text = 'excerpt', evidence[refs[0]]['text']
            else:
                kind, text, refs = 'missing', spec['display']['missingAnalysisText'], []
            cells.append({'kind': kind, 'text': text, 'refs': refs})
        rows.append({'id': paper['id'], 'title': paper['title'], 'cells': cells})
    coverage = [{'label': column['label'], 'count': sum(bool(row['cells'][index]['refs']) for row in rows)}
                for index, column in enumerate(columns)]
    return {'display': spec['display'], 'columns': columns, 'rows': rows,
            'coverage': coverage, 'citations': list(evidence.values())}


def _run(root, owner, space_id, discussion_id, topic, result, documents):
    stage = result['stage']

    def progress(next_stage):
        nonlocal stage
        if next_stage == stage:
            return
        with pg_storage.connect() as db:
            updated = db.execute("""UPDATE zz_field_discussions
                SET result=jsonb_set(result, '{stage}', %s)
                WHERE owner_id=%s AND space_id=%s AND id=%s AND status='running'""",
                                 (Jsonb(next_stage), owner, space_id, discussion_id)).rowcount
            if not updated:
                raise RuntimeError('领域研讨任务已失效。')
        stage = next_stage

    def save_scope(scope):
        with pg_storage.connect() as db:
            updated = db.execute("""UPDATE zz_field_discussions
                SET result=jsonb_set(result, '{researchScope}', %s)
                WHERE owner_id=%s AND space_id=%s AND id=%s AND status='running'""",
                                 (Jsonb(scope), owner, space_id, discussion_id)).rowcount
            if not updated:
                raise RuntimeError('领域研讨任务已失效。')
        result['researchScope'] = scope

    try:
        state = _graph.invoke({'topic': topic, 'papers': result['papers'], 'citations': result['citations']},
                              context={'root': root, 'documents': documents, 'progress': progress,
                                       'save_scope': save_scope},
                              config={'max_concurrency': 4})
        result = {**result, **state['result'], 'stage': 'done'}
    except Exception:
        _log.exception('Field discussion %s failed at %s.', discussion_id, stage)
        if result['researchScope']['status'] == 'pending':
            result['researchScope'] = {'status': 'unavailable'}
        result = {**result, 'synthesisStatus': 'unavailable', 'failedStage': stage, 'stage': 'done'}
    with pg_storage.connect() as db:
        db.execute("""UPDATE zz_field_discussions SET status='finished',result=%s
            WHERE owner_id=%s AND space_id=%s AND id=%s AND status='running'""",
                   (Jsonb(result), owner, space_id, discussion_id))


def list_discussions(root, space_id):
    with pg_storage.connect() as db:
        owner, name = _space(db, root, space_id)
        db.execute("""UPDATE zz_field_discussions SET status='interrupted'
            WHERE owner_id=%s AND space_id=%s AND status='running'
            AND created_at < now() - interval '10 minutes'""", (owner, space_id))
        papers = _catalog(db, root, owner, space_id)
        rows = db.execute("""SELECT id,topic,status,created_at FROM zz_field_discussions
            WHERE owner_id=%s AND space_id=%s ORDER BY created_at DESC LIMIT 50""", (owner, space_id))
        return {'spaceName': name, 'maxPapers': MAX_PAPERS,
                'papers': [{key: item[key] for key in ('id', 'filename', 'title', 'ready')} for item in papers.values()],
                'discussions': [{**row, 'created_at': row['created_at'].isoformat()} for row in rows]}


def get_discussion(root, space_id, discussion_id):
    with pg_storage.connect() as db:
        owner, _ = _space(db, root, space_id)
        db.execute("""UPDATE zz_field_discussions SET status='interrupted'
            WHERE owner_id=%s AND space_id=%s AND id=%s AND status='running'
            AND created_at < now() - interval '10 minutes'""", (owner, space_id, discussion_id))
        row = db.execute("""SELECT id,topic,status,result FROM zz_field_discussions
            WHERE owner_id=%s AND space_id=%s AND id=%s""", (owner, space_id, discussion_id)).fetchone()
        if not row:
            raise ValueError('研讨记录不存在。')
        comparison = row['result'].get('modelComparison', {})
        if comparison.get('status') == 'running' and not _model_job_active(comparison):
            row['result']['modelComparison'] = {'status': 'interrupted'}
        elif comparison.get('stages'):
            descriptions = {stage['id']: stage['description'] for stage in load_model_comparison_config()['stages']}
            comparison['stages'] = [
                {**stage, 'description': descriptions.get(stage['id'], stage.get('description', ''))}
                for stage in comparison['stages']
            ]
        legacy_ids = {paper['id'] for paper in row['result']['papers'] if 'singlePaperCells' not in paper}
        legacy = _catalog(db, root, owner, space_id, legacy_ids) if legacy_ids else None
        return {**row, 'matrix': _matrix_view(row['result'], legacy)}


def _model_job_active(comparison):
    return (comparison.get('status') == 'running'
            and time.time() - comparison.get('startedAt', 0) < _MODEL_JOB_TIMEOUT)


def _run_model_comparison(root, owner, space_id, discussion_id, job_id, report, documents):
    try:
        comparison = compare_models(_model_graph, root, report, documents)
    except Exception:
        _log.exception('Model comparison failed for discussion %s.', discussion_id)
        comparison = {'status': 'unavailable'}
    with pg_storage.connect() as db:
        db.execute("""UPDATE zz_field_discussions SET result=jsonb_set(result, '{modelComparison}', %s)
            WHERE owner_id=%s AND space_id=%s AND id=%s
            AND result->'modelComparison'->>'jobId'=%s""", (Jsonb(comparison), owner, space_id, discussion_id, job_id))


def start_model_comparison(root, space_id, discussion_id):
    if not isinstance(discussion_id, str) or not re.fullmatch(r'[a-f0-9]{32}', discussion_id):
        raise ValueError('研讨记录无效。')
    with pg_storage.connect() as db:
        owner, _ = _space(db, root, space_id)
        pg_storage._lock_workspace(db, owner)
        row = db.execute("""SELECT status,result FROM zz_field_discussions
            WHERE owner_id=%s AND space_id=%s AND id=%s FOR UPDATE""",
                         (owner, space_id, discussion_id)).fetchone()
        if not row:
            raise ValueError('研讨记录不存在。')
        if row['status'] == 'running':
            raise ValueError('请等本轮研讨保存后再生成模型对照。')
        report = row['result']
        if _model_job_active(report.get('modelComparison', {})):
            return {'id': discussion_id}
        paper_ids = {paper['id'] for paper in report['papers']}
        expected_pdfs = {item['paperId']: item['url'].split('#', 1)[0] for item in report['citations']}
        catalog = _catalog(db, root, owner, space_id, paper_ids)
        documents = {key: item['document'] for key, item in catalog.items()
                     if item['ready'] and item['url'] == expected_pdfs.get(key)}
        if not documents:
            raise ValueError('所选论文的原始 PDF 已不可用。')
        job_id = uuid.uuid4().hex
        pending = {'status': 'running', 'jobId': job_id, 'startedAt': time.time()}
        db.execute("""UPDATE zz_field_discussions SET result=jsonb_set(result, '{modelComparison}', %s)
            WHERE owner_id=%s AND space_id=%s AND id=%s""", (Jsonb(pending), owner, space_id, discussion_id))
    _model_workers.submit(_run_model_comparison, root, owner, space_id, discussion_id, job_id, report, documents)
    return {'id': discussion_id}


def start_discussion(root, space_id, topic, selected):
    if not isinstance(topic, str) or not 1 <= len(topic.strip()) <= 180:
        raise ValueError('请输入 1–180 字的研究议题。')
    topic = topic.strip()
    if not isinstance(selected, list) or not all(isinstance(key, str) for key in selected):
        raise ValueError('论文选择无效。')
    chosen = list(dict.fromkeys(selected))
    if not 2 <= len(chosen) <= MAX_PAPERS:
        raise ValueError(f'请选择 2–{MAX_PAPERS} 篇已分析的论文。')
    with pg_storage.connect() as db:
        owner, _ = _space(db, root, space_id)
        pg_storage._lock_workspace(db, owner)
        running = db.execute("""SELECT id FROM zz_field_discussions WHERE owner_id=%s
            AND space_id=%s AND status='running' AND created_at >= now() - interval '10 minutes'""",
                             (owner, space_id)).fetchone()
        if running:
            raise ValueError('当前研究空间已有一项研讨在生成。')
        papers = _catalog(db, root, owner, space_id, set(chosen))
        if any(not papers.get(key, {}).get('ready') for key in chosen):
            raise ValueError('所选论文不在当前空间，或缺少可定位的原文。请重新选择。')
        result = _comparison([papers[key] for key in chosen])
        discussion_id = uuid.uuid4().hex
        db.execute("""INSERT INTO zz_field_discussions(owner_id,space_id,id,topic,status,result)
            VALUES(%s,%s,%s,%s,'running',%s)""", (owner, space_id, discussion_id, topic, Jsonb(result)))
    documents = {key: papers[key]['document'] for key in chosen}
    _workers.submit(_run, root, owner, space_id, discussion_id, topic, result, documents)
    return {'id': discussion_id}
