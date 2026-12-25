"""Exercise the field-workbench API, persistence, navigation and exports together."""
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import serve_zhizhi
from pg_test_util import configure_test_database
from src.feature_03_field_landscape import field_innovation
from src.feature_03_field_landscape import field_knowledge_graph
from src.feature_03_field_landscape import field_landscape
from src.feature_03_field_landscape import field_lineage
from src.feature_03_field_landscape import field_paper_cards
from src.feature_03_field_landscape import field_trends
from src.shared import pg_storage


def corpus():
    year = datetime.now(timezone.utc).year
    papers = [{'id': f'p{i}', 'title': f'Temporal Action Paper {i}', 'year': year - 4 + i % 5,
               'date': '', 'venue': 'Example Conference', 'venueType': 'conference', 'sourceUrl': f'https://example.org/p{i}',
               'abstract': 'Temporal attention improves boundary accuracy.', 'abstractSourceUrl': f'https://example.org/p{i}',
               'topics': ['Human Pose and Action Recognition'], 'citedByCount': i, 'sources': ['arXiv'], 'openAccessUrl': '', 'doi': '', 'arxivId': ''}
              for i in range(20)]
    return {'query': 'temporal action localization', 'retrievedAt': datetime.now(timezone.utc).isoformat(),
            'firstYear': year - 4, 'lastYear': year, 'papers': papers, 'yearlyCounts': {}, 'sources': ['arXiv']}


def extract_mock(messages, **kwargs):
    payload = json.loads(messages[1]['content'])
    cards = []
    for paper in payload['papers']:
        facts = {field: [] for field in field_paper_cards.FIELDS}
        for field, text in [('problem', '动作边界定位'), ('method', 'Temporal attention'), ('limitations', '需要验证短动作')]:
            facts[field].append({'text': text, 'quote': paper['abstract']})
        if 'Boundary refinement' in paper['abstract']:
            facts['method'].append({'text': 'Boundary refinement', 'quote': 'Boundary refinement'})
        cards.append({'paperId': paper['paperId'], 'facts': facts})
    return {'content': json.dumps({'cards': cards})}


def graph_mock(messages, **kwargs):
    payload = json.loads(messages[1]['content'])
    return {'content': json.dumps({'entities': [{'factId': fact['id'], 'label': fact['text']} for row in payload['papers'] for fact in row], 'relations': []})}


def trends_mock(messages, **kwargs):
    rows = json.loads(messages[1]['content'])['papers']
    earliest, latest = min(rows, key=lambda row: row['year']), max(rows, key=lambda row: row['year'])
    return {'content': json.dumps({'threads': [{'name': '动作边界技术', 'description': '跨年方法脉络',
        'milestones': [{'factId': row['facts'][0]['factId']} for row in [earliest, latest]]}]})}


def innovation_mock(task, payload, max_tokens):
    if task == 'field_innovation_candidates':
        rows = payload['papers'][:2]
        return {'candidates': [{**{key: '基于时序注意力的可验证研究方案' for key in field_innovation._FIELDS},
                               'evidenceIds': [row['facts'][0]['factId'] for row in rows],
                               'queries': ['temporal localization', 'boundary attention', 'video segmentation']}]}
    return {'comparisons': [{'paperId': payload['papers'][0]['paperId'], 'stance': 'partial',
                             'quote': payload['papers'][0]['abstract'], 'discussion': '存在时序注意力机制重合。'}], 'unresolved': ['需要核查全文实验']}


