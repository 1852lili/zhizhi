"""PostgreSQL storage for Zhizhi accounts, workspaces, memory and evidence."""
from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import secrets
import threading
import time
import uuid
import requests
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import psycopg
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from src.feature_02_literature_analysis.feature_02_01_chat.memory_policy import MEMORY_GROUPS, MEMORY_LIMITS, bounded_memories, memory_text_allowed


_schema_lock = threading.Lock()
_schema_ready = False


def dsn():
    value = os.getenv('DATABASE_URL', '')
    if not value:
        raise RuntimeError('尚未设置 PostgreSQL DATABASE_URL。')
    return value.replace('postgresql+psycopg://', 'postgresql://', 1)


def connect():
    global _schema_ready
    db = psycopg.connect(dsn(), row_factory=dict_row, connect_timeout=5)
    if not _schema_ready:
        with _schema_lock:
            if not _schema_ready:
                with db.transaction():
                    for statement in _DDL:
                        db.execute(statement)
                _schema_ready = True
    return db


_DDL = [
    '''CREATE TABLE IF NOT EXISTS zz_users (
        id text PRIMARY KEY, email text NOT NULL UNIQUE, name text NOT NULL,
        password_hash text NOT NULL, legacy_owner boolean NOT NULL DEFAULT false,
        created_at bigint NOT NULL, username text UNIQUE, role text NOT NULL DEFAULT 'user')''',
    '''CREATE TABLE IF NOT EXISTS zz_login_sessions (
        token_hash text PRIMARY KEY, user_id text NOT NULL REFERENCES zz_users(id) ON DELETE CASCADE,
        expires_at bigint NOT NULL)''',
    '''CREATE TABLE IF NOT EXISTS zz_login_attempts (
        email text PRIMARY KEY, failures integer NOT NULL, first_failed_at bigint NOT NULL)''',
    '''CREATE TABLE IF NOT EXISTS zz_workspace_state (
        owner_id text PRIMARY KEY REFERENCES zz_users(id) ON DELETE CASCADE,
        active_space text, active_session text)''',
    '''CREATE TABLE IF NOT EXISTS zz_spaces (
        owner_id text NOT NULL REFERENCES zz_users(id) ON DELETE CASCADE,
        id text NOT NULL, name text NOT NULL, position integer NOT NULL,
        folders jsonb NOT NULL DEFAULT '[]'::jsonb,
        PRIMARY KEY(owner_id,id))''',
    '''CREATE TABLE IF NOT EXISTS zz_sessions (
        owner_id text NOT NULL, id text NOT NULL, space_id text NOT NULL,
        title text NOT NULL, position integer NOT NULL, pinned boolean NOT NULL DEFAULT false,
        archived boolean NOT NULL DEFAULT false, report jsonb,
        excluded_materials jsonb NOT NULL DEFAULT '[]'::jsonb,
        chat_summary text NOT NULL DEFAULT '', summary_through integer NOT NULL DEFAULT 0,
        PRIMARY KEY(owner_id,id),
        FOREIGN KEY(owner_id,space_id) REFERENCES zz_spaces(owner_id,id) ON DELETE CASCADE)''',
    '''CREATE TABLE IF NOT EXISTS zz_field_discussions (
        owner_id text NOT NULL, space_id text NOT NULL, id text NOT NULL,
        topic text NOT NULL, status text NOT NULL, result jsonb NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY(owner_id,space_id,id),
        FOREIGN KEY(owner_id,space_id) REFERENCES zz_spaces(owner_id,id) ON DELETE CASCADE)''',
    '''CREATE TABLE IF NOT EXISTS zz_field_landscapes (
        owner_id text NOT NULL, space_id text NOT NULL, id text NOT NULL,
        topic text NOT NULL, status text NOT NULL, result jsonb NOT NULL DEFAULT '{}'::jsonb,
        error text NOT NULL DEFAULT '', created_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY(owner_id,space_id,id),
        FOREIGN KEY(owner_id,space_id) REFERENCES zz_spaces(owner_id,id) ON DELETE CASCADE)''',
    '''ALTER TABLE zz_field_landscapes ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now()''',
    '''CREATE TABLE IF NOT EXISTS zz_field_paper_cards (
        owner_id text NOT NULL REFERENCES zz_users(id) ON DELETE CASCADE,
        fingerprint text NOT NULL, card jsonb NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(owner_id,fingerprint))''',
    '''CREATE TABLE IF NOT EXISTS zz_field_embedding_cache (
        fingerprint text PRIMARY KEY, embedding real[] NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now())''',
    '''CREATE TABLE IF NOT EXISTS zz_messages (
        owner_id text NOT NULL, session_id text NOT NULL, position integer NOT NULL,
        body jsonb NOT NULL, PRIMARY KEY(owner_id,session_id,position),
        FOREIGN KEY(owner_id,session_id) REFERENCES zz_sessions(owner_id,id) ON DELETE CASCADE)''',
    '''CREATE TABLE IF NOT EXISTS zz_files (
        owner_id text NOT NULL, id text NOT NULL, space_id text NOT NULL,
        name text NOT NULL, folder text NOT NULL, data bytea NOT NULL,
        position integer NOT NULL, PRIMARY KEY(owner_id,id),
        FOREIGN KEY(owner_id,space_id) REFERENCES zz_spaces(owner_id,id) ON DELETE CASCADE)''',
    '''CREATE TABLE IF NOT EXISTS zz_memories (
        id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
        owner_id text NOT NULL REFERENCES zz_users(id) ON DELETE CASCADE,
        space_id text NOT NULL, kind text NOT NULL, text text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now())''',
    '''CREATE TABLE IF NOT EXISTS zz_indexed_docs (
        owner_id text NOT NULL, space_id text NOT NULL, session_id text NOT NULL,
        paper_id text NOT NULL, digest text NOT NULL,
        PRIMARY KEY(owner_id,space_id,session_id,paper_id))''',
    '''CREATE TABLE IF NOT EXISTS zz_chunks (
        id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
        owner_id text NOT NULL, space_id text NOT NULL, session_id text NOT NULL,
        paper_id text NOT NULL, content text NOT NULL, title text NOT NULL,
        page text NOT NULL, section text NOT NULL, source_url text NOT NULL)''',
    '''CREATE INDEX IF NOT EXISTS zz_chunks_lookup ON zz_chunks(owner_id,space_id,session_id,paper_id)''',
    '''CREATE TABLE IF NOT EXISTS zz_vectors (
        chunk_id bigint PRIMARY KEY REFERENCES zz_chunks(id) ON DELETE CASCADE,
        value jsonb NOT NULL, model text NOT NULL)''',
    '''CREATE TABLE IF NOT EXISTS zz_research_jobs (
        owner_id text NOT NULL, id text NOT NULL, space_id text NOT NULL, session_id text NOT NULL,
        question text NOT NULL, status text NOT NULL, stage text NOT NULL DEFAULT '',
        plan jsonb NOT NULL DEFAULT '{}'::jsonb, findings jsonb NOT NULL DEFAULT '{}'::jsonb,
        result jsonb, revision integer NOT NULL DEFAULT 0, error text NOT NULL DEFAULT '',
        created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY(owner_id,id),
        FOREIGN KEY(owner_id,session_id) REFERENCES zz_sessions(owner_id,id) ON DELETE CASCADE)''',
    '''CREATE INDEX IF NOT EXISTS zz_research_jobs_session
        ON zz_research_jobs(owner_id,space_id,session_id,created_at DESC)''',
    '''CREATE TABLE IF NOT EXISTS zz_learning (
        owner_id text NOT NULL, space_id text NOT NULL, enabled boolean NOT NULL DEFAULT false,
        turns integer NOT NULL DEFAULT 0, last_active timestamptz NOT NULL DEFAULT now(),
        last_curated timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(owner_id,space_id),
        FOREIGN KEY(owner_id,space_id) REFERENCES zz_spaces(owner_id,id) ON DELETE CASCADE)''',
    '''ALTER TABLE zz_sessions ADD COLUMN IF NOT EXISTS memory_snapshot jsonb''',
    '''CREATE INDEX IF NOT EXISTS zz_memories_space ON zz_memories(owner_id,space_id,id DESC)''',
    '''CREATE TABLE IF NOT EXISTS zz_pdf_analysis (
        owner_id text NOT NULL, session_id text NOT NULL, space_id text NOT NULL,
        id text NOT NULL, worker text NOT NULL, status text NOT NULL, papers jsonb NOT NULL,
        PRIMARY KEY(owner_id,session_id),
        FOREIGN KEY(owner_id,session_id) REFERENCES zz_sessions(owner_id,id) ON DELETE CASCADE)''',
    '''CREATE TABLE IF NOT EXISTS zz_lessons (
        id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
        owner_id text NOT NULL, space_id text NOT NULL, kind text NOT NULL, body text NOT NULL,
        state text NOT NULL DEFAULT 'pending', last_used timestamptz NOT NULL DEFAULT now(),
        UNIQUE(owner_id,space_id,kind,body),
        FOREIGN KEY(owner_id,space_id) REFERENCES zz_spaces(owner_id,id) ON DELETE CASCADE)''',
    '''CREATE TABLE IF NOT EXISTS zz_goals (
        owner_id text NOT NULL, session_id text NOT NULL, run_id text NOT NULL,
        objective text NOT NULL, state text NOT NULL, turns integer NOT NULL DEFAULT 0,
        reason text NOT NULL DEFAULT '', updated_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY(owner_id,session_id),
        FOREIGN KEY(owner_id,session_id) REFERENCES zz_sessions(owner_id,id) ON DELETE CASCADE)''',
]


