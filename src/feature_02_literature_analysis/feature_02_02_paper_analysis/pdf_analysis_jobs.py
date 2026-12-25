"""Durable progress and results for session PDF analysis."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import logging
from uuid import uuid4

from psycopg.types.json import Jsonb

from src.feature_02_literature_analysis.feature_02_02_paper_analysis.organizer import organize
from src.feature_02_literature_analysis.feature_02_02_paper_analysis.pdf_analysis_log import PdfAnalysisLog
from src.shared.pg_storage import _lock_workspace, connect, owner_for_root
from src.feature_02_literature_analysis.feature_02_02_paper_analysis.zhizhi_research import build_report

log = logging.getLogger(__name__)
_worker_id = uuid4().hex
_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='zhizhi-pdf')
_STAGES = {
    'opening': '读取研究空间中已保存的 PDF',
    'extracting': 'MinerU 开始提取正文、图片和表格',
    'parsed': '结构解析完成',
    'analyzing': '开始整理论文和图表',
    'guiding': '开始生成逐条引用的重点解读',
    'checking': '开始核对原文引用和图表',
    'saving': '写入论文整理结果',
    'done': '论文整理完成',
}


def _session(db, owner, space, session):
    row = db.execute("""SELECT report,excluded_materials FROM zz_sessions
        WHERE owner_id=%s AND space_id=%s AND id=%s""", (owner, space, session)).fetchone()
    if not row:
        raise ValueError('研究会话不存在。')
    return row


def status(root, space, session, seen=''):
    with connect() as db:
        owner = owner_for_root(db, root)
        batch = db.execute("""SELECT id,worker,status,papers FROM zz_pdf_analysis
            WHERE owner_id=%s AND session_id=%s AND space_id=%s""", (owner, session, space)).fetchone()
        current = _session(db, owner, space, session)
    if not batch:
        return {'job': None}
    worker = batch.pop('worker')
    if batch['status'] == 'interrupted' or (batch['status'] == 'running' and worker != _worker_id):
        batch['status'] = 'interrupted'
        for paper in batch['papers']:
            if paper['stage'] not in ('done', 'failed'):
                paper['stage'] = 'interrupted'
    response = {'job': batch}
    report = current['report'] or {}
    if batch['status'] == 'finished' and batch['id'] != seen and report.get('pdfBatchId') == batch['id']:
        response['report'] = report
    return response


def start(root, space, session, filenames, parse_document, *, retry=False):
    if (not isinstance(filenames, list) or not 1 <= len(filenames) <= 10
            or any(not isinstance(name, str) or not name.lower().endswith('.pdf') for name in filenames)
            or len(set(filenames)) != len(filenames)):
        raise ValueError('请选择 1–10 篇不重复的 PDF。')
    if type(retry) is not bool or (retry and len(filenames) != 1):
        raise ValueError('单篇重试只能指定一篇 PDF。')
    batch = uuid4().hex
    with connect() as db:
        owner = owner_for_root(db, root)
        _lock_workspace(db, owner)
        session_row = _session(db, owner, space, session)
        previous = db.execute("""SELECT status,worker,papers FROM zz_pdf_analysis
            WHERE owner_id=%s AND session_id=%s AND space_id=%s""", (owner, session, space)).fetchone()
        if previous and previous['status'] == 'running' and previous['worker'] == _worker_id:
            if retry:
                raise ValueError('请等待当前论文分析结束后再重试。')
            return
        files = db.execute("""SELECT id,name FROM zz_files WHERE owner_id=%s AND space_id=%s
            AND folder='原始资料' AND name=ANY(%s)""", (owner, space, filenames)).fetchall()
        by_name = {row['name']: row['id'] for row in files}
        if set(by_name) != set(filenames) or set(filenames).intersection(session_row['excluded_materials']):
            raise ValueError('部分 PDF 未保存或已从会话移除。')
        if retry:
            papers = previous['papers'] if previous else []
            if previous and previous['status'] in ('interrupted', 'running'):
                for paper in papers:
                    if paper['stage'] not in ('done', 'failed'):
                        paper['stage'] = 'interrupted'
            name = filenames[0]
            target = next((index for index, paper in enumerate(papers)
                           if paper['name'] == name and paper['fileId'] == by_name[name]
                           and _can_retry(paper)), None)
            if target is None:
                raise ValueError('这篇论文没有可重试的处理记录；请核对当前会话中的文件。')
            paper = papers[target]
            paper.pop('error', None)
            paper.pop('notice', None)
            paper.update(stage='queued', steps=['queued'])
            targets = [target]
        else:
            papers = [{'name': name, 'fileId': by_name[name], 'stage': 'queued', 'steps': ['queued']} for name in filenames]
            targets = list(range(len(papers)))
        for target in targets:
            paper = papers[target]
            index = target + 1
            message = '等待单篇重试' if retry else 'PDF 已保存，等待分析'
            PdfAnalysisLog(root, batch, index)('INFO', 'queued', f"{message}：{paper['name']}")
            paper['logUrl'] = f'/api/pdf-analysis/log?batch={batch}&paper={index}'
        db.execute("""INSERT INTO zz_pdf_analysis(owner_id,session_id,space_id,id,worker,status,papers)
            VALUES(%s,%s,%s,%s,%s,'running',%s) ON CONFLICT(owner_id,session_id) DO UPDATE
            SET id=excluded.id,space_id=excluded.space_id,worker=excluded.worker,
                status=excluded.status,papers=excluded.papers""",
            (owner, session, space, batch, _worker_id, Jsonb(papers)))
    future = _pool.submit(_run, root, owner, space, session, batch, papers, targets, retry, parse_document)
    future.add_done_callback(lambda future: _mark_interrupted(future, root, owner, session, batch, targets))


def _can_retry(paper):
    return paper['stage'] in ('failed', 'interrupted') or bool(paper.get('notice'))


def _mark_interrupted(future, root, owner, session, batch, targets):
    error = future.exception()
    if error is None:
        return
    log.error('PDF batch %s stopped unexpectedly (%s)', batch, type(error).__name__)
    for target in targets:
        try:
            PdfAnalysisLog(root, batch, target + 1)('ERROR', 'interrupted', '任务意外中断', error)
        except OSError:
            log.exception('Could not append interruption to PDF analysis log')
    with connect() as db:
        db.execute("""UPDATE zz_pdf_analysis SET status='interrupted'
            WHERE owner_id=%s AND session_id=%s AND id=%s AND status='running'""", (owner, session, batch))


def _save_progress(owner, session, batch, papers):
    with connect() as db:
        return db.execute("""UPDATE zz_pdf_analysis SET papers=%s WHERE owner_id=%s AND session_id=%s AND id=%s
            AND status='running'""", (Jsonb(papers), owner, session, batch)).rowcount == 1


def _run(root, owner, space, session, batch, papers, targets, retry, parse_document):
    documents = []
    upload_dir, parsed_dir = root / 'data' / 'uploads', root / 'data' / 'parsed'
    for target in targets:
        index = target + 1
        paper = papers[target]
        diagnostic = PdfAnalysisLog(root, batch, index)

        def progress(stage):
            if paper['stage'] != stage:
                diagnostic('INFO', stage, _STAGES.get(stage, stage))
                paper['stage'] = stage
                if stage not in paper['steps']:
                    paper['steps'].append(stage)
                if not _save_progress(owner, session, batch, papers):
                    raise RuntimeError('论文分析任务已失效。')

        try:
            progress('opening')
            with connect() as db:
                row = db.execute("""SELECT data FROM zz_files WHERE owner_id=%s AND space_id=%s
                    AND id=%s""", (owner, space, paper['fileId'])).fetchone()
            if not row:
                raise ValueError('PDF 已被移除或替换。')
            payload = bytes(row['data'])
            digest = hashlib.sha256(paper['name'].encode() + b'\0' + payload).hexdigest()[:24]
            asset = upload_dir / f'{digest}.pdf'
            upload_dir.mkdir(parents=True, exist_ok=True)
            if not asset.is_file() or asset.stat().st_size != len(payload):
                with asset.with_suffix('.part').open('wb') as output:
                    output.write(payload)
                asset.with_suffix('.part').replace(asset)
            paper['pdfUrl'] = f'/api/uploads/{asset.name}'
            document = parse_document(asset, parsed_dir, paper['name'], payload, progress, diagnostic=diagnostic)
            parsed = document['parsedDocument']
            if parsed['status'] != 'completed':
                raise ValueError(parsed.get('error') or 'PDF 解析未完成。')
            paper['packageUrl'] = parsed.get('packageUrl')
            paper['parsed'] = True
            progress('analyzing')
            document['organizedAnalysis'] = organize(document, parsed_dir, guided=True, progress=progress,
                                                     diagnostic=diagnostic)
            document['analysisLogUrl'] = paper['logUrl']
            document['workspaceFileId'] = paper['fileId']
            paper['resultUrl'] = document['organizedAnalysis']['url']
            if document['organizedAnalysis'].get('guidedStatus') == 'unavailable':
                paper['notice'] = '基础分析已保存，逐条引用的重点解读未生成，可重新分析。'
            documents.append(document)
            progress('done')
        except Exception as exc:
            log.warning('PDF analysis failed for batch %s, stage %s (%s)',
                        batch, paper['stage'], type(exc).__name__)
            diagnostic('ERROR', paper['stage'], '本篇处理失败', exc)
            paper['error'] = '处理失败，请查看解析日志。'
            paper['stage'] = 'failed'
            if not _save_progress(owner, session, batch, papers):
                return
    with connect() as db:
        _lock_workspace(db, owner)
        if not db.execute("""UPDATE zz_pdf_analysis SET status='finished',papers=%s
            WHERE owner_id=%s AND session_id=%s AND id=%s""", (Jsonb(papers), owner, session, batch)).rowcount:
            return
        current = _session(db, owner, space, session)
        allowed = {r['id'] for r in db.execute("""SELECT id,name FROM zz_files WHERE owner_id=%s AND space_id=%s
            AND folder='原始资料'""", (owner, space)) if r['name'] not in current['excluded_materials']}
        kept = [doc for doc in documents if doc['workspaceFileId'] in allowed]
        if kept:
            if retry:
                updated = {doc['workspaceFileId']: doc for doc in kept}
                existing = (current['report'] or {}).get('documents', [])
                by_file = {doc['workspaceFileId']: doc for doc in existing if doc.get('workspaceFileId') in allowed}
                by_file.update(updated)
                order = dict.fromkeys([paper['fileId'] for paper in papers] + list(by_file))
                kept = [by_file[file_id] for file_id in order if file_id in by_file]
            report = build_report(kept, '上传 PDF 文献分析')
            report['pdfBatchId'] = batch
            db.execute('UPDATE zz_sessions SET report=%s WHERE owner_id=%s AND id=%s',
                       (Jsonb(report), owner, session))