class FieldLandscapeWorkbenchTests(unittest.TestCase):
    def test_full_workbench_and_exports(self):
        from playwright.sync_api import expect, sync_playwright
        configure_test_database()
        user = pg_storage.register('研讨测试', 'landscape@example.com', 'strong-password-123')
        owner = user['id']
        with pg_storage.connect() as db:
            db.execute('INSERT INTO zz_spaces(owner_id,id,name,position) VALUES(%s,%s,%s,0)', (owner, 'space-a', '测试研究空间'))
            db.execute('INSERT INTO zz_workspace_state(owner_id,active_space) VALUES(%s,%s)', (owner, 'space-a'))
        fixture = corpus()
        fixture['papers'][1]['abstract'] += ' Boundary refinement based on Temporal Action Paper 0.'
        ids = [paper['id'] for paper in fixture['papers']]
        fixture['layers'] = {'analysisIds': ids, 'coreIds': ids, 'metadataCount': len(ids),
                             'abstractAvailable': len(ids), 'candidateSampleSize': len(ids)}
        settings = ('key', 'base', 'model')
        release_candidate = threading.Event()
        branches = ['边界建模', '频域建模', '知识蒸馏', '注意力机制', '扩散模型', '在线处理',
                    '时序特征', '训练策略', '上下文建模', '多模态学习', '开放词汇', '误差校正', '候选精细化']
        def lineage_mock(messages, **kwargs):
            payload = json.loads(messages[1]['content'])
            if payload['stage'] in ('discover', 'consolidate'):
                return {'content': json.dumps({'branches': [{'name': name, 'definition': name, 'terms': []} for name in branches]})}
            papers = payload['papers']
            return {'content': json.dumps({'lineage': [
                {'paperId': paper['paperId'], 'branch': branches[max(0, int(paper['paperId'][1:]) - 7)], 'focus': '时序注意力',
                 'innovation': '改善边界精度', 'quote': 'Temporal attention improves boundary accuracy.',
                 'baseline': {'name': 'Temporal Action Paper 0', 'quote': 'Boundary refinement based on Temporal Action Paper 0.'}
                 if paper['paperId'] == 'p1' else None} for paper in papers]})}
        def gated_innovation(task, payload, max_tokens):
            if task == 'field_innovation_candidates':
                release_candidate.wait(timeout=25)
            return innovation_mock(task, payload, max_tokens)
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(field_landscape, 'collect', return_value=fixture), \
             patch.object(field_landscape, '_settings', return_value=settings), \
             patch.object(field_landscape, '_complete', return_value={'content': json.dumps({'overview': '研究样本显示动作边界定位技术具有跨年份的研究证据。'})}), \
             patch.object(field_paper_cards, '_settings', return_value=settings), patch.object(field_paper_cards, '_complete', side_effect=extract_mock), \
             patch.object(field_knowledge_graph, '_settings', return_value=settings), patch.object(field_knowledge_graph, '_complete', side_effect=graph_mock), \
             patch.object(field_lineage, '_settings', return_value=settings), patch.object(field_lineage, '_complete', side_effect=lineage_mock), \
             patch.object(field_trends, '_settings', return_value=settings), patch.object(field_trends, '_complete', side_effect=trends_mock), \
             patch.object(field_innovation, '_settings', return_value=settings), patch.object(field_innovation, '_model', side_effect=gated_innovation), \
             patch.object(field_innovation, '_search', return_value=([], [{'source': 'arXiv', 'status': 'ok', 'count': 0}])), \
             ThreadingHTTPServer(('127.0.0.1', 0), serve_zhizhi.ZhizhiHandler) as server, sync_playwright() as playwright:
            root = Path(directory) / 'data' / 'users' / owner
            root.mkdir(parents=True)
            with patch.object(serve_zhizhi, 'storage_root', return_value=root):
                threading.Thread(target=server.serve_forever, daemon=True).start()
                chrome = Path('C:/Program Files/Google/Chrome/Application/chrome.exe')
                browser = playwright.chromium.launch(executable_path=str(chrome) if chrome.is_file() else None)
                page = browser.new_page(viewport={'width': 1440, 'height': 900}, accept_downloads=True)
                try:
                    page.goto(f'http://127.0.0.1:{server.server_port}/#landscape')
                    page.locator('#auth-email').fill('landscape@example.com')
                    page.locator('#auth-password').fill('strong-password-123')
                    page.locator('#auth-submit').click()
                    expect(page.locator('#landscape-space')).to_contain_text('测试研究空间')
                    page.locator('#landscape-topic').fill('temporal action localization')
                    page.get_by_role('button', name='开始研讨').click()
                    expect(page.locator('#landscape-status')).to_contain_text('正在识别研究缺口', timeout=20000)
                    expect(page.get_by_role('tab', name='趋势与脉络')).to_be_visible()
                    page.evaluate("location.hash = '#home'")
                    expect(page.locator('#view-home')).to_be_visible()
                    page.evaluate("location.hash = '#landscape'")
                    expect(page.locator('#view-landscape')).to_be_visible()
                    expect(page.locator('#landscape-status')).to_contain_text('正在识别研究缺口')
                    release_candidate.set()
                    expect(page.locator('#landscape-status')).to_contain_text('已完成', timeout=30000)
                    expect(page.locator('#landscape-progress li')).to_have_count(6)
                    expect(page.get_by_role('tab', name='领域概况')).to_have_attribute('aria-selected', 'true')
                    page.get_by_role('tab', name='趋势与脉络').click()
                    expect(page.get_by_role('heading', name='研究脉络与技术演进')).to_be_visible()
                    page.get_by_role('tab', name='知识图谱').click()
                    expect(page.locator('.lineage-root')).to_contain_text('20 篇论文')
                    expect(page.locator('.lineage-branch')).to_have_count(13)
                    self.assertTrue(page.evaluate("""() => {
                        const root = document.querySelector('.lineage-root').getBoundingClientRect();
                        const branches = [...document.querySelectorAll('.lineage-branch')].map(node => node.getBoundingClientRect());
                        return branches.some(node => node.bottom < root.top) &&
                            branches.some(node => node.top > root.bottom) &&
                            branches.some(node => node.right < root.left) &&
                            branches.some(node => node.left > root.right) &&
                            branches.every((a, i) => branches.slice(i + 1).every(b =>
                                a.right <= b.left || a.left >= b.right || a.bottom <= b.top || a.top >= b.bottom));
                    }"""))
                    page.get_by_role('button', name='展开全部分支', exact=True).click()
                    expect(page.locator('.lineage-paper')).to_have_count(20)
                    expect(page.locator('.lineage-branch-heading').first).to_contain_text('边界建模')
                    expect(page.locator('.lineage-edge.baseline-edge')).to_have_count(1)
                    self.assertIn(' C ', page.locator('.lineage-edge').first.get_attribute('d'))
                    page.get_by_label('连线样式', exact=True).select_option('straight')
                    self.assertIn(' L ', page.locator('.lineage-edge').first.get_attribute('d'))
                    page.get_by_label('搜索创新方法、论文标题或年份').fill('Paper 1')
                    expect(page.locator('.lineage-paper-title[title="Temporal Action Paper 1"]')).to_be_visible()
                    page.locator('.lineage-paper-title[title="Temporal Action Paper 1"]').click()
                    expect(page.locator('.lineage-detail')).to_contain_text('Temporal Action Paper 0')
                    page.get_by_role('button', name='全屏', exact=True).click()
                    expect(page.get_by_role('button', name='退出全屏', exact=True)).to_have_attribute('aria-pressed', 'true')
                    expect(page.locator('.lineage-detail')).to_be_visible()
                    page.get_by_role('button', name='退出全屏', exact=True).click()
                    expect(page.get_by_role('button', name='全屏', exact=True)).to_have_attribute('aria-pressed', 'false')
                    page.get_by_label('搜索创新方法、论文标题或年份').fill('')
                    page.get_by_role('button', name='重新归类', exact=True).click()
                    expect(page.locator('#landscape-status')).to_contain_text('已完成', timeout=20000)
                    page.get_by_role('button', name='展开全部分支', exact=True).click()
                    expect(page.locator('.lineage-paper')).to_have_count(20)
                    expect(page.get_by_label('实体类型')).to_be_visible()
                    page.get_by_label('实体类型').select_option('field')
                    expect(page.locator('.research-network-focus')).to_contain_text('temporal action localization')
                    expect(page.locator('.research-network-card')).to_have_count(12)
                    expect(page.locator('.research-network-card[data-kind="theme"]')).to_contain_text('人体姿态与动作识别')
                    page.get_by_label('科研关系连线样式').select_option('straight')
                    self.assertIn(' L ', page.locator('.research-network-edge').first.get_attribute('d'))
                    page.locator('.research-network-relation').first.click()
                    expect(page.locator('#landscape-group-graph .landscape-graph-evidence')).to_contain_text('依据')
                    page.locator('.research-network-node').first.click()
                    self.assertNotEqual(page.get_by_label('实体类型').input_value(), 'field')
                    page.get_by_label('实体类型').select_option('theme')
                    page.get_by_label('搜索科研实体').fill('人体姿态')
                    expect(page.locator('.research-network-focus')).to_contain_text('人体姿态与动作识别')
                    expect(page.locator('.research-network-focus')).to_have_attribute('title', 'Human Pose and Action Recognition')
                    page.get_by_role('tab', name='创新机会').click()
                    expect(page.get_by_text('相近工作核查（1 条）')).to_be_visible()
                    page.get_by_role('tab', name='技术分支').click()
                    expect(page.locator('#landscape-group-branches summary').first).to_contain_text('20 篇')
                    page.get_by_role('tab', name='核心文献').click()
                    expect(page.locator('#landscape-group-papers .landscape-thread')).to_have_count(20)
                    filter_input = page.get_by_label('搜索纳入论文')
                    filter_input.fill('Paper 19')
                    expect(page.locator('#landscape-group-papers .landscape-panel').last.locator('.landscape-paper:visible')).to_have_count(1)
                    with page.expect_download() as report_download:
                        page.get_by_role('button', name='导出研讨报告').click()
                    content = report_download.value.path().read_text(encoding='utf-8')
                    self.assertIn('科研本体与知识图谱', content)
                    self.assertIn('Temporal Action Paper 19', content)
                    self.assertIn('摘要', content)
                    with page.expect_download() as data_download:
                        page.get_by_role('button', name='导出完整数据').click()
                    exported = json.loads(data_download.value.path().read_text(encoding='utf-8'))
                    self.assertEqual(len(exported['result']['paperCards']), 20)
                    self.assertEqual(len(exported['result']['innovation']['candidates']), 1)
                    saved_id = page.locator('#landscape-records').input_value()
                    page.reload()
                    expect(page.locator('#landscape-status')).to_contain_text('已完成')
                    self.assertEqual(page.locator('#landscape-records').input_value(), saved_id)
                finally:
                    release_candidate.set()
                    browser.close()
                    server.shutdown()