def owner_for_root(db, root):
    root = Path(root)
    if root.parent.name == 'users' and root.parent.parent.name == 'data':
        return root.name
    row = db.execute('SELECT id FROM zz_users WHERE legacy_owner=true ORDER BY created_at,id LIMIT 1').fetchone()
    if not row:
        raise ValueError('旧研究空间尚未关联管理员账户，请先运行迁移。')
    return row['id']


def _public(row):
    return {'id': row['id'], 'email': row['email'], 'name': row['name'],
            'legacyOwner': bool(row['legacy_owner']), 'username': row['username'] or '',
            'role': row['role']}


def register(name, email, password):
    import re
    from src.shared.auth import _password_hash
    if not isinstance(name, str) or not isinstance(email, str):
        raise ValueError('请填写昵称和邮箱。')
    name, email = name.strip(), email.strip().lower()
    if not 1 <= len(name) <= 80 or not re.fullmatch(r'[^\s@]{1,100}@[^\s@.]{1,100}(?:\.[^\s@.]{2,30})+', email):
        raise ValueError('昵称或邮箱无效。')
    if not isinstance(password, str) or not 12 <= len(password) <= 128:
        raise ValueError('密码需为 12—128 个字符。')
    with connect() as db:
        first = not db.execute('SELECT 1 FROM zz_users LIMIT 1').fetchone()
        user_id = uuid.uuid4().hex
        try:
            row = db.execute('''INSERT INTO zz_users(id,email,name,password_hash,legacy_owner,created_at)
                VALUES(%s,%s,%s,%s,%s,%s) RETURNING *''',
                (user_id,email,name,_password_hash(password),first,int(time.time()))).fetchone()
        except UniqueViolation as exc:
            raise ValueError('该邮箱已注册。') from exc
        return _public(row)


