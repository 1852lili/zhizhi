"""Browser flow for the registration and login screen."""
import tempfile
import threading
import unittest
import os
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import serve_zhizhi
from pg_test_util import configure_test_database


class AuthBrowserTests(unittest.TestCase):
    def test_register_logout_login(self):
        configure_test_database()
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest('Playwright is not installed')
        with tempfile.TemporaryDirectory() as directory, patch.object(serve_zhizhi, 'ROOT', Path(directory)):
            server = ThreadingHTTPServer(('127.0.0.1', 0), serve_zhizhi.ZhizhiHandler)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                with sync_playwright() as playwright:
                    try:
                        browser = playwright.chromium.launch(headless=True)
                    except Exception as exc:
                        chrome = Path('C:/Program Files/Google/Chrome/Application/chrome.exe')
                        edge = Path('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe')
                        executable = chrome if chrome.is_file() else edge
                        if not executable.is_file():
                            self.skipTest(f'Chromium unavailable: {exc}')
                        browser = playwright.chromium.launch(headless=True, executable_path=str(executable))
                    page = browser.new_page(viewport={'width': 1280, 'height': 800})
                    errors = []
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    page.goto(f'http://127.0.0.1:{server.server_port}/')
                    if os.getenv('ZHIZHI_AUTH_SCREENSHOT'):
                        page.locator('#auth-screen').wait_for(state='visible')
                        page.screenshot(path=os.environ['ZHIZHI_AUTH_SCREENSHOT'])
                    page.locator('#auth-register-tab').click()
                    page.locator('#auth-name').fill('测试用户')
                    page.locator('#auth-email').fill('browser@example.com')
                    page.locator('#auth-password').fill('strong-password-123')
                    page.locator('#auth-submit').click()
                    page.locator('.site-shell').wait_for(state='visible')
                    self.assertTrue(page.locator('#view-home').is_visible())
                    page.evaluate("location.hash = '#chat'")
                    page.locator('.analysis-chat-panel').wait_for(state='visible')
                    material_summary = page.locator('.analysis-materials:not(.field-materials) > summary')
                    self.assertTrue(material_summary.is_visible())
                    self.assertFalse(page.locator('.analysis-material-bar').is_visible())
                    material_summary.click()
                    self.assertTrue(page.locator('.analysis-material-bar').is_visible())
                    material_summary.click()
                    self.assertFalse(page.locator('.analysis-material-bar').is_visible())
                    rows = page.locator('.research-history-list > .research-history-row')
                    rows.first.wait_for(state='visible')
                    self.assertEqual(rows.count(), 1)
                    original = rows.first.locator('.research-history-item').inner_text()
                    page.once('dialog', lambda dialog: dialog.accept('第二个会话'))
                    page.locator('.research-new-chat').click()
                    rows.nth(1).wait_for(state='visible')
                    self.assertEqual(rows.count(), 2)
                    self.assertIn('第二个会话', rows.last.inner_text())
                    rows.first.locator('.research-history-item').click()
                    page.wait_for_function('document.querySelector(".research-history-list > .research-history-row").classList.contains("active")')
                    self.assertTrue(rows.first.evaluate('(row) => row.classList.contains("active")'))
                    rows.first.locator('.research-history-icon').first.click()
                    page.wait_for_function('document.querySelector(".research-history-row .research-history-icon").getAttribute("aria-pressed") === "true"')
                    self.assertEqual(rows.first.locator('.research-history-icon').first.get_attribute('aria-pressed'), 'true')
                    rows.first.locator('.research-history-more').click()
                    page.once('dialog', lambda dialog: dialog.accept('重命名会话'))
                    rows.first.locator('.research-history-menu button').filter(has_text='重命名').click()
                    page.wait_for_function('document.querySelector(".research-history-row .research-history-item").textContent === "重命名会话"')
                    self.assertEqual(rows.first.locator('.research-history-item').inner_text(), '重命名会话')
                    rows.first.locator('.research-history-more').click()
                    rows.first.locator('.research-history-menu button').filter(has_text='归档').click()
                    page.wait_for_function('document.querySelectorAll(".research-history-list > .research-history-row").length === 1')
                    self.assertEqual(rows.count(), 1)
                    archived = page.locator('.research-archived-sessions')
                    self.assertTrue(archived.count())
                    archived.locator('summary').click()
                    archived.locator('.research-history-more').click()
                    archived.locator('.research-history-menu button').filter(has_text='恢复').click()
                    page.wait_for_function('document.querySelectorAll(".research-history-list > .research-history-row").length === 2')
                    self.assertEqual(rows.count(), 2)
                    page.reload()
                    page.locator('.analysis-chat-panel').wait_for(state='visible')
                    self.assertEqual(rows.first.locator('.research-history-item').inner_text(), '重命名会话')
                    self.assertNotEqual(original, '重命名会话')
                    layout = page.evaluate('''() => {
                        const main = document.querySelector('.analysis-main');
                        const panel = document.querySelector('.analysis-chat-panel');
                        const form = panel.querySelector('.assistant-form');
                        const messages = panel.querySelector('.assistant-messages');
                        const reply = document.createElement('div');
                        reply.className = 'reply';
                        reply.style.height = '120vh';
                        reply.textContent = 'long answer with figure';
                        messages.append(reply);
                        const results = document.querySelector('#analysis-results');
                        const marker = document.createElement('div');
                        marker.style.height = '150vh';
                        marker.textContent = 'analysis end';
                        results.hidden = false;
                        results.append(marker);
                        main.scrollTop = main.scrollHeight;
                        return {
                            panelWidth: panel.getBoundingClientRect().width,
                            formWidth: form.getBoundingClientRect().width,
                            replyBottom: reply.getBoundingClientRect().bottom,
                            formTop: form.getBoundingClientRect().top,
                            messagesOverflow: messages.scrollHeight - messages.clientHeight,
                            bodyHeight: document.body.scrollHeight,
                            viewportHeight: innerHeight,
                            sidebarTop: document.querySelector('.research-sidebar').getBoundingClientRect().top,
                            researchTop: document.querySelector('.research-space-panel').getBoundingClientRect().top,
                            headerBottom: document.querySelector('.workbench-header').getBoundingClientRect().bottom,
                            strayText: document.body.innerText.includes('content view')
                        };
                    }''')
                    self.assertGreater(layout['formWidth'], 0.65 * layout['panelWidth'])
                    self.assertLessEqual(layout['replyBottom'], layout['formTop'] + 1)
                    self.assertLessEqual(layout['messagesOverflow'], 1)
                    self.assertLessEqual(layout['bodyHeight'], layout['viewportHeight'] + 1)
                    self.assertGreaterEqual(layout['sidebarTop'], layout['headerBottom'] + 13)
                    self.assertEqual(layout['researchTop'], layout['sidebarTop'])
                    self.assertFalse(layout['strayText'])
                    page.locator('[data-workspace-nav="analysis"]').click()
                    page.locator('#analysis-results').wait_for(state='visible')
                    self.assertFalse(page.locator('.analysis-material-bar').is_visible())
                    self.assertTrue(material_summary.is_visible())
                    material_summary.click()
                    self.assertTrue(page.locator('.analysis-material-bar').is_visible())
                    self.assertFalse(page.locator('.analysis-chat-panel').is_visible())
                    marker_bottom = page.evaluate('''() => {
                        const main = document.querySelector('.analysis-main');
                        main.scrollTop = main.scrollHeight;
                        return document.querySelector('#analysis-results').lastElementChild.getBoundingClientRect().bottom;
                    }''')
                    self.assertLessEqual(marker_bottom, layout['viewportHeight'] + 1)
                    page.locator('[data-workspace-nav="overview"]').click()
                    page.locator('#view-overview').wait_for(state='visible')
                    self.assertTrue(page.locator('.research-space-panel').is_visible())
                    self.assertFalse(page.locator('#analysis-results').is_visible())
                    page.set_viewport_size({'width': 390, 'height': 800})
                    page.locator('.analysis-workspace.left-collapsed.right-collapsed').wait_for(state='visible')
                    self.assertFalse(page.locator('.research-sidebar').is_visible())
                    self.assertFalse(page.locator('.research-space-panel').is_visible())
                    page.locator('[data-toggle-right]').click()
                    self.assertTrue(page.locator('.research-space-panel').is_visible())
                    page.locator('[data-space-toggle-panel]').click()
                    page.locator('[data-toggle-left]').click()
                    self.assertTrue(page.locator('.research-sidebar').is_visible())
                    self.assertTrue(page.evaluate('document.documentElement.scrollWidth === innerWidth'))
                    page.set_viewport_size({'width': 1280, 'height': 800})
                    page.evaluate("location.hash = '#home'")
                    page.locator('#view-home').wait_for(state='visible')
                    page.evaluate("location.hash = '#chat'")
                    page.locator('.analysis-chat-panel').wait_for(state='visible')
                    self.assertFalse(page.locator('.analysis-material-bar').is_visible())
                    page.evaluate('() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
                    scroll = page.evaluate('''() => {
                        const main = document.querySelector('.analysis-main');
                        const form = document.querySelector('.analysis-chat-panel .assistant-form');
                        const initial = form.getBoundingClientRect().bottom;
                        const atBottom = main.scrollTop;
                        main.dispatchEvent(new WheelEvent('wheel', {deltaY: -200, bubbles: true}));
                        main.scrollTop = Math.max(0, atBottom - 200);
                        return {initial, after: form.getBoundingClientRect().bottom,
                            viewportBottom: main.getBoundingClientRect().bottom, atBottom};
                    }''')
                    self.assertGreater(scroll['atBottom'], 150)
                    self.assertLessEqual(abs(scroll['initial'] - scroll['viewportBottom']), 40)
                    self.assertGreater(scroll['after'], scroll['initial'] + 150)
                    page.evaluate("location.hash = '#home'")
                    page.locator('#view-home').wait_for(state='visible')
                    page.locator('#account-logout').click()
                    page.locator('#auth-screen').wait_for(state='visible')
                    page.locator('#auth-email').fill('browser@example.com')
                    page.locator('#auth-password').fill('strong-password-123')
                    page.locator('#auth-submit').click()
                    page.locator('.site-shell').wait_for(state='visible')
                    from src.shared.auth import provision_admin
                    provision_admin(Path(directory), '1', 'test-secret')
                    page.locator('#account-logout').click()
                    page.locator('#auth-screen').wait_for(state='visible')
                    page.locator('#auth-email').fill('1')
                    page.locator('#auth-password').fill('test-secret')
                    page.locator('#auth-submit').click()
                    page.locator('.site-shell').wait_for(state='visible')
                    self.assertTrue(page.locator('#account-role').is_visible())
                    self.assertEqual(errors, [])
                    browser.close()
            finally:
                server.shutdown()
                server.server_close()
                worker.join(timeout=3)


if __name__ == '__main__':
    unittest.main()
