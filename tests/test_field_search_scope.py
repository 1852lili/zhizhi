import unittest
from unittest.mock import patch
from datetime import datetime, timezone

from src.feature_03_field_landscape import relevance_screener as scope
from src.feature_03_field_landscape.paper_ranker import PaperRanker
from src.feature_03_field_landscape.field_landscape import collect


class SearchScopeTests(unittest.TestCase):
    def test_chinese_topic_only_sends_english_queries(self):
        from src.feature_03_field_landscape import search_workflow as workflow

        topic = '时序动作定位'
        plan = {'query': 'temporal action localization', 'variants': [topic, 'video 动作', 'action detection'], 'scope': topic}
        with (patch.object(workflow.query_optimizer, '_settings', return_value=('key', 'base', 'model')),
              patch.object(workflow.query_optimizer, '_ask', return_value=plan),
              patch.object(workflow.paper_sources, 'openaire', return_value=[]) as openaire,
              patch.object(workflow.paper_sources, 'crossref', return_value=[]) as crossref,
              patch.object(workflow.paper_sources, 'arxiv', return_value=[]) as arxiv,
              patch.object(workflow.specialist_sources, 'cvf', return_value=[]) as cvf):
            with self.assertRaises(workflow.InsufficientPapers):
                collect('视频中的时序动作定位研究', ranker=PaperRanker(use_embeddings=False))
        for provider in (openaire, crossref, arxiv):
            self.assertEqual({call.args[0] for call in provider.call_args_list}, {plan['query'], 'action detection'})
        self.assertEqual(cvf.call_args.args[0], 'temporal action localization|action detection')

    def test_no_chinese_fallback_when_translation_unavailable(self):
        from src.feature_03_field_landscape import query_optimizer

        with patch.object(query_optimizer, '_settings', return_value=(None, None, None)):
            with self.assertRaises(query_optimizer.EnglishQueryRequired):
                collect('多模态视频理解', session=None)
            self.assertEqual(query_optimizer.plan('video understanding')['query'], 'video understanding')

    def test_uncertain_paper_can_be_confirmed_from_verified_fulltext_excerpt(self):
        paper = {'id': 'arxiv:2401.12345', 'title': 'Temporal Action Localization by Attention',
                 'abstract': 'We propose an attention mechanism.', 'arxivId': '2401.12345'}
        key = (paper['id'], paper['title'], paper['abstract'])
        cache = {key: {'status': 'uncertain', 'reason': 'Missing supervision evidence'}}
        quote = 'We train using ground truth action boundaries.'
        enriched = {**paper, 'evidenceUrl': 'https://arxiv.org/pdf/2401.12345', 'evidence': [{'page': 4, 'text': quote}]}
        with patch.object(scope, '_settings', return_value=('key','base','model')), \
             patch.object(scope, '_evidence_passages', return_value=enriched), \
             patch.object(scope, '_ask', return_value={'accepted': [{'paperId': 'p0', 'quote': quote, 'reason': '明确训练标注'}]}):
            accepted = scope.verify_uncertain('有监督时间动作定位', scope.plan('有监督时间动作定位'), [paper], cache, None, desired=1)
        self.assertEqual(len(accepted), 1)
        self.assertEqual(cache[key]['page'], 4)
        self.assertEqual(cache[key]['basis'], 'fulltext_evidence')

    def test_supervised_chinese_query_preserves_task_and_supervision(self):
        plan = scope.plan('有监督时间动作定位')
        self.assertEqual(plan['query'], 'fully supervised temporal action localization')
        self.assertEqual(plan['kind'], 'tal_full')

    def test_building_and_weak_supervision_never_pass_full_scope(self):
        plan = scope.plan('有监督时间动作定位')
        papers = [
            {'id': 'building', 'title': '建筑工程安全监督工作定位', 'abstract': 'GNSS定位技术'},
            {'id': 'weak', 'title': 'Weakly-Supervised Temporal Action Localization', 'abstract': 'Compared to fully supervised methods.'},
            {'id': 'full', 'title': 'Fully Supervised Temporal Action Localization', 'abstract': ''},
            {'id': 'uncertain', 'title': 'Temporal Action Localization by Attention', 'abstract': 'We propose an attention mechanism.'},
        ]
        with patch.object(scope, '_settings', return_value=(None, None, None)):
            accepted = scope.screen('有监督时间动作定位', plan, papers, {})
        self.assertEqual([paper['id'] for paper in accepted], ['full'])

    def test_model_cannot_pass_generic_task_quote_as_full_supervision(self):
        papers = [{'id': 'a', 'title': 'Temporal Action Localization by Attention', 'abstract': 'We propose an attention mechanism.'}]
        with patch.object(scope, '_settings', return_value=('key','base','model')), \
             patch.object(scope, '_ask', return_value={'accepted': [{'paperId': 'p0', 'quote': 'We propose an attention mechanism.', 'reason': '推断有监督'}]}):
            self.assertEqual(scope.screen('有监督时间动作定位', scope.plan('有监督时间动作定位'), papers, {}), [])

    def test_multi_query_keeps_original_for_display_only_and_filters_irrelevant_records(self):
        year = datetime.now(timezone.utc).year
        class Response:
            def raise_for_status(self): pass
            def json(self):
                titles = [f'Fully Supervised Temporal Action Localization Method {i}' for i in range(20)] + ['建筑工程安全监督工作定位', 'Weakly Supervised Temporal Action Localization']
                return {'results': [{'id': f'work-{i}', 'mainTitle': title,
                                     'publicationDate': str(year), 'instances': [{'type': 'Conference object'}]} for i, title in enumerate(titles)]}
        class Session:
            def get(self, url, *, params, headers, timeout): return Response()
        with patch.object(scope, '_settings', return_value=(None, None, None)):
            corpus = collect('有监督时间动作定位', session=Session(), ranker=PaperRanker(use_embeddings=False))
        self.assertEqual(len(corpus['papers']), 20)
        self.assertEqual(corpus['screening']['rejected'], 2)
        self.assertEqual(corpus['screening']['originalQuery'], '有监督时间动作定位')
        self.assertTrue(all(entry['query'].isascii() for entry in corpus['screening']['queries']))