def login(identifier, password):
    from src.shared.auth import _password_matches, SESSION_SECONDS
    identifier = str(identifier).strip()
    email = identifier.lower()
    if not isinstance(password, str) or len(password) > 128:
        raise ValueError('邮箱或密码错误。')
    with connect() as db:
        now = int(time.time())
        attempts = db.execute('SELECT * FROM zz_login_attempts WHERE email=%s', (email,)).fetchone()
        if attempts and attempts['failures'] >= 5 and now - attempts['first_failed_at'] < 900:
            raise ValueError('登录尝试过多，请 15 分钟后重试。')
        user = db.execute('SELECT * FROM zz_users WHERE email=%s OR username=%s', (email,identifier)).fetchone()
        if not user or not _password_matches(password,user['password_hash']):
            failures = 1 if not attempts or now - attempts['first_failed_at'] >= 900 else attempts['failures'] + 1
            first_at = now if failures == 1 else attempts['first_failed_at']
            db.execute('''INSERT INTO zz_login_attempts VALUES(%s,%s,%s)
                ON CONFLICT(email) DO UPDATE SET failures=EXCLUDED.failures,first_failed_at=EXCLUDED.first_failed_at''',
                (email,failures,first_at))
            db.commit()
            raise ValueError('邮箱或密码错误。')
        db.execute('DELETE FROM zz_login_attempts WHERE email=%s', (email,))
        token = secrets.token_urlsafe(32)
        db.execute('INSERT INTO zz_login_sessions VALUES(%s,%s,%s)',
                   (hashlib.sha256(token.encode()).hexdigest(),user['id'],now+SESSION_SECONDS))
        return _public(user), token


def provision_admin(username, password):
    import re
    from src.shared.auth import _password_hash
    if not isinstance(username,str) or not re.fullmatch(r'[A-Za-z0-9_]{1,32}',username):
        raise ValueError('管理员用户名无效。')
    if not isinstance(password,str) or not 1 <= len(password) <= 128:
        raise ValueError('管理员密码无效。')
    with connect() as db:
        user = db.execute('SELECT * FROM zz_users WHERE username=%s', (username,)).fetchone()
        if user:
            db.execute('UPDATE zz_users SET role=%s,password_hash=%s WHERE id=%s',
                       ('admin',_password_hash(password),user['id']))
            db.execute('DELETE FROM zz_login_sessions WHERE user_id=%s', (user['id'],))
            user_id = user['id']
        else:
            user_id = uuid.uuid4().hex
            first = not db.execute('SELECT 1 FROM zz_users LIMIT 1').fetchone()
            db.execute('''INSERT INTO zz_users(id,email,name,password_hash,legacy_owner,created_at,username,role)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s)''',
                (user_id,f'admin-{user_id}@local.invalid','管理员',_password_hash(password),first,int(time.time()),username,'admin'))
        return _public(db.execute('SELECT * FROM zz_users WHERE id=%s', (user_id,)).fetchone())


def list_users():
    with connect() as db:
        return [_public(row) for row in db.execute('SELECT * FROM zz_users ORDER BY created_at,id')]


def user_from_cookie(cookie_header):
    from src.shared.auth import COOKIE_NAME
    try:
        cookies = SimpleCookie(); cookies.load(cookie_header or '')
        token = cookies[COOKIE_NAME].value
    except (KeyError, ValueError):
        return None
    if not 20 <= len(token) <= 128:
        return None
    with connect() as db:
        user = db.execute('''SELECT u.* FROM zz_login_sessions s JOIN zz_users u ON u.id=s.user_id
            WHERE s.token_hash=%s AND s.expires_at>%s''',
            (hashlib.sha256(token.encode()).hexdigest(),int(time.time()))).fetchone()
        return _public(user) if user else None


def logout(cookie_header):
    from src.shared.auth import COOKIE_NAME
    try:
        cookies = SimpleCookie(); cookies.load(cookie_header or '')
        token = cookies[COOKIE_NAME].value
    except (KeyError,ValueError):
        return
    with connect() as db:
        db.execute('DELETE FROM zz_login_sessions WHERE token_hash=%s',
                   (hashlib.sha256(token.encode()).hexdigest(),))


def _empty_state():
    return {'spaces': [], 'activeSpace': None, 'activeSession': None}


