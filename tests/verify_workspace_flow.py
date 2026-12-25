"""Exercise real HTTP storage and browser reloads against an isolated database."""
import base64
import importlib.util
import json
import sys
import tempfile
import threading
import urllib.request
import http.cookiejar
from pathlib import Path
from http.server import ThreadingHTTPServer
from playwright.sync_api import sync_playwright
from pg_test_util import configure_test_database

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
spec = importlib.util.spec_from_file_location('workspace_server_test', ROOT / 'serve_zhizhi.py')
server_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server_module)


def main():
    configure_test_database()
    with tempfile.TemporaryDirectory(prefix='zhizhi-workspace-') as temp:
        server_module.ROOT = Path(temp)
        server = ThreadingHTTPServer(('127.0.0.1', 0), server_module.ZhizhiHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f'http://127.0.0.1:{server.server_port}'
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        registration = urllib.request.Request(base + '/api/auth/register',
            data=json.dumps({'name':'测试','email':'workspace@example.com','password':'strong-password-123'}).encode(),
            headers={'Content-Type':'application/json'})
        assert json.load(opener.open(registration))['user']['email'] == 'workspace@example.com'

        def action(action_name, **fields):
            req = urllib.request.Request(base + '/api/workspace', data=json.dumps({'action': action_name, **fields}).encode(), headers={'Content-Type': 'application/json'})
            return json.load(opener.open(req))

        state = action('createSpace', name='Test A')
        space_id = state['activeSpace']
        state = action('createSession', spaceId=space_id, title='Session A')
        session_id = state['activeSession']
        action('saveSession', spaceId=space_id, sessionId=session_id, messages=[{'role': 'user', 'text': 'Persisted question'}])
        state = action('addFile', spaceId=space_id, name='source.py', data=base64.b64encode(b'print(42)').decode())
        file_id = state['spaces'][0]['files'][0]['id']
        assert opener.open(base + '/api/workspace/file?id=' + file_id).read() == b'print(42)'
        action('createSession', spaceId=space_id, title='Session B')
        state = action('createSpace', name='Test B')
        assert not state['spaces'][1]['files']
        action('selectSpace', spaceId=space_id)
        action('selectSession', spaceId=space_id, sessionId=session_id)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe')
            page = browser.new_page(viewport={'width': 1440, 'height': 900})
            errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.goto(base + '/#analysis', wait_until='domcontentloaded')
            page.locator('#auth-email').fill('workspace@example.com')
            page.locator('#auth-password').fill('strong-password-123')
            page.locator('#auth-submit').click()
            page.locator('.research-space-trigger strong').filter(has_text='Test A').wait_for()
            page.locator('#assistant-messages .question').filter(has_text='Persisted question').wait_for()
            page.locator('.research-space-file').filter(has_text='source.py').click()
            assert 'print(42)' in page.locator('.research-space-editor-content').inner_text()
            page.reload(wait_until='domcontentloaded')
            page.locator('#assistant-messages .question').filter(has_text='Persisted question').wait_for()
            assert page.locator('.research-history-item').count() == 3
            page.locator('.research-space-trigger').click()
            page.locator('.research-space-option', has_text='Test B').click()
            page.wait_for_function("document.querySelector('.research-space-trigger strong').textContent === 'Test B'")
            assert page.locator('.research-space-file').count() == 0
            page.once('dialog', lambda dialog: dialog.accept('Browser space'))
            page.locator('.research-space-trigger').click()
            page.locator('.research-space-create').click()
            page.wait_for_function("document.querySelector('.research-space-trigger strong').textContent === 'Browser space'")
            with page.expect_file_chooser() as chooser:
                page.locator('[data-space-new-file]').click()
            chooser.value.set_files({'name': 'browser.txt', 'mimeType': 'text/plain', 'buffer': b'Uploaded via browser'})
            page.locator('.research-space-file', has_text='browser.txt').wait_for()
            page.locator('.research-space-file', has_text='browser.txt').click()
            assert 'Uploaded via browser' in page.locator('.research-space-editor-content').inner_text()
            page.reload(wait_until='domcontentloaded')
            page.locator('.research-space-file', has_text='browser.txt').wait_for()
            page.once('dialog', lambda dialog: dialog.accept('Browser session 2'))
            page.locator('.research-new-chat').click()
            page.locator('.research-history-row.active .research-history-item', has_text='Browser session 2').wait_for()
            assert not errors, errors
            browser.close()
        server.shutdown()
        server.server_close()
        print('PASS: storage, download bytes, multiple sessions, reload, preview, workspace isolation, no browser errors')


if __name__ == '__main__':
    main()
