"""Durable, user-scoped research jobs with editable plans and checkpointed paper results."""
from __future__ import annotations

import secrets
import threading
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from pathlib import Path

from psycopg.types.json import Jsonb

from src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research import MAX_PAPERS, plan_research, research_paper, synthesize_research
from src.shared.pg_storage import connect, owner_for_root
from src.feature_02_literature_analysis.feature_02_01_chat.self_improvement import review_after_turn
from src.shared.workspace_store import append_chat, chat_context

_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix='zhizhi-research')
_paper_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix='zhizhi-paper')
_active: dict[str, Future] = {}
_active_lock = threading.Lock()


def _submit(job_id: str, target, *args):
    waiting = None
    future = None
    with _active_lock:
        current = _active.get(job_id)
        if current and not current.done():
            waiting = current
        else:
            future = _pool.submit(target, *args)
            _active[job_id] = future
    if waiting:
        if target is _execute:
            waiting.add_done_callback(lambda _: _resume_if_running(job_id, target, args))
        return
    if future:
        future.add_done_callback(lambda _: _forget(job_id, future))


def _resume_if_running(job_id: str, target, args):
    try:
        if _row(args[0], job_id)['status'] == 'running':
            _submit(job_id, target, *args)
    except Exception:
        pass


def _forget(job_id: str, future: Future):
    with _active_lock:
        if _active.get(job_id) is future:
            _active.pop(job_id, None)


def _row(root: Path, job_id: str):
    with connect() as db:
        owner = owner_for_root(db, root)
        row = db.execute('SELECT * FROM zz_research_jobs WHERE owner_id=%s AND id=%s',
                         (owner, job_id)).fetchone()
    if not row:
        raise ValueError('研究任务不存在。')
    return row


def _update(root: Path, job_id: str, **fields):
    if not fields:
        return
    with connect() as db:
        owner = owner_for_root(db, root)
        columns = ','.join(f'{key}=%s' for key in fields)
        values = [Jsonb(value) if key in ('plan', 'findings', 'result') else value
                  for key, value in fields.items()]
        db.execute(f'UPDATE zz_research_jobs SET {columns},updated_at=now() WHERE owner_id=%s AND id=%s',
                   (*values, owner, job_id))


def create_job(root: Path, space_id: str, session_id: str, question: str) -> dict:
    chat_context(root, space_id, session_id)
    job_id = secrets.token_hex(16)
    with connect() as db:
        owner = owner_for_root(db, root)
        existing = db.execute('''SELECT id FROM zz_research_jobs WHERE owner_id=%s AND session_id=%s
            AND status IN ('planning','ready','running','paused','finishing') LIMIT 1''',
            (owner, session_id)).fetchone()
        if existing:
            raise ValueError('当前会话已有未完成的跨论文研究任务，请先处理该任务。')
        db.execute('''INSERT INTO zz_research_jobs(owner_id,id,space_id,session_id,question,status,stage)
            VALUES(%s,%s,%s,%s,%s,'planning','正在确定研究范围')''',
            (owner, job_id, space_id, session_id, question))
    _submit(job_id, _prepare, Path(root), job_id)
    return public_job(root, job_id)


def _prepare(root: Path, job_id: str):
    try:
        row = _row(root, job_id)
        _, session = chat_context(root, row['space_id'], row['session_id'])
        plan = plan_research(row['question'], session.get('report') or {},
                             root=root, space_id=row['space_id'], session_id=row['session_id'])
        if not plan['paperIds']:
            result = {'answer': plan['reason'], 'citations': [], 'agent': 'multi-paper-research',
                      'mode': 'clarify', 'decision': {'requestedAction': 'multi_paper'}}
            _finish(root, job_id, result)
            return
        plan['dependencies'] = {paper_id: [] for paper_id in plan['paperIds']}
        plan['dependencies']['synthesis'] = list(plan['paperIds'])
        _update(root, job_id, plan=plan, status='ready', stage='研究计划待确认')
    except Exception as exc:
        _update(root, job_id, status='failed', stage='规划失败', error=str(exc)[:300])