def load_state(db, owner):
    state = _empty_state()
    current = db.execute('SELECT active_space,active_session FROM zz_workspace_state WHERE owner_id=%s', (owner,)).fetchone()
    if current:
        state['activeSpace'],state['activeSession'] = current['active_space'],current['active_session']
    for row in db.execute('SELECT * FROM zz_spaces WHERE owner_id=%s ORDER BY position', (owner,)):
        state['spaces'].append({'id':row['id'],'name':row['name'],'folders':row['folders'],
                                'files':[],'sessions':[]})
    spaces = {space['id']:space for space in state['spaces']}
    sessions = {}
    for row in db.execute('SELECT * FROM zz_sessions WHERE owner_id=%s ORDER BY space_id,position', (owner,)):
        session = {'id':row['id'],'title':row['title'],'messages':[], 'report':row['report'],
                   'pinned':row['pinned'],'archived':row['archived'],
                   'excludedMaterials':row['excluded_materials'],
                   'chatSummary':row['chat_summary'],'summaryThrough':row['summary_through']}
        spaces[row['space_id']]['sessions'].append(session)
        sessions[row['id']] = session
    for row in db.execute('SELECT * FROM zz_messages WHERE owner_id=%s ORDER BY session_id,position', (owner,)):
        sessions[row['session_id']]['messages'].append(row['body'])
    for row in db.execute('SELECT * FROM zz_files WHERE owner_id=%s ORDER BY space_id,position', (owner,)):
        spaces[row['space_id']]['files'].append({'id':row['id'],'name':row['name'],'folder':row['folder'],
            'size':len(row['data']),'data':base64.b64encode(row['data']).decode()})
    return state


def save_state(db, owner, state):
    """Write normalized rows under the owner's workspace lock."""
    db.execute('''INSERT INTO zz_workspace_state(owner_id,active_space,active_session)
        VALUES(%s,%s,%s) ON CONFLICT(owner_id) DO UPDATE SET
        active_space=EXCLUDED.active_space,active_session=EXCLUDED.active_session''',
        (owner,state['activeSpace'],state['activeSession']))
    existing_spaces = {r['id'] for r in db.execute('SELECT id FROM zz_spaces WHERE owner_id=%s',(owner,))}
    current_spaces = {s['id'] for s in state['spaces']}
    for old in existing_spaces-current_spaces:
        db.execute('DELETE FROM zz_spaces WHERE owner_id=%s AND id=%s',(owner,old))
    for position,space in enumerate(state['spaces']):
        db.execute('''INSERT INTO zz_spaces(owner_id,id,name,position,folders) VALUES(%s,%s,%s,%s,%s)
            ON CONFLICT(owner_id,id) DO UPDATE SET name=EXCLUDED.name,position=EXCLUDED.position,folders=EXCLUDED.folders''',
            (owner,space['id'],space['name'],position,Jsonb(space.get('folders',[]))))
        existing_sessions = {r['id'] for r in db.execute('SELECT id FROM zz_sessions WHERE owner_id=%s AND space_id=%s',(owner,space['id']))}
        current_sessions = {s['id'] for s in space['sessions']}
        for old in existing_sessions-current_sessions:
            db.execute('DELETE FROM zz_sessions WHERE owner_id=%s AND id=%s',(owner,old))
        for index,session in enumerate(space['sessions']):
            old = db.execute('SELECT * FROM zz_sessions WHERE owner_id=%s AND id=%s',(owner,session['id'])).fetchone()
            report = session.get('report')
            excluded = session.get('excludedMaterials',[])
            if not old or any((old['title']!=session['title'],old['position']!=index,
                old['pinned']!=bool(session.get('pinned')),old['archived']!=bool(session.get('archived')),
                old['report']!=report,old['excluded_materials']!=excluded,
                old['chat_summary']!=session.get('chatSummary',''),
                old['summary_through']!=session.get('summaryThrough',0))):
                db.execute('''INSERT INTO zz_sessions(owner_id,id,space_id,title,position,pinned,archived,report,excluded_materials,chat_summary,summary_through)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(owner_id,id) DO UPDATE SET
                    title=EXCLUDED.title,position=EXCLUDED.position,pinned=EXCLUDED.pinned,
                    archived=EXCLUDED.archived,report=EXCLUDED.report,excluded_materials=EXCLUDED.excluded_materials,
                    chat_summary=EXCLUDED.chat_summary,summary_through=EXCLUDED.summary_through''',
                    (owner,session['id'],space['id'],session['title'],index,bool(session.get('pinned')),
                    bool(session.get('archived')),Jsonb(report),Jsonb(excluded),
                    session.get('chatSummary',''),session.get('summaryThrough',0)))
            old_messages = [r['body'] for r in db.execute('SELECT body FROM zz_messages WHERE owner_id=%s AND session_id=%s ORDER BY position',(owner,session['id']))]
            if old_messages != session.get('messages',[]):
                db.execute('DELETE FROM zz_messages WHERE owner_id=%s AND session_id=%s',(owner,session['id']))
                for n,message in enumerate(session.get('messages',[])):
                    db.execute('INSERT INTO zz_messages VALUES(%s,%s,%s,%s)',(owner,session['id'],n,Jsonb(message)))
        existing_files = {r['id'] for r in db.execute('SELECT id FROM zz_files WHERE owner_id=%s AND space_id=%s',(owner,space['id']))}
        current_files = {f['id'] for f in space['files']}
        for old in existing_files-current_files:
            db.execute('DELETE FROM zz_files WHERE owner_id=%s AND id=%s',(owner,old))
        for index,file in enumerate(space['files']):
            if file['id'] not in existing_files:
                db.execute('INSERT INTO zz_files VALUES(%s,%s,%s,%s,%s,%s,%s)',
                    (owner,file['id'],space['id'],file['name'],file['folder'],base64.b64decode(file['data']),index))


