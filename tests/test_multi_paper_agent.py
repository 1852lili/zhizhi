"""Verify graph fan-out, paper isolation, and citation validation without network calls."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.feature_02_literature_analysis.agent_graph import build_graph
from src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research import run_research


class MultiPaperAgentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.report = {'documents': [
            {'id': 'paper-a', 'title': 'Paper A', 'sections': {}},
            {'id': 'paper-b', 'title': 'Paper B', 'sections': {}},
            {'id': 'paper-c', 'title': 'Paper C', 'sections': {}},
        ]}

    def tearDown(self):
        self.temp.cleanup()

    def test_selected_papers_are_researched_independently_and_both_cited(self):
        calls = []
        summaries = []

        def model(messages, *, choice='auto', **kwargs):
            if isinstance(choice, dict):
                if choice['function']['name'] == 'review_comparison':
                    return {'tool_calls': [{'function': {'name': 'review_comparison', 'arguments':
                        json.dumps({'supported': True, 'issues': ''})}}]}
                if choice['function']['name'] == 'submit_paper_findings':
                    payload = json.loads(messages[1]['content'])
                    calls.append(payload['paper'])
                    return {'tool_calls': [{'function': {'name': 'submit_paper_findings', 'arguments':
                        json.dumps({'status': 'completed', 'claims': [
                            {'claim': '该论文使用一种方法', 'evidence_numbers': [1]}],
                            'evidence_gaps': ''})}}]}
                return {'tool_calls': [{'function': {'name': 'plan_comparison', 'arguments':
                    json.dumps({'paper_ids': ['paper-a', 'paper-b'], 'aspects': ['方法']})}}]}
            payload = json.loads(messages[1]['content'])
            summaries.extend(item['claims'][0]['evidenceNumbers'] for item in payload['perPaperFindings'])
            return {'content': '两篇论文采用不同方法：A[1]，B[2]。'}

        def find(root, space, session, question, paper_id):
            return ([{'paperId': paper_id, 'title': {'paper-a': 'Paper A', 'paper-b': 'Paper B'}[paper_id],
                      'text': '此论文的方法原文', 'page': 3, 'section': 'method', 'sourceUrl': '/paper.pdf'}], 'keyword')

        with patch('src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research._complete', side_effect=model), patch(
                'src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research.sync') as sync, patch(
                'src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research.search', side_effect=find) as search:
            result = run_research('比较 A 和 B 的方法', self.report, root=Path(self.temp.name),
                                  space_id='space-1', session_id='session-1')
        self.assertEqual(result['agent'], 'multi-paper-research')
        self.assertEqual({item['paperId'] for item in result['citations']}, {'paper-a', 'paper-b'})
        self.assertEqual(set(calls), {'Paper A', 'Paper B'})
        self.assertEqual(summaries, [[1], [2]])
        self.assertEqual(search.call_count, 2)
        sync.assert_called_once()

    def test_invalid_or_one_paper_citation_is_not_delivered(self):
        def model(messages, *, choice='auto', **kwargs):
            if isinstance(choice, dict):
                if choice['function']['name'] == 'submit_paper_findings':
                    return {'tool_calls': [{'function': {'name': 'submit_paper_findings', 'arguments':
                        json.dumps({'status': 'completed', 'claims': [
                            {'claim': '方法', 'evidence_numbers': [1]}], 'evidence_gaps': ''})}}]}
                return {'tool_calls': [{'function': {'name': 'plan_comparison', 'arguments':
                    json.dumps({'paper_ids': ['paper-a', 'paper-b'], 'aspects': []})}}]}
            payload = json.loads(messages[1]['content'])
            return {'content': '单篇证据[1]。'}

        def find(root, space, session, question, paper_id):
            return ([{'paperId': paper_id, 'title': paper_id, 'text': '方法', 'page': 1}], 'keyword')

        with patch('src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research._complete', side_effect=model), patch(
                'src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research.sync'), patch(
                'src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research.search', side_effect=find):
            result = run_research('比较方法', self.report, root=Path(self.temp.name),
                                  space_id='space-1', session_id='session-1')
        self.assertEqual(result['citations'], [])
        self.assertIn('没有形成通过原文复核', result['answer'])

    def test_unsupported_synthesis_is_rejected_after_revision(self):
        def model(messages, *, choice='auto', **kwargs):
            if isinstance(choice, dict):
                if choice['function']['name'] == 'review_comparison':
                    return {'tool_calls': [{'function': {'name': 'review_comparison', 'arguments':
                        json.dumps({'supported': False, 'issues': '实验结果没有原文支持'})}}]}
                if choice['function']['name'] == 'submit_paper_findings':
                    return {'tool_calls': [{'function': {'name': 'submit_paper_findings', 'arguments':
                        json.dumps({'status': 'completed', 'claims': [
                            {'claim': '方法', 'evidence_numbers': [1]}], 'evidence_gaps': ''})}}]}
                return {'tool_calls': [{'function': {'name': 'plan_comparison', 'arguments':
                    json.dumps({'paper_ids': ['paper-a', 'paper-b'], 'aspects': ['方法']})}}]}
            return {'content': 'A 优于 B[1][2]。'}

        def find(root, space, session, question, paper_id):
            return ([{'paperId': paper_id, 'title': paper_id, 'text': '只描述方法，未给出结果', 'page': 1}], 'keyword')

        with patch('src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research._complete', side_effect=model), patch(
                'src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research.sync'), patch(
                'src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research.search', side_effect=find):
            result = run_research('比较方法和效果', self.report, root=Path(self.temp.name),
                                  space_id='space-1', session_id='session-1')
        self.assertEqual(result['citations'], [])
        self.assertIn('没有形成通过原文复核', result['answer'])

    def test_master_hands_comparison_to_research_without_changing_upload_flow(self):
        handoff = {'tool_calls': [{'function': {'name': 'handoff', 'arguments':
            json.dumps({'agent': 'multi_paper', 'paper_id': ''})}}]}
        with patch('src.feature_02_literature_analysis.agent_graph._complete', return_value=handoff), patch(
                'src.feature_02_literature_analysis.agent_graph.run_research', return_value={
                    'answer': '比较结果[1][2]', 'citations': [], 'agent': 'multi-paper-research'}) as research, patch(
                'src.feature_02_literature_analysis.agent_graph.chat_agent') as chat:
            output = build_graph().invoke({'event': 'chat', 'question': '比较两篇论文',
                'recent_messages': [], 'history_count': 0},
                context={'report': self.report, 'root': Path(self.temp.name),
                         'space_id': 'space-1', 'session_id': 'session-1'})
        self.assertEqual(output['result']['handoff'], 'multi_paper')
        research.assert_called_once()
        chat.assert_not_called()

    def test_planner_cannot_select_paper_outside_current_session(self):
        forged = {'tool_calls': [{'function': {'name': 'plan_comparison', 'arguments':
            json.dumps({'paper_ids': ['paper-a', 'another-users-paper'], 'aspects': ['方法']})}}]}
        with patch('src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research._complete', return_value=forged), patch(
                'src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research.sync') as sync:
            with self.assertRaisesRegex(RuntimeError, '规划结果无效'):
                run_research('比较论文', self.report, root=Path(self.temp.name),
                             space_id='space-1', session_id='session-1')
        sync.assert_not_called()


if __name__ == '__main__':
    unittest.main()
