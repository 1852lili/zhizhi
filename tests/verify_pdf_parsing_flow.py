"""Check MinerU artifact extraction and the browser's saved parse workflow."""

import base64
import importlib.util
import json
import sys
import tempfile
import threading
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright
from pg_test_util import configure_test_database

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.feature_02_literature_analysis.feature_02_02_paper_analysis.mineru import parse_pdf
from src.feature_02_literature_analysis.feature_02_02_paper_analysis.zhizhi_research import build_report


def check_parser(temp: Path) -> None:
    pdf = temp / 'paper.pdf'
    pdf.write_bytes(b'%PDF-1.4\n%%EOF')

    def fake_run(command, **_kwargs):
        archive_path = Path(command[command.index('-o') + 1]) / 'result.zip'
        structured = {'pages': [{'blocks': [{'type': 'table', 'content': '| A | B |\n| --- | --- |\n| 1 | 2 |'}]}]}
        with zipfile.ZipFile(archive_path, 'w') as archive:
            archive.writestr('result/markdown.md', '# Paper')
            archive.writestr('result/middle_json.json', '{}')
            archive.writestr('result/structured_content.json', json.dumps(structured))
            archive.writestr('result/images/figure-01.png', b'PNG')
        return type('Completed', (), {'stdout': 'ok'})()

    with patch('src.feature_02_literature_analysis.feature_02_02_paper_analysis.mineru._mineru_command', return_value='mineru-kit'), patch('src.feature_02_literature_analysis.feature_02_02_paper_analysis.mineru.subprocess.run', side_effect=fake_run):
        result = parse_pdf(pdf, temp / 'parsed')
    assert result['status'] == 'completed'
    assert result['images'] == 1 and result['tables'] == 1
    assert {item['folder'] for item in result['assets']} == {'解析文件', '图片与图表', '表格'}
    assert result['markdown'] == 'result/markdown.md'
    assert (temp / 'parsed' / 'tables' / 'table-01.md').read_text(encoding='utf-8').startswith('| A |')