def _lock_workspace(db, owner):
    db.execute('INSERT INTO zz_workspace_state(owner_id) VALUES(%s) ON CONFLICT DO NOTHING',(owner,))
    db.execute('SELECT owner_id FROM zz_workspace_state WHERE owner_id=%s FOR UPDATE',(owner,)).fetchone()


def _remove_report_paper(session, *, file_id=None, paper_id=None, name=None):
    report = session.get('report')
    if not report:
        return
    documents = report.get('documents', [])
    remaining = [
        doc for doc in documents
        if not (file_id and doc.get('workspaceFileId') == file_id)
        and not (paper_id and doc.get('id') == paper_id)
        and not (name and doc.get('id') == f'upload:{name}')
    ]
    if len(remaining) == len(documents):
        return
    if not remaining:
        session['report'] = None
        return
    from src.feature_02_literature_analysis.feature_02_02_paper_analysis.zhizhi_research import build_report
    session['report'] = {**report, **build_report(remaining, report.get('query') or '')}


def _apply_action(state, body):
    action = body.get('action')
    space = next((s for s in state['spaces'] if s['id'] == body.get('spaceId',state['activeSpace'])),None)
    if action == 'createSpace':
        name = str(body.get('name','')).strip()[:100]
        if not name: raise ValueError('请输入研究空间名称')
        space = {'id':uuid.uuid4().hex,'name':name,'files':[],'sessions':[]}
        state['spaces'].append(space)
        state['activeSpace'],state['activeSession'] = space['id'],None
    elif action == 'selectSpace':
        if not space: raise ValueError('研究空间不存在')
        state['activeSpace'] = space['id']
        available = [s for s in space['sessions'] if not s.get('archived')]
        state['activeSession'] = available[0]['id'] if available else None
    elif action == 'createSession':
        if not space: raise ValueError('请先创建研究空间')
        session = {'id':uuid.uuid4().hex,'title':str(body.get('title') or '新建研究对话')[:100],
                   'messages':[],'report':None,'pinned':False,'archived':False}
        space['sessions'].append(session)
        state['activeSession'] = session['id']
    elif action in ('selectSession','saveSession','removeSessionMaterial','renameSession','pinSession','archiveSession','unarchiveSession','deleteSession'):
        session = next((s for s in (space or {}).get('sessions',[]) if s['id']==body.get('sessionId')),None)
        if not session: raise ValueError('会话不存在')
        if action == 'selectSession':
            if session.get('archived'): raise ValueError('请先恢复归档会话')
            state['activeSession'] = session['id']
        elif action == 'saveSession':
            for key in ('title','messages','report','excludedMaterials'):
                if key in body: session[key] = body[key]
        elif action == 'removeSessionMaterial':
            name, paper_id = body.get('name'), body.get('paperId')
            if not isinstance(name, str) or not name.strip() or len(name) > 500:
                raise ValueError('论文材料名称无效。')
            if paper_id is not None and not isinstance(paper_id, str):
                raise ValueError('论文编号无效。')
            excluded = session.setdefault('excludedMaterials', [])
            if name not in excluded:
                excluded.append(name)
            source = next((item for item in space['files'] if item['name'] == name
                           and item['folder'] == '原始资料'), None) if paper_id is None else None
            _remove_report_paper(session, file_id=source['id'] if source else None, paper_id=paper_id,
                                 name=name if paper_id is None else None)
        elif action == 'renameSession':
            title = str(body.get('title') or '').strip()[:100]
            if not title: raise ValueError('会话名称不能为空')
            session['title'] = title
        elif action == 'pinSession':
            if session.get('archived') or not isinstance(body.get('pinned'),bool):
                raise ValueError('置顶操作无效')
            session['pinned'] = body['pinned']
        elif action == 'archiveSession':
            session['archived'],session['pinned'] = True,False
        elif action == 'unarchiveSession':
            session['archived'] = False
            state['activeSession'] = session['id']
        else:
            space['sessions'].remove(session)
        if action in ('archiveSession','deleteSession') and state['activeSession']==session['id']:
            available = [s for s in space['sessions'] if not s.get('archived')]
            if not available:
                replacement = {'id':uuid.uuid4().hex,'title':'新建研究对话','messages':[],
                               'report':None,'pinned':False,'archived':False}
                space['sessions'].append(replacement)
                available = [replacement]
            state['activeSession'] = available[-1]['id']
    elif action == 'addFile':
        if not space: raise ValueError('请先创建研究空间')
        name = str(body.get('name','')).replace('\\','/').split('/')[-1][:200]
        data = base64.b64decode(body.get('data',''),validate=True)
        if not name or len(data)>15*1024*1024: raise ValueError('文件名为空或文件超过15MB')
        folder = str(body.get('folder') or '原始资料')[:100]
        file = {'id':uuid.uuid4().hex,'name':name,'folder':folder,
                'data':base64.b64encode(data).decode(),'size':len(data)}
        space['files'] = [f for f in space['files'] if (f['folder'],f['name'])!=(folder,name)]+[file]
    elif action == 'deleteFile':
        if not space: raise ValueError('研究空间不存在')
        target = next((f for f in space['files'] if f['id']==body.get('fileId')),None)
        if not target: raise ValueError('文件不存在')
        space['files'].remove(target)
        if target['folder']=='原始资料':
            for session in space['sessions']:
                _remove_report_paper(session, file_id=target['id'], name=target['name'])
    elif action == 'createFolder':
        if not space: raise ValueError('请先创建研究空间')
        name = str(body.get('name','')).strip()[:100]
        if not name: raise ValueError('文件夹名称不能为空')
        space.setdefault('folders',[])
        if name not in space['folders']: space['folders'].append(name)
    else:
        raise ValueError('不支持的操作')