def _finish(root: Path, job_id: str, result: dict, *, expected_revision: int | None = None):
    row = _row(root, job_id)
    with connect() as db:
        owner = owner_for_root(db, root)
        if expected_revision is None:
            updated = db.execute('''UPDATE zz_research_jobs SET status='finishing',
                stage='正在保存研究结果',updated_at=now()
                WHERE owner_id=%s AND id=%s AND status='planning' ''', (owner, job_id))
        else:
            updated = db.execute('''UPDATE zz_research_jobs SET status='finishing',
                stage='正在保存研究结果',updated_at=now()
                WHERE owner_id=%s AND id=%s AND status='running' AND revision=%s''',
                (owner, job_id, expected_revision))
        if updated.rowcount != 1:
            return False
    append_chat(root, row['space_id'], row['session_id'], row['question'], result['answer'],
                citations=result.get('citations'), agent=result.get('agent') or 'multi-paper-research',
                decision=result.get('decision'), job_id=job_id, task_stage='completed')
    with connect() as db:
        owner = owner_for_root(db, root)
        db.execute('''UPDATE zz_research_jobs SET result=%s,status='completed',
            stage='已完成',updated_at=now() WHERE owner_id=%s AND id=%s''',
            (Jsonb(result), owner, job_id))
    review_after_turn(root, row['space_id'], [
        {'role': 'user', 'text': row['question']},
        {'role': 'assistant', 'text': result['answer']},
    ])
    return True


def _execute(root: Path, job_id: str):
    try:
        while True:
            row = _row(root, job_id)
            if row['status'] != 'running':
                return
            plan, findings, revision = row['plan'], row['findings'], row['revision']
            remaining = [paper_id for paper_id in plan['paperIds'] if paper_id not in findings]
            if not remaining:
                _update(root, job_id, stage='正在综合并复核原文')
                result = synthesize_research(row['question'], plan,
                    [findings[paper_id] for paper_id in plan['paperIds']])
                latest = _row(root, job_id)
                if latest['status'] != 'running':
                    return
                if latest['revision'] != revision:
                    continue
                if _finish(root, job_id, result, expected_revision=revision):
                    return
                continue
            _, session = chat_context(root, row['space_id'], row['session_id'])
            papers = {p.get('id'): p for p in (session.get('report') or {}).get('documents', [])
                      if isinstance(p, dict) and p.get('id')}
            batch = remaining[:3]
            if any(paper_id not in papers for paper_id in batch):
                _update(root, job_id, status='paused', stage='论文材料已变化，请调整计划',
                        error='待分析论文不在当前会话材料中')
                return
            _update(root, job_id, stage=f'正在并行分析 {len(batch)} 篇论文')
            futures = {_paper_pool.submit(research_paper, row['question'], plan, paper_id,
                session['report'], root=root, space_id=row['space_id'],
                session_id=row['session_id']): paper_id for paper_id in batch}
            for future in as_completed(futures):
                paper_id = futures[future]
                try:
                    finding = future.result()
                except Exception as exc:
                    finding = {'paperId': paper_id, 'title': papers[paper_id].get('title'),
                               'status': 'failed', 'claims': [], 'evidence': [],
                               'evidenceGaps': str(exc)[:200]}
                with connect() as db:
                    owner = owner_for_root(db, root)
                    locked = db.execute('''SELECT status,revision,plan,findings FROM zz_research_jobs
                        WHERE owner_id=%s AND id=%s FOR UPDATE''', (owner, job_id)).fetchone()
                    if not locked or locked['status'] == 'cancelled':
                        continue
                    if locked['revision'] != revision or paper_id not in locked['plan']['paperIds']:
                        continue
                    updated = dict(locked['findings'])
                    updated[paper_id] = finding
                    status = 'paused' if finding.get('status') == 'failed' else locked['status']
                    stage = ('分析失败：' + str(papers[paper_id].get('title') or paper_id)[:100]
                             if status == 'paused' and finding.get('status') == 'failed'
                             else f'已完成 {len(updated)}/{len(locked["plan"]["paperIds"])} 篇')
                    db.execute('''UPDATE zz_research_jobs SET findings=%s,status=%s,stage=%s,
                        updated_at=now() WHERE owner_id=%s AND id=%s''',
                        (Jsonb(updated), status, stage, owner, job_id))
            if _row(root, job_id)['status'] != 'running':
                return
    except Exception as exc:
        _update(root, job_id, status='paused', stage='任务已暂停，可重试', error=str(exc)[:300])


