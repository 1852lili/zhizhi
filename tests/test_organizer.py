import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.feature_02_literature_analysis.feature_02_02_paper_analysis.organizer import organize, SECTIONS, _generate_guided_points, _group_split_tables, _load_review_skill, _caption_translation_valid, _subcaption_translation_valid, _validate_guided_points


class OrganizerTest(unittest.TestCase):
    def test_bad_guided_point_does_not_remove_valid_points(self):
        sections = [{'id': key, 'evidenceIds': ['p1b0']} for key in ('problem', 'experiment')]
        evidence = {'p1b0': {'id': 'p1b0', 'page': 1, 'text': 'Reported result in the paper.'}}
        point = {'heading': '表明什么？', 'observation': '论文报告了结果。',
                 'interpretation': '适用范围限于当前实验。',
                 'references': [{'id': 'p1b0', 'quote': 'inexact text'}]}
        bad = {**point, 'references': [{'id': 'invented'}]}
        response = type('Response', (), {'ok': True, 'json': lambda self: {
            'choices': [{'message': {'content': json.dumps({'problem': [bad, point], 'experiment': [point]})}}]}})()
        with patch('requests.Session.post', return_value=response):
            import requests
            result = _generate_guided_points(requests.Session(), 'https://example.invalid', {}, 'test',
                                             sections, evidence, {})
        self.assertEqual(len(result['problem']), 1)
        self.assertEqual(len(result['experiment']), 1)
        self.assertEqual(result['problem'][0]['references'][0]['excerpt'], 'Reported result in the paper.')

    def test_guided_references_use_server_pages_and_verified_original_text(self):
        evidence = {'p3b1': {'page': 3, 'text': 'Before. Increased from 15 GB\nto 34 GB. After.'}}
        media = {'p13b2': {'page': 13, 'type': 'table'}}
        point = {'heading': '显存代价有多大？', 'observation': '增加到 34 GB。',
                 'interpretation': '提高分辨率在该设置下消耗更多显存。',
                 'references': [{'id': 'p3b1', 'page': 99, 'quote': 'Increased from 15 GB to 34 GB.'},
                                {'id': 'p13b2', 'page': 99}]}
        section = {'id': 'problem', 'guidedPoints': [point]}
        refs = _validate_guided_points(section, evidence, media)[0]['references']
        self.assertEqual(refs[0], {'id': 'p3b1', 'type': 'text', 'page': 3, 'before': 'Before. ',
                                   'quote': 'Increased from 15 GB to 34 GB.', 'after': ' After.'})
        self.assertEqual(refs[1], {'id': 'p13b2', 'type': 'table', 'page': 13})
        point['references'][0]['quote'] = 'Increased from 15 GB to 35 GB.'
        with self.assertRaisesRegex(ValueError, '逐字'):
            _validate_guided_points(section, evidence, media)
        excerpt = _validate_guided_points(section, evidence, media, allow_excerpt=True)[0]['references'][0]
        self.assertEqual(excerpt, {'id': 'p3b1', 'type': 'text', 'page': 3,
                                   'excerpt': 'Before. Increased from 15 GB to 34 GB. After.'})

    def test_focused_analysis_keeps_initial_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); doc = root / ('c' * 24); doc.mkdir()
            (doc / 'parse_manifest.json').write_text(json.dumps({'structuredContent': 'content.json'}))
            (doc / 'content.json').write_text(json.dumps({'pages': [{'page_idx': 0, 'blocks': [
                {'type': 'text', 'content': 'The method uses attention to process sequences.'}]}]}))
            original = doc / 'organized_analysis.json'
            original.write_text('initial analysis', encoding='utf-8')
            sections = [{'id': sid, 'text': '原文分析', 'evidenceIds': ['p1b0'],
                         'mediaIds': [], 'hypotheses': []} for sid, _ in SECTIONS]
            response = type('Response', (), {'ok': True, 'json': lambda self: {
                'choices': [{'message': {'content': json.dumps({'sections': sections})}}]}})()
            with patch.dict('os.environ', {'ORGANIZER_API_KEY': 'test',
                                           'ORGANIZER_BASE_URL': 'https://example.invalid/v1',
                                           'FIGURE_VERIFY_ENABLED': '0'}), patch('requests.Session.post', return_value=response):
                result = organize({'id': 'upload:' + 'c' * 24}, root,
                                  focus_question='请重新深入分析方法')
            self.assertEqual(original.read_text(encoding='utf-8'), 'initial analysis')
            self.assertIn('organized_analysis_focus_', result['url'])
            self.assertEqual(result['focusQuestion'], '请重新深入分析方法')

    def test_review_skill_loaded_and_caption_number_checked(self):
        self.assertIn('组合表', _load_review_skill())
        self.assertTrue(_caption_translation_valid('Fig. 2: Pipeline', '图 2：方法流程'))
        self.assertFalse(_caption_translation_valid('Fig. 2: Pipeline', '费格 2：方法流程'))
        self.assertFalse(_caption_translation_valid('Table 1: Ablation', '表 2：消融实验'))

    def test_three_aligned_subtables_share_numbered_caption(self):
        blocks = [{'type': 'text', 'content': '**Table 1.** Experimental factors.', 'bbox': [.1, .3, .9, .5]}]
        for left in (.14, .42, .70):
            blocks.append({'type': 'table', 'bbox': [left, .61, left + .18, .69]})
        media = [{'id': f'p3b{i}', 'type': 'table', 'caption': ''} for i in (1, 2, 3)]
        _group_split_tables([{'page_idx': 2, 'blocks': blocks}], media)
        self.assertEqual({m['groupId'] for m in media}, {'p3table1'})
        self.assertTrue(all(m['groupCaption'].startswith('Table 1.') for m in media))

    def test_split_subtable_descriptions_are_joined_by_column(self):
        blocks = [
            {'type': 'text', 'content': '**Table 1.** Experimental factors.', 'bbox': [.1, .32, .9, .51]},
            {'type': 'text', 'content': '(a) Spatial video resolution (SVR) analysis. The', 'bbox': [.14, .525, .28, .568]},
            {'type': 'text', 'content': 'backbone is Swin-T with the first 2 stages frozen.', 'bbox': [.14, .569, .32, .609]},
            {'type': 'table', 'bbox': [.14, .613, .37, .693]},
            {'type': 'paragraph_title', 'content': '(b) Studying the backbone complexity. The first 2 stages are', 'bbox': [.42, .525, .61, .597]},
            {'type': 'text', 'content': 'frozen.', 'bbox': [.42, .598, .48, .609]},
            {'type': 'table', 'bbox': [.42, .613, .65, .693]},
            {'type': 'text', 'content': '(c) The number of frozen backbone stages (FBS).', 'bbox': [.7, .525, .87, .609]},
            {'type': 'table', 'bbox': [.7, .613, .89, .693]},
        ]
        media = [{'id': f'p3b{i}', 'type': 'table', 'caption': ''} for i in (3, 6, 8)]
        _group_split_tables([{'page_idx': 2, 'blocks': blocks}], media)
        self.assertEqual(media[0]['subCaption'], '(a) Spatial video resolution (SVR) analysis. The backbone is Swin-T with the first 2 stages frozen.')
        self.assertEqual(media[1]['subCaption'], '(b) Studying the backbone complexity. The first 2 stages are frozen.')
        self.assertEqual(media[2]['subCaption'], '(c) The number of frozen backbone stages (FBS).')
        self.assertFalse(_subcaption_translation_valid(media[0]['subCaption'], '(a) 空间视频分辨率分析。那个'))
        self.assertFalse(_subcaption_translation_valid(media[0]['subCaption'], '(a) 空间视频分辨率分析。骨干网络采用 Swin-T，前 2 个阶段被冻结。'))
        self.assertTrue(_subcaption_translation_valid(media[0]['subCaption'], '(a) 空间视频分辨率（SVR）分析。骨干网络采用 Swin-T，并冻结前 2 个阶段。'))

    def test_invalid_references_repaired_and_unassigned_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); doc = root / ('a' * 24); doc.mkdir()
            (doc / 'parse_manifest.json').write_text(json.dumps({'structuredContent': 'content.json'}))
            (doc / 'content.json').write_text(json.dumps({'pages': [{'page_idx': 0, 'blocks': [{'type': 'text', 'content': 'Paper evidence'}, {'type': 'table', 'content': '| A | B |', 'captions': [{'content': 'Table 1: Results.'}]}]}]}))
            sections = [{'id': sid, 'text': '原文分析', 'evidenceIds': ['p1b0'], 'mediaIds': [], 'hypotheses': []} for sid, _ in SECTIONS]
            bad = json.loads(json.dumps(sections)); bad[0]['mediaIds'] = ['invented']
            def response(value):
                return type('Response', (), {'ok': True, 'json': lambda self: {'choices': [{'message': {'content': json.dumps({'sections': value})}}]}})()
            with patch.dict('os.environ', {'ORGANIZER_API_KEY': 'test', 'ORGANIZER_BASE_URL': 'https://example.invalid/v1'}), patch('src.feature_02_literature_analysis.feature_02_02_paper_analysis.organizer.translate_texts', return_value=['表 1：结果']) as translator, patch('requests.Session.post', side_effect=[response(bad), response(sections)]) as call:
                result = organize({'id': 'upload:' + 'a' * 24}, root)
            self.assertEqual(call.call_count, 2)
            translator.assert_called_once_with(['Table 1: Results.'])
            self.assertIn('captionZhDraft', call.call_args_list[0].kwargs['json']['messages'][1]['content'])
            self.assertEqual(result['unassignedMediaIds'], ['p1b1'])
            self.assertEqual(len(result['sections']), 5)
            self.assertTrue((doc / 'organized_analysis.json').is_file())
            self.assertTrue((doc / 'content.json').is_file())

    def test_agent_repairs_incomplete_subcaption_before_display(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); doc = root / ('b' * 24); doc.mkdir()
            blocks = [
                {'type': 'text', 'content': 'Table 1. Experiments.', 'bbox': [.1, .3, .9, .5]},
                {'type': 'text', 'content': '(a) Spatial video resolution analysis. The', 'bbox': [.14, .525, .30, .56]},
                {'type': 'text', 'content': 'backbone is Swin-T with the first 2 stages frozen.', 'bbox': [.14, .562, .33, .60]},
                {'type': 'table', 'bbox': [.14, .613, .37, .69], 'content': '| A | B |'},
                {'type': 'text', 'content': '(b) Backbone complexity.', 'bbox': [.42, .525, .60, .60]},
                {'type': 'table', 'bbox': [.42, .613, .65, .69], 'content': '| A | B |'},
            ]
            (doc / 'parse_manifest.json').write_text(json.dumps({'structuredContent': 'content.json'}))
            (doc / 'content.json').write_text(json.dumps({'pages': [{'page_idx': 0, 'blocks': blocks}]}))
            sections = [{'id': sid, 'text': '原文分析', 'evidenceIds': ['p1b0'], 'mediaIds': ['p1b3'] if sid == 'experiment' else [], 'hypotheses': []} for sid, _ in SECTIONS]
            first = {'sections': sections, 'mediaReview': [{'id': 'p1b3', 'captionZh': '表 1：实验。', 'subCaptionZh': '(a) 空间视频分辨率分析。那个', 'issues': []}]}
            second = {'translations': [
                {'id': 'p1b3', 'text': '(a) 空间视频分辨率分析。骨干网络采用 Swin-T，前 2 个阶段被冻结。'},
                {'id': 'p1b5', 'text': '(b) 骨干网络复杂度。'},
            ]}
            def response(value):
                return type('Response', (), {'ok': True, 'json': lambda self: {'choices': [{'message': {'content': json.dumps(value)}}]}})()
            with patch.dict('os.environ', {'ORGANIZER_API_KEY': 'test', 'ORGANIZER_BASE_URL': 'https://example.invalid/v1'}), patch('src.feature_02_literature_analysis.feature_02_02_paper_analysis.organizer.translate_texts', return_value=['表 1：实验。', '(a) 残缺', '(b) 残缺']), patch('requests.Session.post', side_effect=[response(first), response(second)]) as calls:
                result = organize({'id': 'upload:' + 'b' * 24}, root)
            self.assertEqual(calls.call_count, 2)
            self.assertIn('stages frozen', calls.call_args_list[0].kwargs['json']['messages'][1]['content'])
            self.assertEqual(result['sections'][3]['media'][0]['subCaptionReview']['status'], 'checked')
            self.assertIn('前 2 个阶段被冻结', result['sections'][3]['media'][0]['subCaptionZh'])

    def test_agent_chooses_final_caption_even_when_draft_was_wrong(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); doc = root / ('d' * 24); doc.mkdir()
            (doc / 'parse_manifest.json').write_text(json.dumps({'structuredContent': 'content.json'}))
            (doc / 'content.json').write_text(json.dumps({'pages': [{'page_idx': 0, 'blocks': [
                {'type': 'text', 'content': 'Temporal action detection results.'},
                {'type': 'image', 'image_source': 'fig.png',
                 'captions': [{'content': 'Fig. 1. Temporal action detection results.'}]}
            ]}]}))
            (doc / 'fig.png').write_bytes(b'png')
            sections = [{'id': sid, 'text': '原文分析', 'evidenceIds': ['p1b0'],
                         'mediaIds': ['p1b1'] if sid == 'experiment' else [], 'hypotheses': []}
                        for sid, _ in SECTIONS]
            result_payload = {'sections': sections, 'mediaReview': [{
                'id': 'p1b1', 'captionZh': '图 1：时序动作检测结果。',
                'issues': ['本地草稿误译为电力动车组']}]}
            response = type('Response', (), {'ok': True, 'json': lambda self: {
                'choices': [{'message': {'content': json.dumps(result_payload)}}]}})()
            with patch.dict('os.environ', {'ORGANIZER_API_KEY': 'test',
                                           'ORGANIZER_BASE_URL': 'https://example.invalid/v1',
                                           'FIGURE_VERIFY_ENABLED': '0'}), patch(
                                               'src.feature_02_literature_analysis.feature_02_02_paper_analysis.organizer.translate_texts',
                                               return_value=['图 1：电力动车组结果。']), patch(
                                               'requests.Session.post', return_value=response) as call:
                result = organize({'id': 'upload:' + 'd' * 24}, root)
            media = result['sections'][3]['media'][0]
            self.assertEqual(media['captionZh'], '图 1：时序动作检测结果。')
            self.assertEqual(media['captionReview']['status'], 'checked')
            self.assertNotIn('电力动车组', json.dumps(result, ensure_ascii=False))
            self.assertNotIn('草稿翻译', json.dumps(result, ensure_ascii=False))
            self.assertEqual(call.call_count, 1)

    def test_invalid_final_caption_is_retranslated_by_model_not_draft(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); doc = root / ('e' * 24); doc.mkdir()
            (doc / 'parse_manifest.json').write_text(json.dumps({'structuredContent': 'content.json'}))
            (doc / 'content.json').write_text(json.dumps({'pages': [{'page_idx': 0, 'blocks': [
                {'type': 'text', 'content': 'Model diagram.'},
                {'type': 'image', 'image_source': 'fig.png',
                 'captions': [{'content': 'Fig. 2. Model diagram.'}]}
            ]}]}))
            (doc / 'fig.png').write_bytes(b'png')
            sections = [{'id': sid, 'text': '原文分析', 'evidenceIds': ['p1b0'],
                         'mediaIds': ['p1b1'] if sid == 'method' else [], 'hypotheses': []}
                        for sid, _ in SECTIONS]
            answers = [
                {'sections': sections, 'mediaReview': [{'id': 'p1b1', 'captionZh': '费格 2：错误译文', 'issues': []}]},
                {'translations': [{'id': 'p1b1', 'text': '图 2：模型结构图。'}]},
            ]
            def response(payload):
                return type('Response', (), {'ok': True, 'json': lambda self: {
                    'choices': [{'message': {'content': json.dumps(payload)}}]}})()
            with patch.dict('os.environ', {'ORGANIZER_API_KEY': 'test',
                                           'ORGANIZER_BASE_URL': 'https://example.invalid/v1',
                                           'FIGURE_VERIFY_ENABLED': '0'}), patch(
                                               'src.feature_02_literature_analysis.feature_02_02_paper_analysis.organizer.translate_texts',
                                               return_value=['图 2：电力动车组图。']), patch(
                                               'requests.Session.post', side_effect=[response(x) for x in answers]) as call:
                result = organize({'id': 'upload:' + 'e' * 24}, root)
            media = result['sections'][1]['media'][0]
            self.assertEqual(media['captionZh'], '图 2：模型结构图。')
            self.assertEqual(media['captionReview']['status'], 'checked')
            self.assertEqual(call.call_count, 2)


if __name__ == '__main__':
    unittest.main()