def handle(handler, root):
    parsed = urlparse(handler.path)
    if not parsed.path.startswith('/api/workspace'): return False
    try:
        with connect() as db:
            owner = owner_for_root(db,root)
            if handler.command != 'GET': _lock_workspace(db,owner)
            state = load_state(db,owner)
            if handler.command == 'GET' and parsed.path == '/api/workspace/file':
                fid = parse_qs(parsed.query).get('id',[''])[0]
                file = next((f for s in state['spaces'] for f in s['files'] if f['id']==fid),None)
                if not file: raise ValueError('文件不存在')
                payload = base64.b64decode(file['data'])
                handler.send_response(200)
                handler.send_header('Content-Type','application/octet-stream')
                handler.send_header('Content-Disposition',"attachment; filename*=UTF-8''"+quote(file['name']))
                handler.send_header('Content-Length',str(len(payload)))
                handler.end_headers(); handler.wfile.write(payload)
                return True
            if handler.command != 'GET':
                length = int(handler.headers.get('Content-Length','0'))
                if not 0 < length <= 24*1024*1024: raise ValueError('请求大小超限（单文件最大15MB）')
                body = json.loads(handler.rfile.read(length))
                if not isinstance(body,dict): raise ValueError('请求格式无效')
                _apply_action(state,body)
                save_state(db,owner,state)
                db.commit()
            handler.send_json(200,state)
    except (ValueError,TypeError,KeyError,json.JSONDecodeError) as exc:
        handler.send_json(400,{'error':str(exc)})
    return True


def chat_context(root,space_id,session_id):
    with connect() as db:
        owner = owner_for_root(db,root)
        row = db.execute('''SELECT s.id AS space_id,s.name,s.folders,t.* FROM zz_sessions t
            JOIN zz_spaces s ON s.owner_id=t.owner_id AND s.id=t.space_id
            WHERE t.owner_id=%s AND t.space_id=%s AND t.id=%s''',
            (owner,space_id,session_id)).fetchone()
        if not row: raise ValueError('研究会话不存在，请刷新页面后重试。')
        messages = [r['body'] for r in db.execute('''SELECT body FROM zz_messages
            WHERE owner_id=%s AND session_id=%s ORDER BY position''',(owner,session_id))]
        return ({'id':space_id,'name':row['name'],'folders':row['folders']},
                {'id':session_id,'title':row['title'],'report':row['report'],'messages':messages,
                 'chatSummary':row['chat_summary'],'summaryThrough':row['summary_through'],
                 'pinned':row['pinned'],'archived':row['archived']})


def append_chat(root,space_id,session_id,question,answer,summary=None,through=None,citations=None,
                agent='zhizhi-chat',decision=None,secondary_analysis=None,secondary_paper_id=None,
                job_id=None,task_stage=None,goal_run=None):
    with connect() as db:
        owner = owner_for_root(db,root)
        _lock_workspace(db,owner)
        row = db.execute('''SELECT report FROM zz_sessions WHERE owner_id=%s AND space_id=%s AND id=%s''',
                         (owner,space_id,session_id)).fetchone()
        if not row: raise ValueError('研究会话不存在，请刷新页面后重试。')
        if goal_run:
            updated = db.execute("""UPDATE zz_goals SET turns=turns+1,updated_at=now()
                WHERE owner_id=%s AND session_id=%s AND run_id=%s AND state='running'""",
                (owner,session_id,goal_run))
            if not updated.rowcount:
                return None
        if job_id:
            prior = db.execute('''SELECT position FROM zz_messages
                WHERE owner_id=%s AND session_id=%s AND body->>'jobId'=%s LIMIT 1''',
                (owner,session_id,job_id)).fetchone()
            if prior:
                return prior['position'] + 1
        count = db.execute('SELECT COALESCE(MAX(position)+1,0) AS n FROM zz_messages WHERE owner_id=%s AND session_id=%s',
                           (owner,session_id)).fetchone()['n']
        stored = [{k:item.get(k) for k in ('paperId','title','sourceUrl','page','section','chunkId')}
                  for item in (citations or []) if isinstance(item,dict)]
        db.execute('INSERT INTO zz_messages VALUES(%s,%s,%s,%s)',
                   (owner,session_id,count,Jsonb({'role':'user','text':question,
                                                  **({'goalRun': goal_run} if goal_run else {}),
                                                  'taskStage':'planning' if task_stage else None})))
        db.execute('INSERT INTO zz_messages VALUES(%s,%s,%s,%s)',
                   (owner,session_id,count+1,Jsonb({'role':'assistant','text':answer,'citations':stored,
                                                     **({'goalRun': goal_run} if goal_run else {}),
                                                     'agent':agent,'decision':decision or {},
                                                     'jobId':job_id,'taskStage':task_stage})))
        report = row['report']
        if secondary_analysis and secondary_paper_id:
            paper = next((p for p in (report or {}).get('documents',[]) if p.get('id')==secondary_paper_id),None)
            if paper is not None:
                paper.setdefault('secondaryAnalyses',[]).append(secondary_analysis)
                paper['secondaryAnalyses'] = paper['secondaryAnalyses'][-5:]
        db.execute('''UPDATE zz_sessions SET report=%s,
            chat_summary=COALESCE(%s,chat_summary),summary_through=COALESCE(%s,summary_through)
            WHERE owner_id=%s AND id=%s''',
            (Jsonb(report),summary,through,owner,session_id))
        return count+2


