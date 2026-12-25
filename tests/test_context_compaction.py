"""Token-pressure compaction keeps task state and source pointers."""
import os
import unittest
from unittest.mock import Mock, patch

from src.feature_02_literature_analysis.feature_02_01_chat.zhizhi_chat import compact_history


class ContextCompactionTests(unittest.TestCase):
    def test_short_history_does_not_call_model(self):
        history = [{'role': 'user', 'text': '你好'}, {'role': 'assistant', 'text': '你好'}]
        with patch('src.feature_02_literature_analysis.feature_02_01_chat.zhizhi_chat.requests.Session') as session:
            self.assertEqual(compact_history(history), ('', 0))
        session.assert_not_called()

    def test_long_old_messages_are_compressed_and_evidence_links_retained(self):
        history = [
            {'role': 'user', 'text': '请比较实验设置。' * 160},
            {'role': 'assistant', 'text': '现在按数据集整理。' * 160,
             'citations': [{'paperId': 'paper-a', 'page': 5, 'sourceUrl': '/api/uploads/a.pdf'}]},
        ] + [{'role': 'user', 'text': '继续'} for _ in range(6)]
        response = Mock()
        response.json.return_value = {'choices': [{'message': {'content': '研究目标：比较实验设置。\n当前阶段：整理材料。'}}]}
        session = Mock()
        session.post.return_value = response
        with patch.dict(os.environ, {'ORGANIZER_API_KEY': 'test', 'ORGANIZER_BASE_URL': 'https://example.test/v1',
                                      'ORGANIZER_MODEL': 'test-model'}), patch(
                'src.feature_02_literature_analysis.feature_02_01_chat.zhizhi_chat.requests.Session', return_value=session):
            summary, through = compact_history(history)
        self.assertEqual(through, 2)
        self.assertIn('研究目标', summary)
        self.assertIn('paper-a｜PDF第5页｜/api/uploads/a.pdf', summary)
        self.assertIn('仅供重新检索', summary)
        self.assertIn('当前阶段', session.post.call_args.kwargs['json']['messages'][0]['content'])

    def test_stage_transition_compacts_even_with_short_messages(self):
        history = [{'role': 'user', 'text': '研究目标', 'taskStage': '规划'},
                   {'role': 'assistant', 'text': '计划完成', 'taskStage': '规划'}] + [
                   {'role': 'assistant', 'text': '正在执行', 'taskStage': '逐篇研究'} for _ in range(6)]
        response = Mock()
        response.json.return_value = {'choices': [{'message': {'content': '研究目标：对比论文。当前阶段：逐篇研究。'}}]}
        session = Mock()
        session.post.return_value = response
        with patch.dict(os.environ, {'ORGANIZER_API_KEY': 'test', 'ORGANIZER_BASE_URL': 'https://example.test/v1',
                                      'ORGANIZER_MODEL': 'test-model'}), patch(
                'src.feature_02_literature_analysis.feature_02_01_chat.zhizhi_chat.requests.Session', return_value=session):
            _, through = compact_history(history)
        self.assertEqual(through, 2)
        self.assertIn('当前任务阶段：逐篇研究', session.post.call_args.kwargs['json']['messages'][1]['content'])


if __name__ == '__main__':
    unittest.main()
