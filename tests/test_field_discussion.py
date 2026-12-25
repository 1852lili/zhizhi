import base64
import json
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from psycopg.types.json import Jsonb

import serve_zhizhi
from pg_test_util import configure_test_database
from src.shared import pg_storage
from src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion import discussion_graph as graph
from src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion import field_discussion as field
from src.feature_02_literature_analysis.feature_02_02_paper_analysis.zhizhi_research import build_report


def model_response(messages, *, disjoint_scope=False, **kwargs):
    payload = json.loads(messages[1]['content'])
    if 'modelPaper' in payload:
        evidence = payload['excerpts']
        ref = next(item['number'] for item in evidence if item['kind'] == 'text')
        prefix = payload['modelPaper']['id']
        value = {
            'baseline': {'text': '作者使用的基线', 'refs': [ref]},
            'nodes': [
                {'id': 'input', 'label': '片段输入', 'stage': 'input', 'refs': [ref]},
                {'id': 'encoder', 'label': f'{prefix} 特征提取', 'stage': 'extract', 'refs': [ref]},
                {'id': 'head', 'label': '分类预测头', 'stage': 'head', 'refs': [ref]},
                {'id': 'output', 'label': '分类输出', 'stage': 'output', 'refs': [ref]},
                {'id': 'missing', 'label': '不可用模块', 'stage': 'head', 'refs': [999]},
            ],
            'edges': [
                {'from': 'input', 'to': 'encoder', 'kind': 'flow', 'refs': [ref]},
                {'from': 'encoder', 'to': 'head', 'kind': 'branch', 'refs': [ref]},
                {'from': 'input', 'to': 'output', 'kind': 'skip', 'refs': [ref]},
            ],
            'changes': [{'kind': 'added', 'nodeId': 'encoder', 'text': '接入特征提取模块', 'refs': [ref]}],
            'figures': [item['number'] for item in evidence if item['kind'] == 'figure'],
        }
    elif 'modelReview' in payload:
        value = {'nodes': ['input', 'encoder', 'head', 'output'], 'edges': [0, 1], 'baseline': True, 'changes': [0],
                 'figures': payload['modelReview']['figures']}
    elif 'scopePapers' in payload:
        rows = []
        for paper in payload['scopePapers']:
            name = paper['paperId']
            source = next(item for item in paper['excerpts'] if 'THUMOS14' in item['text'])
            ref = source['number']
            datasets = ['THUMOS14', 'HACS', 'UncitedDataset'] if name == 'alpha' else [
                'ActivityNet' if disjoint_scope else 'THUMOS14',
            ]
            settings = [{
                'supervision': 'full' if name == 'alpha' else 'weak',
                'supervisionRef': ref, 'model': name.upper(), 'modelRef': ref,
                'datasets': [{'name': dataset, 'ref': ref} for dataset in datasets],
            }]
            if disjoint_scope and name == 'alpha':
                settings.append({**settings[0], 'supervision': 'weak',
                                 'datasets': [{'name': 'ActivityNet', 'ref': ref}]})
            rows.append({'paperId': name, 'path': ['计算机视觉', '视频分析', '时序动作定位'],
                         'taskRef': ref, 'settings': settings})
        value = {'papers': rows}
    elif 'claim' in payload:
        supported = payload['claim']['title'] != '归因待核查'
        value = {'supported': supported, 'reason': '复核完成'}
    elif 'evidence' in payload:
        evidence = payload['evidence']
        alpha = next(item['number'] for item in evidence if 'ablation isolates' in item['text'])
        beta = next(item['number'] for item in evidence if item['paperId'] == 'beta')
        common = {'boundary': '第二篇摘录仅覆盖方法描述。', 'kind': 'finding',
                  'scope': 'all', 'paperIds': ['alpha', 'beta'], 'refs': [alpha, beta]}
        value = {'claims': [
            {**common, 'title': '两篇证据的差异', 'finding': '第一篇有独立消融，第二篇仅核对到使用片段特征。'},
            {**common, 'title': '归因待核查', 'finding': '两篇都证明短动作受益。'},
            {**common, 'title': '越界引用', 'finding': '这条缺少第二篇引文。', 'refs': [alpha]},
        ], 'gaps': [{'question': '第二篇的短动作收益如何？', 'needed': '需要按动作长度分组的实验。',
                      'paperIds': ['beta']}]}
    elif len(messages) == 2:
        return {'content': '{"targets": ['}
    else:
        value = {'targets': [{'question': '消融能否独立归因？', 'papers': [
            {'paperId': 'alpha', 'terms': ['ablation isolates']}, {'paperId': 'beta', 'terms': ['clip features']},
        ]}]}
    return {'content': json.dumps(value)}


