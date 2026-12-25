"""Task skills stay scoped, while saved preferences remain distinct from evidence."""
import unittest
from unittest.mock import patch

from src.shared.skill_loader import load_field_discussion_skill, load_field_matrix, load_task_skill
from src.feature_02_literature_analysis.feature_02_01_chat.task_skills import preference_context
from src.feature_02_literature_analysis.feature_02_01_chat.zhizhi_agent import run


class TaskSkillTests(unittest.TestCase):
    def test_named_skills_load_on_demand_and_reject_paths(self):
        paper_analysis = load_task_skill('paper_model_analysis')
        self.assertIn('辨别基线', paper_analysis)
        self.assertNotIn('通常约 40–80 字', paper_analysis)
        synthesis = load_field_discussion_skill('synthesize')
        self.assertIn('第一条判断直接回应议题', synthesis)
        self.assertNotIn('1–4 个具体的取证目标', synthesis)
        self.assertIn('独立复核一条判断', load_field_discussion_skill('review'))
        matrix = load_field_matrix()
        self.assertEqual(matrix['generation']['preferredLength'], [40, 80])
        self.assertNotIn(matrix['display']['scrollLabel'], synthesis)
        self.assertIn('不可直接比较', load_task_skill('experiment_comparability'))
        with self.assertRaises(ValueError):
            load_task_skill('../../.env')

    def test_only_explicit_preferences_enter_normal_chat(self):
        memories = [
            {'kind': 'goal', 'text': '研究目标是比较方法'},
            {'kind': 'preference', 'text': '回答先给结论'},
            {'kind': 'term', 'text': 'TAL 是时序动作定位'},
        ]
        self.assertIn('回答先给结论', preference_context(memories))
        self.assertNotIn('研究目标', preference_context(memories))
        self.assertNotIn('TAL', preference_context(memories))
        with patch('src.feature_02_literature_analysis.feature_02_01_chat.zhizhi_agent._complete',
                   return_value={'content': '你好。'}) as model:
            result = run('你好', {'documents': []}, [], root=None, space_id='', session_id='',
                         memories=memories, summary='旧对话' * 500,
                         route_override={'action': 'respond', 'query': ''})
        self.assertEqual(result['citations'], [])
        prompts = [entry['content'] for entry in model.call_args.args[0] if entry['role'] == 'system']
        self.assertTrue(any('回答先给结论' in item for item in prompts))
        self.assertTrue(any('较早会话摘要' in item and len(item) > 1200 for item in prompts))
        self.assertFalse(any('研究目标是比较方法' in item for item in prompts))


if __name__ == '__main__':
    unittest.main()