def add_memory(db, owner, space, kind, text):
    group = MEMORY_GROUPS.get(kind)
    if not group or not 1 <= len(text) <= 500 or not memory_text_allowed(text):
        raise ValueError('记忆内容或类型无效。')
    exists = db.execute('SELECT id FROM zz_spaces WHERE owner_id=%s AND id=%s FOR NO KEY UPDATE',
                        (owner, space)).fetchone()
    if not exists:
        raise ValueError('研究空间不存在。')
    rows = db.execute('SELECT kind,text FROM zz_memories WHERE owner_id=%s AND space_id=%s',
                      (owner, space)).fetchall()
    if any(row['kind'] == kind and row['text'] == text for row in rows):
        return
    if sum(len(row['text']) for row in rows if MEMORY_GROUPS.get(row['kind']) == group) + len(text) > MEMORY_LIMITS[group]:
        raise ValueError('这类记忆已达到容量上限，请先删除不再需要的条目。')
    db.execute('INSERT INTO zz_memories(owner_id,space_id,kind,text) VALUES(%s,%s,%s,%s)',
               (owner, space, kind, text))


def frozen_memories(root, space, session):
    with connect() as db:
        owner = owner_for_root(db, root)
        saved = db.execute("""SELECT memory_snapshot FROM zz_sessions
            WHERE owner_id=%s AND space_id=%s AND id=%s FOR NO KEY UPDATE""",
            (owner, space, session)).fetchone()
        if not saved:
            return []
        ids = saved['memory_snapshot']
        if ids is None:
            rows = db.execute("""SELECT id,kind,text FROM zz_memories WHERE owner_id=%s AND space_id=%s
                ORDER BY id DESC""", (owner, space)).fetchall()
            selected = bounded_memories(rows)
            db.execute('UPDATE zz_sessions SET memory_snapshot=%s WHERE owner_id=%s AND id=%s',
                       (Jsonb([r['id'] for r in selected]), owner, session))
            return selected
        rows = db.execute("""SELECT id,kind,text FROM zz_memories WHERE owner_id=%s AND space_id=%s
            AND id=ANY(%s::bigint[]) ORDER BY id DESC""", (owner, space, ids)).fetchall()
        # A deleted entry becomes unavailable to old sessions immediately.
        return bounded_memories(rows)


def search_history(root, space, query):
    query = query.strip()
    if not 1 <= len(query) <= 120:
        raise ValueError('请输入 1–120 字的会话搜索关键词。')
    with connect() as db:
        owner = owner_for_root(db, root)
        return db.execute("""SELECT s.id AS session_id,s.title,m.position,
                m.body->>'role' AS role,
                substring(m.body->>'text' FROM greatest(hit.at-100,1) FOR 300) AS excerpt
            FROM zz_messages m JOIN zz_sessions s ON m.owner_id=s.owner_id AND m.session_id=s.id
            CROSS JOIN LATERAL (SELECT strpos(lower(m.body->>'text'),lower(%s)) AS at) hit
            WHERE s.owner_id=%s AND s.space_id=%s AND m.body->>'role' IN ('user','assistant')
                AND COALESCE(m.body->>'agent','') <> 'zhizhi-history'
                AND hit.at > 0
            ORDER BY s.position,m.position DESC LIMIT 8""", (query, owner, space)).fetchall()


def memories(root,space_id,action='list',text='',kind='goal',memory_id=0):
    with connect() as db:
        owner = owner_for_root(db,root)
        if action == 'add':
            add_memory(db, owner, space_id, kind, str(text).strip())
        elif action == 'delete':
            db.execute('DELETE FROM zz_memories WHERE id=%s AND owner_id=%s AND space_id=%s',
                       (int(memory_id),owner,space_id))
        elif action != 'list':
            raise ValueError('不支持的记忆操作。')
        return [{'id':r['id'],'kind':r['kind'],'text':r['text']} for r in db.execute('''
            SELECT id,kind,text FROM zz_memories WHERE owner_id=%s AND space_id=%s
            ORDER BY id DESC LIMIT 50''',(owner,space_id))]