class FieldDiscussionTests(unittest.TestCase):
    def test_matrix_reuses_single_paper_text_and_its_own_citation(self):
        paper = {
            'id': 'alpha', 'title': 'Alpha', 'localPdfUrl': '/api/uploads/alpha.pdf',
            'organizedAnalysis': {'status': 'completed', 'sections': [{
                'id': 'limitation', 'text': '实验只覆盖一种数据分布[p3b2]。',
                'evidence': [{'id': 'p3b1', 'page': 3, 'text': 'Top1 accuracy 78.6'},
                             {'id': 'p3b2', 'page': 3, 'text': 'We evaluate on one data distribution.'}],
            }]},
        }
        sections = field._single_paper_cells(paper, field.load_field_matrix())
        report = {
            'papers': [{'id': 'alpha', 'title': 'Alpha', 'cells': {'limitation': [1]}},
                       {'id': 'beta', 'title': 'Beta', 'cells': {'limitation': [2]}}],
            'citations': [{'number': 1, 'text': 'Top1 accuracy 78.6'}, {'number': 2, 'text': 'Top1 accuracy 78.2'}],
            'synthesisStatus': 'unavailable',
        }
        view = field._matrix_view(report, {'alpha': {'singlePaperCells': sections}})
        self.assertEqual(view['rows'][0]['cells'][-1],
                         {'kind': 'single-paper', 'text': '实验只覆盖一种数据分布。', 'refs': [3]})
        self.assertEqual(view['citations'][-1]['text'], 'We evaluate on one data distribution.')
        self.assertEqual(view['rows'][1]['cells'][-1]['kind'], 'missing')

    def test_space_catalog_and_verified_discussion_across_sessions(self):
        configure_test_database()
        user = pg_storage.register('研讨用户', 'field@example.com', 'strong-password-123')
        owner = user['id']
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'data' / 'users' / owner
            uploads = root / 'data' / 'uploads'
            uploads.mkdir(parents=True)
            with pg_storage.connect() as db:
                for position, space in enumerate(('space-a', 'space-b')):
                    db.execute('INSERT INTO zz_spaces(owner_id,id,name,position) VALUES(%s,%s,%s,%s)',
                               (owner, space, space, position))
                for position, name in enumerate(('alpha', 'beta', 'pending')):
                    db.execute("""INSERT INTO zz_files(owner_id,id,space_id,name,folder,data,position)
                        VALUES(%s,%s,'space-a',%s,'原始资料',%s,%s)""",
                               (owner, name, name + '.pdf', b'PDF fixture', position))
                for position, name in enumerate(('alpha', 'beta')):
                    pdf = f'{position + 1:024x}.pdf'
                    (uploads / pdf).write_bytes(b'PDF fixture')
                    doc = {'id': 'upload:' + Path(pdf).stem, 'workspaceFileId': name, 'title': name,
                           'scope': 'PDF 可提取文本', 'localPdfUrl': f'/api/uploads/{pdf}',
                           'sections': {'method': {'text': f'{name} uses clip features.', 'page': position + 2}}}
                    scope_text = ('We evaluate fully supervised ALPHA on THUMOS14 and HACS for temporal action localization. '
                                  'We separately train weakly supervised ALPHA on ActivityNet.'
                                  if name == 'alpha' else
                                  'We evaluate weakly supervised BETA on THUMOS14 and ActivityNet for temporal action localization.')
                    if name == 'alpha':
                        parsed = root / 'data' / 'parsed' / Path(pdf).stem
                        parsed.mkdir(parents=True)
                        (parsed / 'structured.json').write_text(json.dumps({'pages': [
                            {'page_idx': 7, 'blocks': [{'type': 'text',
                             'content': 'Our ablation isolates the feature encoder on one split.'},
                             {'type': 'text', 'content': scope_text}]},
                        ]}), encoding='utf-8')
                        doc['parsedDocument'] = {'status': 'completed', 'structuredContent': 'structured.json'}
                    else:
                        doc['organizedAnalysis'] = {'sections': [{
                            'id': 'scope-fixture', 'evidence': [{'page': 4, 'text': scope_text}],
                        }]}
                    if name == 'alpha':
                        (parsed / 'architecture.png').write_bytes(base64.b64decode(
                            'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jhPcAAAAASUVORK5CYII='))
                        doc['organizedAnalysis'] = {'sections': [{
                            'id': 'method', 'media': [{'id': 'p8b1', 'page': 8, 'type': 'image',
                                'caption': 'Figure 1. Architecture of the proposed method.',
                                'url': f'/api/parsed/{Path(pdf).stem}/architecture.png'}],
                        }]}
                    db.execute("""INSERT INTO zz_sessions(owner_id,id,space_id,title,position,report)
                        VALUES(%s,%s,'space-a',%s,%s,%s)""",
                               (owner, name, name, position, Jsonb(build_report([doc]))))
                db.execute("""INSERT INTO zz_sessions(owner_id,id,space_id,title,position,report)
                    VALUES(%s,'unanalysed','space-a','新建会话',2,%s)""", (owner, Jsonb(None)))
                db.execute("INSERT INTO zz_workspace_state(owner_id,active_space,active_session) VALUES(%s,'space-a','alpha')",
                           (owner,))
            catalog = field.list_discussions(root, 'space-a')
            self.assertEqual([paper['ready'] for paper in catalog['papers']], [True, True, False])
            self.assertEqual(field.list_discussions(root, 'space-b')['papers'], [])
            with self.assertRaises(ValueError):
                field.start_discussion(root, 'space-a', '时间建模', ['alpha', 'pending'])
            with self.assertRaises(ValueError):
                field.start_discussion(root, 'space-b', '时间建模', ['alpha', 'beta'])
            with patch.object(graph, '_complete', side_effect=model_response) as model:
                job = field.start_discussion(root, 'space-a', '时间建模', ['alpha', 'beta'])
                for _ in range(60):
                    saved = field.get_discussion(root, 'space-a', job['id'])
                    if saved['status'] == 'finished':
                        break
                    time.sleep(.05)
                self.assertEqual(model.call_count, 6)
            self.assertEqual(saved['status'], 'finished')
            self.assertEqual(saved['result']['synthesisStatus'], 'partial')
            self.assertEqual(saved['matrix']['coverage'][1]['count'], 2)
            legacy = {**saved['result'], 'dimensions': {'method': '旧列名'}}
            self.assertEqual(field._matrix_view(legacy), saved['matrix'])
            discussion = saved['result']['deepDiscussion']
            self.assertEqual(discussion['answer']['title'], '两篇证据的差异')
            self.assertEqual(discussion['findings'], [])
            self.assertEqual(discussion['omittedClaims'], 2)
            scope = saved['result']['researchScope']
            self.assertEqual(scope['path'][-1], '时序动作定位')
            self.assertEqual([group['id'] for group in scope['groups']], ['full', 'weak'])
            self.assertTrue(saved['result']['citations'][1]['url'].endswith('#page=3'))
            self.assertTrue(saved['result']['citations'][2]['url'].endswith('#page=8'))
            with self.assertRaises(ValueError):
                field.get_discussion(root, 'space-b', job['id'])
            with self.assertRaises(ValueError):
                field.start_model_comparison(root, 'space-b', job['id'])
            self._check_browser(root)
            def broken_synthesis(messages, **kwargs):
                if 'evidence' in json.loads(messages[1]['content']):
                    raise RuntimeError('fixture provider unavailable')
                return model_response(messages, **kwargs)

            with patch.object(graph, '_complete', side_effect=broken_synthesis):
                failed_job = field.start_discussion(root, 'space-a', '失败仍保留矩阵', ['alpha', 'beta'])
                for _ in range(60):
                    failed = field.get_discussion(root, 'space-a', failed_job['id'])
                    if failed['status'] == 'finished':
                        break
                    time.sleep(.05)
            self.assertEqual(failed['result']['failedStage'], 'synthesizing')
            self.assertEqual(failed['result']['synthesisStatus'], 'unavailable')
            self.assertEqual(failed['result']['researchScope']['status'], 'ready')
            self.assertEqual(failed['matrix']['coverage'][1]['count'], 2)

    def _check_browser(self, root):
        from playwright.sync_api import expect, sync_playwright

        with (
            patch.object(serve_zhizhi, 'storage_root', return_value=root),
            patch.object(graph, '_complete',
                         side_effect=lambda messages, **kwargs: model_response(messages, disjoint_scope=True, **kwargs)),
            ThreadingHTTPServer(('127.0.0.1', 0), serve_zhizhi.ZhizhiHandler) as server,
            sync_playwright() as playwright,
        ):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                chrome = Path('C:/Program Files/Google/Chrome/Application/chrome.exe')
                browser = playwright.chromium.launch(executable_path=str(chrome) if chrome.is_file() else None)
                page = browser.new_page(viewport={'width': 1050, 'height': 780})
                page.route('**/api/translate-texts', lambda route: route.fulfill(
                    json={'translations': ['使用片段特征。'] * len(route.request.post_data_json['texts'])}))
                page.route('**/api/field-discussion?spaceId=space-a', lambda route: route.abort(), times=1)
                page.goto(f'http://127.0.0.1:{server.server_port}/#overview')
                page.locator('#auth-email').fill('field@example.com')
                page.locator('#auth-password').fill('strong-password-123')
                page.locator('#auth-submit').click()
                expect(page.locator('#field-material-summary')).to_have_text('材料加载失败')
                expect(page.locator('#field-status')).to_contain_text('暂时无法连接知知服务')
                page.get_by_role('button', name='重新加载研讨材料').click()
                expect(page.locator('#field-result h2')).to_have_text('时间建模')
                expect(page.locator('.field-session-overview')).to_have_count(0)
                page.set_viewport_size({'width': 1536, 'height': 840})
                left_panel = page.locator('.research-sidebar')
                right_panel = page.locator('.research-space-panel')
                expect(left_panel).to_be_visible()
                expect(right_panel).to_be_visible()
                for panel, ratio, toggle in ((left_panel, .1415, '[data-toggle-left]'),
                                             (right_panel, .2605, '[data-toggle-right]')):
                    width = panel.bounding_box()['width']
                    self.assertAlmostEqual(width / 1536, ratio, delta=.012)
                    page.locator(toggle).click()
                    expect(panel).to_be_hidden()
                    page.locator(toggle).click()
                    expect(panel).to_be_visible()
                    self.assertAlmostEqual(panel.bounding_box()['width'], width, delta=1)
                page.set_viewport_size({'width': 1050, 'height': 780})
                scope = page.get_by_role('region', name='3.1 研究范围')
                expect(scope.locator('.field-scope-layer h4')).to_have_text(['监督方式', '论文', '数据集'])
                expect(scope.locator('button[data-kind=paper]')).to_have_count(2)
                expect(scope.locator('button[data-kind=dataset]')).to_have_text(['THUMOS14', 'HACS'])
                expect(page.locator('#field-result > .field-scope + section .field-table-scroll')).to_be_visible()
                scope.get_by_role('button', name='THUMOS14', exact=True).click()
                expect(scope.locator('path[data-target=paper]:not(.is-muted)')).to_have_count(2)
                expect(scope.locator('path[data-target=dataset]:not(.is-muted)')).to_have_count(2)
                expect(scope.locator('path[d]')).to_have_count(5)
                scope.get_by_role('button', name='查看论文 B 的矩阵行').click()
                expect(page.locator('.field-table-scroll tr').filter(
                    has=page.get_by_role('rowheader', name='beta'))).to_be_focused()
                page.locator('#field-materials > summary').click()
                expect(page.locator('#field-papers input[value="pending"]')).to_be_disabled()
                page.locator('#field-papers input[value="alpha"]').check()
                page.locator('#field-papers input[value="beta"]').check()
                page.locator('#field-topic').fill('新的对比')
                page.locator('#field-form button').click()
                expect(page.locator('#field-result h2')).to_have_text('新的对比')
                expect(page.locator('#field-result')).to_contain_text('第一篇有独立消融')
                expect(scope.locator('button[data-kind=dataset]')).to_have_text([
                    'THUMOS14', 'HACS', 'ActivityNet',
                ])
                scope.get_by_role('button', name='THUMOS14', exact=True).click()
                expect(scope.locator('path[data-target=paper]:not(.is-muted)')).to_have_count(1)
                expect(scope.locator('path[data-target=dataset]:not(.is-muted)')).to_have_count(1)
                expect(scope.locator('button[data-kind=paper]')).to_have_count(2)
                scope.get_by_role('button', name='A · ALPHA alpha').click()
                expect(scope.locator('path[data-target=paper]:not(.is-muted)')).to_have_count(2)
                expect(scope.locator('.field-scope-record')).to_have_count(2)
                expect(page.locator('#field-result > .field-section > h3')).to_have_text([
                    '3.1 研究范围', '3.2 跨论文对比矩阵', '3.3 议题分析', '3.4 模型结构对照',
                ])
                page.get_by_role('button', name='跳到议题分析 ↓').click()
                expect(page.get_by_role('heading', name='3.3 议题分析')).to_be_focused()
                expect(page.locator('#field-result')).to_contain_text('第二篇的短动作收益如何？')
                expect(page.locator('#field-result')).not_to_contain_text('两篇都证明短动作受益')
                first_point = page.locator('.field-point').first
                first_point.locator('summary').click()
                expect(first_point.locator('a').first).to_have_attribute(
                    'href', '/api/uploads/000000000000000000000001.pdf#page=8')
                expect(first_point.locator('a').last).to_have_attribute(
                    'href', '/api/uploads/000000000000000000000002.pdf#page=3')
                expect(first_point.locator('.field-translation').first).to_have_text('使用片段特征。')
                expect(page.locator('.field-support')).not_to_have_attribute('open', '')
                matrix = page.locator('.field-table-scroll')
                expect(matrix).to_be_visible()
                expect(matrix.locator('thead th')).to_have_text([
                    '论文', '研究问题', '方法路线', '创新点与思路来源', '实验结果与结论', '局限与研究启发',
                ])
                expect(matrix.locator('td').filter(has_text='使用片段特征。').first).to_be_visible()
                preview = matrix.locator('tr').filter(has=page.get_by_role('rowheader', name='beta')).locator('.field-cell-excerpt')
                expect(preview).to_have_text('使用片段特征。')
                expect(preview).to_have_attribute('lang', 'zh-CN')
                expect(matrix.locator('.field-cell-caption').first).to_have_text('证据译文（节选）')
                expect(preview).not_to_contain_text('beta uses clip features.')
                preview.locator('..').locator('summary').click()
                expect(preview.locator('..').locator('blockquote')).to_have_text('beta uses clip features.')
                page.locator('.research-history-item').filter(has_text='beta').click()
                expect(page.locator('[data-workspace-nav="chat"]')).to_have_attribute('aria-current', 'page')
                page.locator('[data-workspace-nav="overview"]').click()
                expect(page.locator('#field-result h2')).to_have_text('新的对比')
                page.reload()
                expect(page.locator('#field-result h2')).to_have_text('新的对比')
                models = page.locator('#field-model-comparison')
                models.get_by_role('button', name='生成模型结构对照', exact=True).click()
                expect(models.locator('.field-model-lane')).to_have_count(2, timeout=12000)
                expect(models.locator('.field-model-stage-name')).to_have_text([
                    '输入', '特征提取', '特征处理与融合', '任务头', '输出',
                ])
                expect(models.locator('.field-model-stage-description')).to_have_count(5)
                expect(models.locator('.field-model-stage-key[data-stage=process]')).to_contain_text('FPN、注意力和门控')
                expect(models.locator('.field-model-graph > svg > path[d]')).to_have_count(4)
                expect(models.get_by_text('不可用模块')).to_have_count(0)
                expect(models.locator('.field-model-graph path[data-kind=branch]')).to_have_count(2)
                expect(models.locator('.field-model-graph path[data-kind=skip]')).to_have_count(0)
                first_model = models.locator('.field-model-lane').first
                first_model.get_by_role('button', name='片段输入').click()
                expect(first_model.locator('.field-model-detail a')).to_have_count(1)
                expect(models.locator('.field-model-node.is-aligned')).to_have_count(2)
                first_model.get_by_text('查看连线依据（2）').click()
                first_model.get_by_role('button', name='数据流 · 片段输入 → alpha 特征提取').click()
                expect(first_model.locator('.field-model-detail strong')).to_have_text('数据流 · 片段输入 → alpha 特征提取')
                first_model.get_by_text('查看论文原始结构图（1）').click()
                expect(first_model.locator('img')).to_have_attribute(
                    'src', '/api/parsed/000000000000000000000001/architecture.png')
                page.reload()
                expect(page.locator('#field-model-comparison .field-model-lane')).to_have_count(2)
                page.goto(f'http://127.0.0.1:{server.server_port}/#home')
                home = page.locator('#view-home')
                expect(home.get_by_role('heading', name='知之', exact=True)).to_be_visible()
                mark = home.locator('.home-brand-mark')
                expect(mark).to_be_visible()
                page.wait_for_function("document.querySelector('.home-brand-mark').naturalWidth > 0")
                stage = home.locator('.home-brand-stage').bounding_box()
                image = mark.bounding_box()
                self.assertAlmostEqual(stage['width'] / 2 + stage['x'], image['width'] / 2 + image['x'], delta=1)
                self.assertLess(stage['height'], 780 * .4)
                expect(home.locator('.home-feature')).to_have_count(3)
                home.get_by_role('link', name='开始领域研讨').click()
                expect(page.locator('#view-landscape')).to_be_visible()
                page.go_back()
                home.get_by_role('link', name='检索文献').click()
                expect(page.locator('#view-search')).to_be_visible()
                page.go_back()
                home.get_by_role('link', name='开始精读').click()
                expect(page.locator('.analysis-paper-stage')).to_be_visible()
            finally:
                server.shutdown()
