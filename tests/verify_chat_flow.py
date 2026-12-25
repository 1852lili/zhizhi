"""Browser smoke test using an isolated research database and a stub model."""
import json
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import serve_zhizhi
from pg_test_util import configure_test_database
from src.shared.auth import register
from src.shared.pg_storage import connect, save_state


def main():
    configure_test_database()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        owner = register(root,'浏览器用户','browser-chat@example.com','strong-password-123')['id']
        state = {'spaces': [{'id': 'space1', 'name': '测试空间', 'files': [], 'sessions': [
            {'id': 'session1', 'title': '测试会话', 'messages': [], 'report': {'documents': [
                {'id': 'paper1', 'title': 'Test Paper', 'sections': {'method': {'text': 'A test method improves retrieval.', 'page': 2}},
                 'sourceUrl': 'https://example.org/paper'}]}}]}], 'activeSpace': 'space1', 'activeSession': 'session1'}
        with connect() as db:
            save_state(db,owner,state)
        def fake_model(messages, *, choice='auto', max_tokens=800, tools=None):
            if tools and tools[0]['function']['name'] == 'route_message':
                question = json.loads(messages[-1]['content'])['current_message']
                action = 'search_knowledge_base' if question == '方法是什么？' else 'respond'
                return {'content': None, 'tool_calls': [{'id': 'route_1', 'type': 'function',
                    'function': {'name': 'route_message', 'arguments': json.dumps({'action': action, 'query': question})}}]}
            question = next(item['content'] for item in reversed(messages) if item['role'] == 'user')
            if choice == 'none':
                answers = {'你好': '你好！我是知知。', '你在不': '在的，你可以继续问我。',
                           '人呢': '在的，你可以继续问我。',
                           '学习好累': '听起来你现在很累。要不要先休息一下，或说说最难的是哪部分？'}
                return {'content': answers.get(question, '根据证据： ## 主要结论\n\n方法有**原文依据**[1]。\n\n- 图表展示方法结构[2]。\n  - 输入经过记忆模块。')}
            return {'content': None, 'tool_calls': [{'id': 'call_1', 'type': 'function',
                'function': {'name': 'search_knowledge_base', 'arguments': json.dumps({'query': question})}}]}

        citation = {'paperId': 'paper1', 'title': 'Test Paper', 'sourceUrl': 'https://example.org/paper',
                    'page': 2, 'section': 'method', 'text': 'A test method improves retrieval.'}
        media_citation = {'paperId': 'paper1', 'title': 'Test Paper', 'sourceUrl': 'https://example.org/paper',
                          'page': 2, 'section': 'method', 'text': 'Figure 1: Method structure.',
                          'mediaType': 'image', 'caption': '图1：方法结构', 'mediaUrl': ''}
        with patch.object(serve_zhizhi, 'ROOT', root), patch('src.feature_02_literature_analysis.agent_graph._complete', return_value={
            'tool_calls':[{'function':{'name':'handoff','arguments':'{"agent":"chat","paper_id":""}'}}]}), patch(
            'src.feature_02_literature_analysis.feature_02_01_chat.zhizhi_agent._complete', side_effect=fake_model), patch(
            'src.feature_02_literature_analysis.feature_02_01_chat.zhizhi_agent.retrieve_evidence', return_value=([citation, media_citation], 'keyword')):
            server = ThreadingHTTPServer(('127.0.0.1', 0), serve_zhizhi.ZhizhiHandler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(headless=True, executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe')
                    try:
                        page = browser.new_page()
                        page.goto(f'http://127.0.0.1:{server.server_port}/#analysis', wait_until='domcontentloaded')
                        page.locator('#auth-email').fill('browser-chat@example.com')
                        page.locator('#auth-password').fill('strong-password-123')
                        page.locator('#auth-submit').click()
                        page.locator('.analysis-chat-panel').wait_for(state='visible')
                        page.locator('#assistant-input').fill('你好')
                        page.locator('#assistant-form button[type=submit]').click()
                        page.get_by_text('你好！我是知知。').wait_for()
                        assert page.locator('#assistant-messages .reply').first.get_by_text('证据：').count() == 0
                        page.locator('#assistant-input').fill('你在不')
                        page.locator('#assistant-form button[type=submit]').click()
                        page.get_by_text('在的，你可以继续问我。').wait_for()
                        assert page.locator('#assistant-messages .reply').last.get_by_text('打开来源').count() == 0
                        page.locator('#assistant-input').fill('人呢')
                        page.locator('#assistant-form button[type=submit]').click()
                        page.locator('#assistant-messages .reply').last.get_by_text('在的，你可以继续问我。').wait_for()
                        assert page.locator('#assistant-messages .reply').last.get_by_text('打开来源').count() == 0
                        page.locator('#assistant-input').fill('学习好累')
                        page.locator('#assistant-form button[type=submit]').click()
                        page.get_by_text('听起来你现在很累。要不要先休息一下，或说说最难的是哪部分？').wait_for()
                        assert page.locator('#assistant-messages .reply').last.get_by_text('打开来源').count() == 0
                        page.locator('#assistant-input').fill('方法是什么？')
                        page.locator('#assistant-form button[type=submit]').click()
                        page.locator('#assistant-messages .reply').last.locator('h3', has_text='主要结论').wait_for()
                        page.locator('#assistant-messages .reply').last.locator('strong', has_text='原文依据').wait_for()
                        page.locator('#assistant-messages .reply').last.locator('li', has_text='图表展示方法结构').wait_for()
                        page.locator('#assistant-messages .reply').last.locator('li li', has_text='输入经过记忆模块').wait_for()
                        page.locator('#assistant-messages .reply').last.locator('.chat-media figcaption', has_text='图1：方法结构').wait_for()
                        assert page.locator('#assistant-messages .reply').last.get_by_text('打开来源').count() == 2
                        reply_color = page.locator('#assistant-messages .reply').last.evaluate('(node) => getComputedStyle(node).backgroundColor')
                        assert reply_color == 'rgb(228, 242, 240)'
                        assert page.locator('#assistant-paper').count() == 0
                        bubble = page.locator('#assistant-messages .question').first.bounding_box()
                        region = page.locator('#assistant-messages').bounding_box()
                        assert bubble['width'] < region['width'] / 2
                        assert abs(bubble['x'] + bubble['width'] - (region['x'] + region['width'])) < 24
                        assert page.locator('#analysis-results').is_visible()
                        assert page.locator('#assistant-form').is_visible()
                        assert page.locator('.analysis-chat-panel #assistant-form').count() == 1
                        assert page.locator('.assistant-memory').count() == 0
                        assert page.locator('.analysis-main').evaluate('(node) => getComputedStyle(node).overflowY') == 'auto'
                        left_before = page.locator('.research-sidebar').evaluate('(node) => node.getBoundingClientRect().top')
                        right_before = page.locator('.research-space-panel').evaluate('(node) => node.getBoundingClientRect().top')
                        page.locator('.analysis-main').evaluate('(node) => { node.scrollTop = node.scrollHeight; }')
                        page.wait_for_timeout(100)
                        assert page.evaluate('window.scrollY') == 0
                        assert page.locator('.research-sidebar').evaluate('(node) => node.getBoundingClientRect().top') == left_before
                        assert page.locator('.research-space-panel').evaluate('(node) => node.getBoundingClientRect().top') == right_before
                        assert page.locator('.analysis-main').evaluate('(node) => node.scrollTop') > 0
                        page.reload(wait_until='domcontentloaded')
                        page.locator('#assistant-messages .reply').last.locator('h3', has_text='主要结论').wait_for()
                        assert page.locator('#assistant-messages .reply').first.get_by_text('打开来源').count() == 0
                    finally:
                        browser.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
                time.sleep(0.5)
    print('chat browser flow OK')


if __name__ == '__main__':
    main()
