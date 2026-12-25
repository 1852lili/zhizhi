"""Account session and cross-account HTTP access checks."""
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import serve_zhizhi
from src.shared.auth import storage_root
from pg_test_util import configure_test_database


class AuthTests(unittest.TestCase):
    def setUp(self):
        configure_test_database()
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.root_patch = patch.object(serve_zhizhi, 'ROOT', self.root)
        self.root_patch.start()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), serve_zhizhi.ZhizhiHandler)
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.worker.join(timeout=3)
        self.root_patch.stop()
        self.temp.cleanup()

    def request(self, path, payload=None, cookie='', headers=None):
        data = json.dumps(payload).encode() if payload is not None else None
        request = urllib.request.Request(f'http://127.0.0.1:{self.server.server_port}{path}', data=data,
            headers={'Content-Type': 'application/json', **({'Cookie': cookie} if cookie else {}), **(headers or {})})
        try:
            with urllib.request.urlopen(request) as response:
                content = json.load(response) if response.headers.get_content_type() == 'application/json' else response.read()
                return response.status, content, response.headers
        except urllib.error.HTTPError as exc:
            return exc.code, json.load(exc), exc.headers

    def register(self, email):
        status, body, headers = self.request('/api/auth/register',
            {'name': email.split('@')[0], 'email': email, 'password': 'strong-password-123'})
        self.assertEqual(status, 200)
        return body['user'], headers['Set-Cookie'].split(';', 1)[0]

    def test_login_registration_and_private_workspace(self):
        self.assertEqual(self.request('/api/workspace')[0], 401)
        first, first_cookie = self.register('first@example.com')
        self.assertTrue(first['legacyOwner'])
        self.assertEqual(self.request('/api/auth/me', cookie=first_cookie)[1]['user']['id'], first['id'])
        self.assertEqual(self.request('/api/workspace', {'action': 'createSpace', 'name': '私有研究'}, first_cookie)[0], 200)
        second, second_cookie = self.register('second@example.com')
        self.assertFalse(second['legacyOwner'])
        self.assertNotEqual(storage_root(self.root, first), storage_root(self.root, second))
        self.assertEqual(self.request('/api/workspace', cookie=second_cookie)[1]['spaces'], [])
        self.assertEqual(self.request('/api/workspace', cookie=first_cookie)[1]['spaces'][0]['name'], '私有研究')
        self.assertNotEqual(self.request('/api/workspace', {'action': 'createSession',
            'spaceId': self.request('/api/workspace', cookie=first_cookie)[1]['activeSpace']}, second_cookie)[0], 200)
        self.assertEqual(self.request('/api/auth/login', {'email': 'first@example.com', 'password': 'wrong'})[0], 400)
        status, _, headers = self.request('/api/auth/login',
            {'email': 'first@example.com', 'password': 'strong-password-123'})
        self.assertEqual(status, 200)
        self.assertIn('HttpOnly', headers['Set-Cookie'])
        self.assertIn('SameSite=Lax', headers['Set-Cookie'])
        self.assertEqual(self.request('/api/auth/logout', {}, first_cookie)[0], 200)
        self.assertEqual(self.request('/api/auth/me', cookie=first_cookie)[0], 401)

    def test_uploaded_resource_and_post_are_account_scoped(self):
        _, first_cookie = self.register('first@example.com')
        _, second_cookie = self.register('second@example.com')
        path = self.root / 'data' / 'uploads' / 'private.pdf'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'%PDF-private')
        self.assertEqual(self.request('/api/uploads/private.pdf', cookie=first_cookie)[0], 200)
        self.assertEqual(self.request('/api/uploads/private.pdf', cookie=second_cookie)[0], 404)
        self.assertEqual(self.request('/api/uploads/private.pdf')[0], 401)
        parsed = self.root / 'data' / 'parsed' / ('a' * 24) / 'notes.md'
        parsed.parent.mkdir(parents=True, exist_ok=True)
        parsed.write_text('private notes', encoding='utf-8')
        self.assertEqual(self.request('/api/parsed/' + 'a' * 24 + '/notes.md', cookie=first_cookie)[0], 200)
        self.assertEqual(self.request('/api/parsed/' + 'a' * 24 + '/notes.md', cookie=second_cookie)[0], 404)
        self.assertEqual(self.request('/api/workspace', {'action': 'createSpace', 'name': 'X'}, first_cookie,
                          {'Origin': 'https://another.example'})[0], 403)

    def test_first_account_owns_its_research_workspace(self):
        _, first_cookie = self.register('owner@example.com')
        self.assertEqual(self.request('/api/workspace', {'action': 'createSpace',
            'name': '原有研究'}, first_cookie)[0], 200)
        self.assertEqual(self.request('/api/workspace', cookie=first_cookie)[1]['spaces'][0]['name'], '原有研究')
        _, second_cookie = self.register('other@example.com')
        self.assertEqual(self.request('/api/workspace', cookie=second_cookie)[1]['spaces'], [])

    def test_repeated_wrong_password_is_throttled(self):
        from src.shared.auth import login
        self.register('limit@example.com')
        for _ in range(5):
            with self.assertRaisesRegex(ValueError, '邮箱或密码错误'):
                login(self.root, 'limit@example.com', 'wrong-password')
        with self.assertRaisesRegex(ValueError, '登录尝试过多'):
            login(self.root, 'limit@example.com', 'strong-password-123')

    def test_admin_username_login_and_role_guard(self):
        from src.shared.auth import provision_admin, login, COOKIE_NAME
        admin = provision_admin(self.root, '1', 'test-secret')
        self.assertEqual(admin['role'], 'admin')
        self.assertTrue(admin['legacyOwner'])
        logged, token = login(self.root, '1', 'test-secret')
        self.assertEqual(logged['role'], 'admin')
        admin_cookie = f'{COOKIE_NAME}={token}'
        self.assertEqual(self.request('/api/admin/users', cookie=admin_cookie)[0], 200)
        _, member_cookie = self.register('member@example.com')
        self.assertEqual(self.request('/api/admin/users', cookie=member_cookie)[0], 403)

    def test_other_user_cannot_chat_or_read_memory_using_foreign_session_ids(self):
        from unittest.mock import patch as mock_patch
        _, first_cookie = self.register('first@example.com')
        first_state = self.request('/api/workspace', {'action': 'createSpace', 'name': 'A'}, first_cookie)[1]
        first_state = self.request('/api/workspace', {'action': 'createSession',
            'spaceId': first_state['activeSpace']}, first_cookie)[1]
        space_id, session_id = first_state['activeSpace'], first_state['activeSession']
        _, second_cookie = self.register('second@example.com')
        with mock_patch.object(serve_zhizhi, 'run_chat') as model:
            status, _, _ = self.request('/api/assistant', {
                'question': 'A 的论文是什么？', 'spaceId': space_id, 'sessionId': session_id}, second_cookie)
            self.assertEqual(status, 400)
            model.assert_not_called()
        status, _, _ = self.request('/api/memory', {
            'action': 'list', 'spaceId': space_id, 'sessionId': session_id}, second_cookie)
        self.assertEqual(status, 400)

    def test_memory_and_history_commands_use_authenticated_space_without_a_model(self):
        _, cookie = self.register('memory@example.com')
        state = self.request('/api/workspace', {'action': 'createSpace', 'name': '研究'}, cookie)[1]
        state = self.request('/api/workspace', {'action': 'createSession', 'title': '检索讨论'}, cookie)[1]
        target = {'spaceId': state['activeSpace'], 'sessionId': state['activeSession']}
        self.request('/api/workspace', {'action': 'saveSession', 'sessionId': target['sessionId'],
            'messages': [{'role': 'user', 'text': '推荐时间动作定位'}]}, cookie)
        with patch.object(serve_zhizhi, '_choose_handoff') as model:
            status, body, _ = self.request('/api/assistant', {'question': '/history 动作定位', **target}, cookie)
            self.assertEqual(status, 200)
            self.assertIn('推荐时间动作定位', body['answer'])
            self.assertTrue(body['plainText'])
            status, _, _ = self.request('/api/assistant',
                {'question': '/memory add profile 我做计算机视觉研究', **target}, cookie)
            self.assertEqual(status, 200)
            _, body, _ = self.request('/api/assistant', {'question': '/memory', **target}, cookie)
            self.assertIn('我做计算机视觉研究', body['answer'])
            _, other_cookie = self.register('other-memory@example.com')
            self.assertEqual(self.request('/api/assistant',
                {'question': '/history 动作定位', **target}, other_cookie)[0], 400)
            model.assert_not_called()

    def test_paper_chat_progress_is_delivered_before_answer_and_saved(self):
        _, cookie = self.register('progress@example.com')
        self.request('/api/workspace', {'action': 'createSpace', 'name': '研究'}, cookie)
        state = self.request('/api/workspace', {'action': 'createSession', 'title': '论文讨论'}, cookie)[1]
        payload = {'spaceId': state['activeSpace'], 'sessionId': state['activeSession'], 'question': '表 2 说明了什么？'}
        release = threading.Event()

        def fake_chat(*args, progress, **kwargs):
            progress('正在查找相关原文和图表')
            if not release.wait(5):
                raise RuntimeError('客户端未实时收到进度')
            return {'answer': '证据来自表 2。', 'decision': {'requestedAction': 'search_knowledge_base'}}

        request = urllib.request.Request(f'http://127.0.0.1:{self.server.server_port}/api/assistant',
            data=json.dumps(payload).encode(), headers={'Content-Type': 'application/json',
            'Accept': 'application/x-ndjson', 'Cookie': cookie})
        with patch.object(serve_zhizhi, '_choose_handoff', return_value=('chat', '')), patch.object(
                serve_zhizhi, 'run_chat', side_effect=fake_chat):
            try:
                with urllib.request.urlopen(request, timeout=8) as response:
                    self.assertEqual(response.headers.get_content_type(), 'application/x-ndjson')
                    first = json.loads(response.readline())
                    self.assertEqual(first['type'], 'progress')
                    release.set()
                    final = json.loads(response.readline())
                    self.assertEqual(final['type'], 'result')
                    self.assertEqual(final['decision']['progress'], [first['message']])
            finally:
                release.set()
        _, workspace, _ = self.request('/api/workspace', cookie=cookie)
        item = workspace['spaces'][0]['sessions'][0]['messages'][-1]
        self.assertEqual(item['decision']['progress'], [first['message']])

    def test_pdf_failure_log_is_saved_redacted_and_account_scoped(self):
        _, cookie = self.register('pdf-log@example.com')
        self.request('/api/workspace', {'action': 'createSpace', 'name': '研究'}, cookie)
        state = self.request('/api/workspace', {'action': 'createSession', 'title': '论文讨论'}, cookie)[1]
        target = {'spaceId': state['activeSpace'], 'sessionId': state['activeSession']}
        self.request('/api/workspace', {'action': 'addFile', 'name': 'test.pdf', 'data': 'JVBERi0='}, cookie)

        def fail_parse(asset, directory, filename, payload, progress, *, diagnostic):
            progress('extracting')
            diagnostic('ERROR', 'mineru', 'MinerU 退出码 2。')
            raise ValueError('模拟解析错误。Bearer secret-token')

        with patch.object(serve_zhizhi, 'parse_uploaded_document', side_effect=fail_parse):
            status, update, _ = self.request('/api/pdf-analysis', {**target, 'filenames': ['test.pdf']}, cookie)
            self.assertEqual(status, 202)
            from urllib.parse import urlencode
            deadline = time.monotonic() + 5
            while update['job']['status'] == 'running' and time.monotonic() < deadline:
                _, update, _ = self.request('/api/pdf-analysis?' + urlencode(target), cookie=cookie)
                time.sleep(.05)
            paper = update['job']['papers'][0]
            self.assertEqual(paper['stage'], 'failed')
        status, content, headers = self.request(paper['logUrl'] + '&download=1', cookie=cookie)
        self.assertEqual(status, 200)
        self.assertIn('attachment', headers['Content-Disposition'])
        text = content.decode('utf-8')
        self.assertIn('[ERROR] [mineru] MinerU 退出码 2。', text)
        self.assertIn('[ERROR] [extracting] 本篇处理失败', text)
        self.assertNotIn('secret-token', text)
        _, other = self.register('other-log@example.com')
        self.assertEqual(self.request(paper['logUrl'], cookie=other)[0], 404)

    def test_pdf_retry_updates_only_selected_paper_and_keeps_other_results(self):
        from urllib.parse import urlencode

        _, cookie = self.register('pdf-retry@example.com')
        self.request('/api/workspace', {'action': 'createSpace', 'name': '研究'}, cookie)
        state = self.request('/api/workspace', {'action': 'createSession', 'title': '论文讨论'}, cookie)[1]
        target = {'spaceId': state['activeSpace'], 'sessionId': state['activeSession']}
        names = ['success.pdf', 'retry.pdf', 'still-failed.pdf']
        for name in names:
            self.request('/api/workspace', {'action': 'addFile', 'name': name, 'data': 'JVBERi0='}, cookie)
        calls = []

        def parse(asset, directory, filename, payload, progress, *, diagnostic):
            calls.append(filename)
            progress('extracting')
            if filename == 'still-failed.pdf' or (filename == 'retry.pdf' and calls.count(filename) == 1):
                raise ValueError('模拟处理失败')
            return {'id': asset.stem, 'title': filename, 'scope': 'PDF 可提取文本', 'sections': {},
                    'localPdfUrl': f'/api/uploads/{asset.name}', 'parsedDocument': {'status': 'completed'}}

        def attempt(filenames, *, retry=False):
            status, update, _ = self.request(
                '/api/pdf-analysis', {**target, 'filenames': filenames, 'retry': retry}, cookie)
            self.assertEqual(status, 202)
            deadline = time.monotonic() + 5
            while update['job']['status'] == 'running' and time.monotonic() < deadline:
                time.sleep(.05)
                _, update, _ = self.request('/api/pdf-analysis?' + urlencode(target), cookie=cookie)
            self.assertEqual(update['job']['status'], 'finished')
            return update

        with (
            patch.object(serve_zhizhi, 'parse_uploaded_document', side_effect=parse),
            patch('src.feature_02_literature_analysis.feature_02_02_paper_analysis.pdf_analysis_jobs.organize', return_value={'url': '/api/parsed/test.json'}),
        ):
            initial = attempt(names)
            self.assertEqual([p['stage'] for p in initial['job']['papers']], ['done', 'failed', 'failed'])
            self.assertEqual([d['title'] for d in initial['report']['documents']], ['success.pdf'])
            retried = attempt(['retry.pdf'], retry=True)
            self.assertEqual(calls, names + ['retry.pdf'])
            self.assertEqual([p['stage'] for p in retried['job']['papers']], ['done', 'done', 'failed'])
            self.assertEqual([d['title'] for d in retried['report']['documents']], ['success.pdf', 'retry.pdf'])
            self.assertEqual(retried['job']['papers'][0], initial['job']['papers'][0])
            self.assertEqual(retried['job']['papers'][2], initial['job']['papers'][2])
            self.assertNotEqual(retried['job']['papers'][1]['logUrl'], initial['job']['papers'][1]['logUrl'])
            status, state, _ = self.request('/api/workspace', {
                **target, 'action': 'removeSessionMaterial', 'name': 'still-failed.pdf'}, cookie)
            self.assertEqual(status, 200)
            session = state['spaces'][0]['sessions'][0]
            self.assertEqual([d['title'] for d in session['report']['documents']], ['success.pdf', 'retry.pdf'])
            status, state, _ = self.request('/api/workspace', {
                **target, 'action': 'removeSessionMaterial', 'name': 'success.pdf'}, cookie)
            self.assertEqual(status, 200)
            session = state['spaces'][0]['sessions'][0]
            self.assertEqual([d['title'] for d in session['report']['documents']], ['retry.pdf'])
            self.assertEqual(session['report']['count'], 1)
            self.assertEqual(session['report']['pdfBatchId'], retried['job']['id'])

    def test_session_actions_persist_and_remain_user_scoped(self):
        _, first_cookie = self.register('first@example.com')
        state = self.request('/api/workspace', {'action': 'createSpace', 'name': '研究'}, first_cookie)[1]
        space_id = state['activeSpace']
        state = self.request('/api/workspace', {'action': 'createSession', 'title': '第一条'}, first_cookie)[1]
        first_id = state['activeSession']
        state = self.request('/api/workspace', {'action': 'saveSession', 'sessionId': first_id,
            'messages': [{'role': 'user', 'text': '保留内容'}]}, first_cookie)[1]
        state = self.request('/api/workspace', {'action': 'createSession', 'title': '第二条'}, first_cookie)[1]
        second_id = state['activeSession']
        state = self.request('/api/workspace', {'action': 'renameSession', 'sessionId': first_id,
            'title': '改名后的会话'}, first_cookie)[1]
        state = self.request('/api/workspace', {'action': 'pinSession', 'sessionId': first_id,
            'pinned': True}, first_cookie)[1]
        self.assertEqual(self.request('/api/workspace', {'action': 'selectSession',
            'sessionId': first_id}, first_cookie)[1]['activeSession'], first_id)
        first = next(s for s in state['spaces'][0]['sessions'] if s['id'] == first_id)
        self.assertEqual(first['title'], '改名后的会话')
        self.assertTrue(first['pinned'])
        self.assertEqual(first['messages'][0]['text'], '保留内容')
        state = self.request('/api/workspace', {'action': 'archiveSession',
            'sessionId': first_id}, first_cookie)[1]
        self.assertEqual(state['activeSession'], second_id)
        self.assertTrue(next(s for s in state['spaces'][0]['sessions'] if s['id'] == first_id)['archived'])
        self.assertEqual(self.request('/api/workspace', {'action': 'selectSession',
            'sessionId': first_id}, first_cookie)[0], 400)
        state = self.request('/api/workspace', {'action': 'unarchiveSession',
            'sessionId': first_id}, first_cookie)[1]
        self.assertEqual(state['activeSession'], first_id)
        state = self.request('/api/workspace', cookie=first_cookie)[1]
        self.assertEqual(len(state['spaces'][0]['sessions']), 2)
        _, second_cookie = self.register('second@example.com')
        self.assertEqual(self.request('/api/workspace', {'action': 'deleteSession',
            'spaceId': space_id, 'sessionId': first_id}, second_cookie)[0], 400)
        state = self.request('/api/workspace', {'action': 'deleteSession',
            'sessionId': first_id}, first_cookie)[1]
        self.assertEqual(state['activeSession'], second_id)
        self.assertEqual([s['id'] for s in state['spaces'][0]['sessions']], [second_id])


if __name__ == '__main__':
    unittest.main()