def check_browser(temp: Path) -> None:
    spec = importlib.util.spec_from_file_location('pdf_server_test', ROOT / 'serve_zhizhi.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.ROOT = temp
    server = ThreadingHTTPServer(('127.0.0.1', 0), module.ZhizhiHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{server.server_port}'
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe')
            page = browser.new_page(viewport={'width': 1440, 'height': 900})
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            assets = [
                {'path': 'markdown.md', 'folder': '解析文件', 'name': 'markdown.md', 'body': b'# Parsed paper'},
                {'path': 'structured_content.json', 'folder': '解析文件', 'name': 'structured_content.json', 'body': b'{"pages":[]}'},
                {'path': 'images/figure-01.png', 'folder': '图片与图表', 'name': 'figure-01.png', 'body': base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=')},
                {'path': 'tables/table-01.md', 'folder': '表格', 'name': 'table-01.md', 'body': b'| A | B |'},
            ]

            def route_upload(route):
                name = route.request.headers.get('x-filename', '')
                if 'failed' in name:
                    parsed = {'status': 'failed', 'engine': 'MinerU', 'error': '测试：OCR 模型不可用'}
                else:
                    parsed = {'status': 'completed', 'baseUrl': '/api/parsed/mock', 'images': 1, 'tables': 1,
                              'assets': [{key: value for key, value in item.items() if key != 'body'} for item in assets]}
                route.fulfill(json={'document': {'id': 'upload:mock', 'title': 'paper', 'parsedDocument': parsed}})

            page.route('**/api/upload', route_upload)
            report_calls = []
            fail_report = [False]
            def route_report(route):
                body = route.request.post_data_json
                assert body['useLLM'] is True
                report_calls.append(body)
                if fail_report[0]:
                    route.fulfill(status=503, json={'error': '测试：模型暂时不可用'})
                    return
                documents = body['documents']
                for document in documents:
                    document['sections'] = {}
                    document['organizedAnalysis'] = {'model': 'qwen3.7-plus', 'sections': [
                        {'id': str(i), 'title': title, 'text': '测试正文：自动整理完成', 'media': [], 'evidence': []}
                        for i, title in enumerate(['研究问题', '方法路线', '创新点与思路来源', '实验结果与结论', '局限与研究启发'])
                    ]}
                route.fulfill(json={'report': build_report(documents, '自动分析测试')})
            page.route('**/api/report', route_report)
            for item in assets:
                def serve_asset(route, _request, content=item['body']):
                    route.fulfill(body=content)
                page.route('**/api/parsed/mock/' + item['path'], serve_asset)

            page.goto(base + '/#analysis', wait_until='domcontentloaded')
            page.locator('#auth-register-tab').click()
            page.locator('#auth-name').fill('PDF 测试用户')
            page.locator('#auth-email').fill('pdf-flow@example.com')
            page.locator('#auth-password').fill('strong-password-123')
            page.locator('#auth-submit').click()
            page.locator('.research-space-trigger').wait_for()
            page.locator('#pdf-upload').set_input_files({'name': 'paper.pdf', 'mimeType': 'application/pdf', 'buffer': b'%PDF-1.4\n%%EOF'})
            page.locator('.analysis-parse-status[data-state="done"]').wait_for(timeout=30000)
            page.locator('.reader-directory button').first.wait_for(timeout=30000)
            page.wait_for_function("document.querySelector('.analysis-parse-status').textContent.includes('分析完成：')")
            assert len(report_calls) == 1
            assert page.locator('.reader-directory button').count() == 5
            page.locator('.research-space-file', has_text='paper__markdown.md').click()
            assert '# Parsed paper' in page.locator('.research-space-editor-content').inner_text()
            page.locator('.research-space-file', has_text='paper__figure-01.png').click()
            page.locator('.research-space-editor-content img').wait_for()
            page.locator('.research-space-file', has_text='paper__table-01.md').click()
            assert '| A | B |' in page.locator('.research-space-editor-content').inner_text()
            state = page.request.get(base + '/api/workspace').json()
            stored = {entry['name']: entry for entry in state['spaces'][0]['files']}
            assert len(stored) >= 5
            assert page.request.get(base + '/api/workspace/file?id=' + stored['paper__markdown.md']['id']).body() == b'# Parsed paper'
            page.reload(wait_until='domcontentloaded')
            page.locator('.research-space-file', has_text='paper__table-01.md').wait_for()
            with page.expect_file_chooser() as chooser:
                page.locator('[data-space-new-file]').click()
            chooser.value.set_files({'name': 'second.pdf', 'mimeType': 'application/pdf', 'buffer': b'%PDF-1.4\n%%EOF'})
            page.locator('.research-space-file', has_text='second__table-01.md').wait_for(timeout=30000)
            page.wait_for_function("document.querySelector('.analysis-parse-status').textContent.includes('分析完成：')")
            assert len(report_calls) == 2
            assert page.locator('.research-space-file', has_text='paper__table-01.md').count() == 1
            page.locator('#pdf-upload').set_input_files({'name': 'failed.pdf', 'mimeType': 'application/pdf', 'buffer': b'%PDF-1.4\n%%EOF'})
            page.locator('.analysis-parse-status[data-state="error"]').wait_for(timeout=30000)
            assert 'OCR 模型不可用' in page.locator('.analysis-parse-status').inner_text()
            page.get_by_role('button', name='移除 failed.pdf', exact=True).click()
            page.locator('.analysis-material-chip', has_text='failed.pdf').wait_for(state='detached')
            page.reload(wait_until='domcontentloaded')
            page.locator('.research-space-file', has_text='failed.pdf').wait_for()
            assert page.locator('.analysis-material-chip', has_text='failed.pdf').count() == 0
            page.on('dialog', lambda dialog: dialog.accept())
            page.locator('.research-space-file', has_text='failed.pdf').click(button='right')
            page.get_by_role('button', name='删除文件', exact=True).click()
            page.locator('.research-space-file', has_text='failed.pdf').wait_for(state='detached')
            page.reload(wait_until='domcontentloaded')
            page.locator('.research-space-file', has_text='paper.pdf').wait_for()
            assert page.locator('.research-space-file', has_text='failed.pdf').count() == 0
            fail_report[0] = True
            page.locator('[data-material-start]').click()
            page.wait_for_function("document.querySelector('.analysis-parse-status').textContent.includes('模型暂时不可用')")
            assert page.locator('[data-material-start]').is_enabled()
            fail_report[0] = False
            page.locator('[data-material-start]').click()
            page.wait_for_function("document.querySelector('.analysis-parse-status').textContent.includes('分析完成：')")
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown()
        server.server_close()


if __name__ == '__main__':
    configure_test_database()
    with tempfile.TemporaryDirectory(prefix='zhizhi-pdf-') as directory:
        path = Path(directory)
        check_parser(path)
        check_browser(path)
    print('PASS: MinerU artifacts, browser progress, saved files, preview, download, reload, failure reason')