def _remove_index(db,owner,space_id,session_id,paper_id):
    db.execute('''DELETE FROM zz_chunks WHERE owner_id=%s AND space_id=%s
        AND session_id=%s AND paper_id=%s''',(owner,space_id,session_id,paper_id))
    db.execute('''DELETE FROM zz_indexed_docs WHERE owner_id=%s AND space_id=%s
        AND session_id=%s AND paper_id=%s''',(owner,space_id,session_id,paper_id))


def sync(root,space_id,session_id,papers):
    from src.feature_02_literature_analysis.feature_02_01_chat.zhizhi_knowledge import _chunks
    with connect() as db:
        owner = owner_for_root(db,root)
        active = {str(p.get('id')) for p in papers}
        old = db.execute('''SELECT paper_id,digest FROM zz_indexed_docs
            WHERE owner_id=%s AND space_id=%s AND session_id=%s''',(owner,space_id,session_id)).fetchall()
        prior = {r['paper_id']:r['digest'] for r in old}
        for paper_id in prior.keys()-active:
            _remove_index(db,owner,space_id,session_id,paper_id)
        for paper in papers:
            paper_id = str(paper.get('id') or '')
            rows = _chunks(paper,root)
            digest = hashlib.sha256(json.dumps(rows,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
            if prior.get(paper_id)==digest: continue
            _remove_index(db,owner,space_id,session_id,paper_id)
            for row in rows:
                db.execute('''INSERT INTO zz_chunks(owner_id,space_id,session_id,paper_id,content,title,page,section,source_url)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                    (owner,space_id,session_id,paper_id,row['content'],row['title'],str(row['page'] or ''),
                     str(row['section'] or ''),row['sourceUrl']))
            db.execute('INSERT INTO zz_indexed_docs VALUES(%s,%s,%s,%s,%s)',
                       (owner,space_id,session_id,paper_id,digest))


def search(root,space_id,session_id,question,paper_id=''):
    from src.feature_02_literature_analysis.feature_02_02_paper_analysis.figure_matcher import MULTIMODAL_ENDPOINT, _embed
    with connect() as db:
        owner = owner_for_root(db,root)
        query = '''SELECT c.id,c.content,c.title,c.paper_id,c.page,c.section,c.source_url,
            v.value AS vector,v.model AS vector_model FROM zz_chunks c LEFT JOIN zz_vectors v ON v.chunk_id=c.id
            WHERE c.owner_id=%s AND c.space_id=%s AND c.session_id=%s'''
        args = [owner,space_id,session_id]
        if paper_id:
            query += ' AND c.paper_id=%s'; args.append(paper_id)
        rows = db.execute(query,args).fetchall()
        if not rows: return [],'none'
        terms = re.findall(r'[a-zA-Z0-9]{2,}|[\u4e00-\u9fff]{2,}',question.lower())
        lexical = []
        for row in rows:
            haystack = (row['content']+' '+row['title']+' '+row['section']).lower()
            score = sum(1+(1 if term in row['title'].lower() else 0) for term in terms if term in haystack)
            if score: lexical.append((score,row))
        lexical.sort(key=lambda item:item[0],reverse=True)
        ranks = {row['id']:1/(60+n) for n,(_,row) in enumerate(lexical[:30],1)}
        mode = 'keyword'
        key = os.getenv('EMBEDDING_API_KEY')
        model = os.getenv('EMBEDDING_MODEL','qwen3-vl-embedding')
        endpoint = os.getenv('EMBEDDING_BASE_URL',MULTIMODAL_ENDPOINT)
        if key:
            missing = [r for r in rows if r['vector'] is None or r['vector_model']!=model][:60]
            try:
                for start in range(0,len(missing),20):
                    batch = missing[start:start+20]
                    vectors = _embed([{'text':r['content'][:1200]} for r in batch],key=key,endpoint=endpoint,model=model)
                    for row,vector in zip(batch,vectors):
                        db.execute('''INSERT INTO zz_vectors(chunk_id,value,model) VALUES(%s,%s,%s)
                            ON CONFLICT(chunk_id) DO UPDATE SET value=EXCLUDED.value,model=EXCLUDED.model''',
                            (row['id'],Jsonb(vector),model))
                        row['vector'],row['vector_model'] = vector,model
                vector = _embed([{'text':question[:1200]}],key=key,endpoint=endpoint,model=model)[0]
                norm = math.sqrt(sum(x*x for x in vector)) or 1
                dense = []
                for row in rows:
                    other = row['vector']
                    if other and row['vector_model']==model and len(other)==len(vector):
                        similarity = sum(a*b for a,b in zip(vector,other))/(norm*(math.sqrt(sum(x*x for x in other)) or 1))
                        dense.append((similarity,row))
                dense.sort(key=lambda item:item[0],reverse=True)
                for n,(similarity,row) in enumerate(dense[:30],1):
                    if similarity>=0.25: ranks[row['id']] = ranks.get(row['id'],0)+1/(60+n)
                mode = 'hybrid'
            except (ValueError,OSError,KeyError,requests.RequestException):
                db.rollback()
        ranked = sorted((row for row in rows if row['id'] in ranks),key=lambda row:ranks[row['id']],reverse=True)[:6]
        return ([{'chunkId':r['id'],'text':r['content'],'title':r['title'],'paperId':r['paper_id'],
                 'page':int(r['page']) if str(r['page']).isdigit() else None,
                 'section':r['section'],'sourceUrl':r['source_url']} for r in ranked],mode)