def control_job(root: Path, job_id: str, action: str, *, paper_ids=None, aspects=None) -> dict:
    row = _row(root, job_id)
    if action == 'adjust':
        if row['status'] not in ('ready', 'running', 'paused'):
            raise ValueError('当前任务不能调整计划。')
        _, session = chat_context(root, row['space_id'], row['session_id'])
        valid = {str(p['id']) for p in (session.get('report') or {}).get('documents', [])
                 if isinstance(p, dict) and p.get('id')}
        if (not isinstance(paper_ids, list) or not 2 <= len(paper_ids) <= MAX_PAPERS
                or len(set(map(str, paper_ids))) != len(paper_ids)
                or any(not isinstance(x, str) or x not in valid for x in paper_ids)):
            raise ValueError('请选择当前会话中的2至6篇不同论文。')
        if (not isinstance(aspects, list) or len(aspects) > 4
                or any(not isinstance(x, str) or not x.strip() or len(x) > 80 for x in aspects)):
            raise ValueError('比较维度最多4项，每项不超过80字。')
        with connect() as db:
            owner = owner_for_root(db, root)
            locked = db.execute('''SELECT plan,findings,status FROM zz_research_jobs
                WHERE owner_id=%s AND id=%s FOR UPDATE''', (owner, job_id)).fetchone()
            if locked['status'] not in ('ready', 'running', 'paused'):
                raise ValueError('任务状态已变化，请刷新后重试。')
            old = locked['plan']
            findings = {} if aspects != old.get('aspects') else {
                key: value for key, value in locked['findings'].items() if key in paper_ids}
            plan = {'paperIds': paper_ids, 'aspects': [x.strip() for x in aspects],
                    'dependencies': {**{paper_id: [] for paper_id in paper_ids},
                                     'synthesis': list(paper_ids)}}
            db.execute('''UPDATE zz_research_jobs SET plan=%s,findings=%s,revision=revision+1,
                stage='计划已调整，将在当前批次完成后生效',updated_at=now()
                WHERE owner_id=%s AND id=%s''',
                (Jsonb(plan), Jsonb(findings), owner, job_id))
    elif action == 'pause':
        if row['status'] != 'running':
            raise ValueError('任务当前没有运行。')
        _update(root, job_id, status='paused', stage='已暂停；当前批次请求完成后停止')
    elif action in ('start', 'resume', 'retry'):
        if row['status'] not in ('ready', 'paused', 'failed'):
            raise ValueError('当前任务不能开始或继续。')
        if not row['plan'].get('paperIds'):
            _update(root, job_id, status='planning', stage='正在重新确定研究范围', error='')
            _submit(job_id, _prepare, Path(root), job_id)
            return public_job(root, job_id)
        if action == 'retry':
            findings = {key: value for key, value in row['findings'].items()
                        if value.get('status') != 'failed'}
            _update(root, job_id, findings=findings)
        _update(root, job_id, status='running', stage='正在准备逐篇研究', error='')
        _submit(job_id, _execute, Path(root), job_id)
    elif action == 'cancel':
        if row['status'] in ('completed', 'cancelled', 'finishing'):
            raise ValueError('任务已经结束。')
        _update(root, job_id, status='cancelled', stage='已取消')
    else:
        raise ValueError('未知任务操作。')
    return public_job(root, job_id)


def public_job(root: Path, job_id: str) -> dict:
    row = _row(root, job_id)
    if row['status'] in ('planning', 'running', 'finishing'):
        with _active_lock:
            active = job_id in _active and not _active[job_id].done()
        if not active:
            _update(root, job_id, status='paused', stage='服务已重启，请继续任务')
            row = _row(root, job_id)
    _, session = chat_context(root, row['space_id'], row['session_id'])
    titles = {str(p.get('id')): str(p.get('title') or '未命名论文')
              for p in (session.get('report') or {}).get('documents', []) if isinstance(p, dict)}
    return {'id': row['id'], 'spaceId': row['space_id'], 'sessionId': row['session_id'],
            'question': row['question'], 'status': row['status'], 'stage': row['stage'],
            'plan': row['plan'], 'revision': row['revision'], 'error': row['error'],
            'papers': [{'id': paper_id, 'title': title} for paper_id, title in titles.items()],
            'progress': [{'paperId': paper_id, 'title': titles.get(paper_id, paper_id),
                          'status': row['findings'].get(paper_id, {}).get('status', 'pending'),
                          'evidenceCount': len(row['findings'].get(paper_id, {}).get('evidence') or []),
                          'error': (row['findings'].get(paper_id, {}).get('evidenceGaps') or '')
                                   if row['findings'].get(paper_id, {}).get('status') == 'failed' else ''}
                         for paper_id in row['plan'].get('paperIds', [])],
            'result': row['result'] if row['status'] == 'completed' else None}


def active_job(root: Path, space_id: str, session_id: str) -> dict | None:
    chat_context(root, space_id, session_id)
    with connect() as db:
        owner = owner_for_root(db, root)
        row = db.execute('''SELECT id FROM zz_research_jobs
            WHERE owner_id=%s AND space_id=%s AND session_id=%s
            AND status IN ('planning','ready','running','paused','finishing')
            ORDER BY created_at DESC LIMIT 1''', (owner, space_id, session_id)).fetchone()
    return public_job(root, row['id']) if row else None
