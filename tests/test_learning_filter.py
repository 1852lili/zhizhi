"""Keep one-off observations out of long-lived review candidates."""
import unittest

from src.feature_02_literature_analysis.feature_02_01_chat.self_improvement import _validated_lesson


class LearningFilterTests(unittest.TestCase):
    def validate(self, body, source, *, quote=None, reusable=True):
        return _validated_lesson({
            'kind': 'skill-evidence', 'body': body, 'quote': quote or source, 'reusable': reusable,
        }, [source])

    def test_does_not_turn_temporary_failure_into_reusable_guidance(self):
        self.assertIsNone(self.validate('始终从替代来源检索', '这次浏览器工具暂时不可用'))
        for rule in ('浏览器用不了。', 'OpenAlex 永远不可用', 'API always fails'):
            with self.subTest(rule=rule):
                self.assertIsNone(self.validate(rule, '以后查证时请从当前可用的来源取证'))

    def test_rejects_artifacts_and_scope_removed_from_quote(self):
        for rule in ('对 PR #128 采用特殊格式', '任务编号 ZH-2026', 'Traceback (most recent call last)'):
            with self.subTest(rule=rule):
                self.assertIsNone(self.validate(rule, rule))
        self.assertIsNone(self.validate('总是用表格', '仅本次，请用表格比较指标',
                                        quote='请用表格比较指标'))

    def test_allows_conditional_workflow_with_explicit_support(self):
        text = '以后检索超时时，先说明暂时不可用，再尝试可用的替代来源'
        self.assertEqual(self.validate(text, text), ('skill-evidence', text))
        self.assertIsNone(self.validate(text, text, reusable=False))
        self.assertIsNone(self.validate(text, '你好', quote=text))
