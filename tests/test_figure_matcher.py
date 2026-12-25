"""Qwen caption embeddings must select the right MinerU image, not a PDF page."""

import json
import importlib.util
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from pg_test_util import configure_test_database

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.feature_02_literature_analysis.feature_02_02_paper_analysis.figure_matcher import rank_model_figures


class FigureMatcherTest(unittest.TestCase):
    def test_selects_model_diagram_and_excludes_table(self):
        with tempfile.TemporaryDirectory() as directory:
            parsed_dir = Path(directory)
            images = parsed_dir / 'images'
            images.mkdir()
            for name in ('accuracy.png', 'architecture.png', 'table.png'):
                (images / name).write_bytes(b'image')
            structured = {
                'pages': [
                    {'page_idx': 0, 'blocks': [
                        {'type': 'image', 'image_source': 'images/accuracy.png', 'captions': [{'content': 'Figure 1. Accuracy comparison on ImageNet.'}]},
                        {'type': 'table', 'image_source': 'images/table.png', 'captions': [{'content': 'Table 1. Model architecture results.'}]},
                    ]},
                    {'page_idx': 2, 'blocks': [
                        {'type': 'image', 'image_source': 'images/architecture.png', 'captions': [{'content': 'Figure 2. Architecture of the proposed network.'}]},
                    ]},
                ],
            }
            (parsed_dir / 'structured_content.json').write_text(json.dumps(structured), encoding='utf-8')

            def fake_post(_url, **kwargs):
                self.assertEqual(kwargs['json']['model'], 'qwen3-vl-embedding')
                contents = kwargs['json']['input']['contents']
                self.assertEqual(len(contents), 5)
                self.assertTrue(contents[1]['image'].startswith('data:image/png;base64,'))
                return type('Response', (), {
                    'ok': True,
                    'json': lambda self: {'output': {'embeddings': [
                        {'index': 4, 'embedding': [0.99, 0.01]},
                        {'index': 0, 'embedding': [1.0, 0.0]},
                        {'index': 1, 'embedding': [0.0, 1.0]},
                        {'index': 2, 'embedding': [0.0, 1.0]},
                        {'index': 3, 'embedding': [0.99, 0.01]},
                    ]}},
                })()

            with patch.dict('os.environ', {'EMBEDDING_API_KEY': 'test-key', 'EMBEDDING_MODEL': 'qwen3-vl-embedding'}), \
                    patch('src.feature_02_literature_analysis.feature_02_02_paper_analysis.figure_matcher.requests.post', side_effect=fake_post):
                result = rank_model_figures(parsed_dir, {'structuredContent': 'structured_content.json'}, '/api/parsed/doc')
            self.assertEqual(result['status'], 'matched')
            self.assertEqual(result['candidates'], 2)
            self.assertEqual(len(result['figures']), 1)
            self.assertEqual(result['figures'][0]['page'], 3)
            self.assertEqual(result['figures'][0]['url'], '/api/parsed/doc/images/architecture.png')

    def test_missing_key_never_claims_vector_match(self):
        with patch.dict('os.environ', {'EMBEDDING_API_KEY': '', 'DASHSCOPE_API_KEY': ''}):
            result = rank_model_figures(Path('.'), {}, '/api/parsed/doc')
        self.assertEqual(result['status'], 'unavailable')
        self.assertFalse(result['figures'])
        self.assertIn('未配置', result['reason'])

    def test_upload_endpoint_exposes_mineru_figure_and_reason(self):
        configure_test_database()
        spec = importlib.util.spec_from_file_location('figure_server_test', ROOT / 'serve_zhizhi.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module.ROOT = root
            module.UPLOAD_DIR = root / 'data' / 'uploads'
            module.PARSED_DIR = root / 'data' / 'parsed'
            module.UPLOAD_DIR.mkdir(parents=True)
            module.PARSED_DIR.mkdir(parents=True)
            from src.shared.auth import register, login, COOKIE_NAME
            register(root, '测试用户', 'figure@example.com', 'long-test-password')
            _, token = login(root, 'figure@example.com', 'long-test-password')
            cookie = f'{COOKIE_NAME}={token}'

            def fake_parse(_pdf, target):
                (target / 'images').mkdir(parents=True)
                (target / 'images' / 'diagram.png').write_bytes(b'image bytes')
                data = {'pages': [{'page_idx': 1, 'blocks': [{
                    'type': 'image', 'image_source': 'images/diagram.png',
                    'captions': [{'content': 'Figure 2. Architecture of the proposed model.'}],
                }]}]}
                (target / 'structured_content.json').write_text(json.dumps(data), encoding='utf-8')
                return {'status': 'completed', 'structuredContent': 'structured_content.json', 'assets': []}

            def fake_embedding(_url, **kwargs):
                self.assertEqual(kwargs['json']['model'], 'qwen3-vl-embedding')
                return type('Response', (), {
                    'ok': True,
                    'json': lambda self: {'output': {'embeddings': [
                        {'index': 0, 'embedding': [1.0, 0.0]},
                        {'index': 1, 'embedding': [0.99, 0.01]},
                        {'index': 2, 'embedding': [1.0, 0.0]},
                    ]}},
                })()

            server = ThreadingHTTPServer(('127.0.0.1', 0), module.ZhizhiHandler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                with patch.object(module, 'parse_pdf', side_effect=fake_parse), \
                        patch.object(module, 'analyze_pdf', return_value={'title': 'Paper', 'sections': {}, 'modelPages': [1]}), \
                        patch.dict('os.environ', {'EMBEDDING_API_KEY': 'test-key'}), \
                        patch('src.feature_02_literature_analysis.feature_02_02_paper_analysis.figure_matcher.requests.post', side_effect=fake_embedding):
                    request = urllib.request.Request(
                        f'http://127.0.0.1:{server.server_port}/api/upload',
                        data=b'%PDF-1.4\n%%EOF',
                        headers={'Content-Type': 'application/pdf', 'X-Filename': 'paper.pdf', 'Cookie': cookie},
                    )
                    record = json.load(urllib.request.urlopen(request))['document']
                self.assertEqual(record['modelFigureSelection']['status'], 'matched')
                self.assertEqual(record['modelFigures'][0]['page'], 2)
                self.assertIn('/images/diagram.png', record['modelFigures'][0]['url'])
                image_request = urllib.request.Request(f'http://127.0.0.1:{server.server_port}' + record['modelFigures'][0]['url'], headers={'Cookie': cookie})
                image = urllib.request.urlopen(image_request).read()
                self.assertEqual(image, b'image bytes')
            finally:
                server.shutdown()
                server.server_close()


if __name__ == '__main__':
    unittest.main()
