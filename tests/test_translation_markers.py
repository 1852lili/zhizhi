import unittest
from unittest.mock import Mock, patch

from src.shared.zhizhi_translation import _translate_cached


class TranslationMarkerTests(unittest.TestCase):
    def tearDown(self):
        _translate_cached.cache_clear()

    def test_terms_and_acronyms_are_restored_once(self):
        translator = Mock()
        translator.translate.return_value = 'zz term 0 zz（ZZTERM1ZZ）在 ZZTERM2ZZ 中应用'
        with patch('src.shared.zhizhi_translation._get_translator', return_value=translator):
            result = _translate_cached('Temporal action localization (TAL) is used in untrimmed videos.')
        self.assertEqual(result, '时序动作定位（TAL）在 未剪辑视频 中应用')
        self.assertEqual(translator.translate.call_count, 1)

    def test_damaged_marker_retries_original_sentence(self):
        translator = Mock()
        translator.translate.side_effect = ['ZZTERM0Z 的结果。', '时序动作定位的结果。']
        source = 'Results of temporal action localization.'
        with patch('src.shared.zhizhi_translation._get_translator', return_value=translator):
            self.assertEqual(_translate_cached(source), '时序动作定位的结果。')
        self.assertEqual(translator.translate.call_args.args, (source,))
