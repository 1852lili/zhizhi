from datetime import datetime, timezone
import unittest
from unittest.mock import patch
import requests

from src.feature_03_field_landscape.field_landscape import analyze, collect, synthesize
from src.feature_03_field_landscape.paper_ranker import PaperRanker


class Response:
    def __init__(self, body):
        self.body = body

    def raise_for_status(self):
        pass

    def json(self):
        return self.body


class OpenAIRESample:
    def __init__(self, count=25):
        year = datetime.now(timezone.utc).year
        self.works = [{
            'id': f'work-{index}', 'mainTitle': f'Temporal Action Localization Test Field Paper {index}',
            'publicationDate': f'{year - index % 5}-03-01',
            'instances': [{'type': 'Conference object', 'urls': [f'https://example.org/{index}']}],
            'container': {'name': 'Example Conference'},
            'subjects': [{'subject': {'value': 'Action localization' if index % 2 else 'Video understanding'}}],
        } for index in range(count)]

    def get(self, url, *, params, headers, timeout):
        if 'api.openaire.eu' not in url:
            raise requests.HTTPError('Unavailable fixture')
        return Response({'results': self.works})


class FieldLandscapeTests(unittest.TestCase):
    def test_layered_sample_keeps_metadata_and_prioritizes_available_abstracts(self):
        session = OpenAIRESample(350)
        for work in session.works[200:]:
            work['descriptions'] = ['Temporal action localization']
        corpus = collect('temporal action localization', session=session, layered=True,
                         ranker=PaperRanker(use_embeddings=False))
        layers = corpus['layers']
        self.assertEqual(layers['metadataCount'], 350)
        self.assertEqual(len(layers['analysisIds']), 80)
        self.assertEqual(len(layers['coreIds']), 20)
        self.assertTrue(set(layers['coreIds']) <= set(layers['analysisIds']))
        self.assertTrue(set(layers['analysisIds']) <= {p['id'] for p in corpus['papers'] if p['abstract']})

    def test_layered_search_supplements_abstracts_even_with_many_metadata_records(self):
        class SparseAbstractSample(OpenAIRESample):
            def __init__(self):
                super().__init__(350)
                self.extra = OpenAIRESample(100).works
                for index, work in enumerate(self.extra):
                    work['id'] = f'work-{index + 1000}'
                    work['mainTitle'] += ' Supplement'
                    work['descriptions'] = ['Temporal action localization']
                self.supplemented = False
            def get(self, url, *, params, headers, timeout):
                if 'api.openaire.eu/graph/v4/research-products' not in url:
                    raise requests.HTTPError('Unavailable fixture')
                if 'hasAbstract:true' in params.get('filter', ''):
                    years = __import__('re').findall(r'\d{4}', params['filter'])
                    if len(years) == 2 and years[0] == years[1]:
                        self.supplemented = True
                        return Response({'results': [w for w in self.extra if w['publicationDate'].startswith(years[0])]})
                return Response({'results': self.works})
        session = SparseAbstractSample()
        corpus = collect('temporal action localization', session=session, layered=True,
                         ranker=PaperRanker(use_embeddings=False))
        self.assertTrue(session.supplemented)
        self.assertEqual(len(corpus['layers']['analysisIds']), 80)
        self.assertGreaterEqual(corpus['layers']['abstractAvailable'], 80)

    def test_graph_paths_require_shared_problem_and_distinct_methods(self):
        from src.feature_03_field_landscape.graph_analysis import analyze as analyze_graph
        nodes = [{'id': label, 'type': kind, 'label': label,
                  'evidence': [{'paperId': key, 'quote': label} for key in ids]}
                 for label, kind, ids in [('P', 'problem', 'ab'), ('M1', 'method', 'a'), ('M2', 'method', 'b')]]
        report = {'papers': [{'id': 'a', 'year': 2024}, {'id': 'b', 'year': 2025}], 'graph': {'nodes': nodes}}
        result = analyze_graph(report)
        self.assertEqual(result['branches'][0]['paperIds'], ['a', 'b'])
        self.assertEqual(result['paths'][0]['labels'], ['M1', 'P', 'M2'])
        nodes[0]['evidence'].clear()
        self.assertFalse(analyze_graph(report)['paths'])

    def test_technical_search_keeps_all_confirmed_papers(self):
        corpus = collect('temporal action localization', session=OpenAIRESample(65),
                         ranker=PaperRanker(use_embeddings=False), allow_partial=True)
        self.assertEqual(len(corpus['papers']), 65)
        self.assertEqual(corpus['screening']['included'], 65)
        self.assertEqual(corpus['screening']['unscreened'], 0)

    def test_openaire_failure_uses_other_sources_and_merges_duplicates(self):
        year = datetime.now(timezone.utc).year
        class FallbackSession:
            def get(self, url, *, params, headers, timeout):
                if 'openaire' in url:
                    raise requests.HTTPError('429')
                if 'crossref' in url:
                    return Response({'message': {'items': [
                        {'DOI': f'10.1234/{i}', 'title': [f'Temporal Action Localization Paper {i}'],
                         'published': {'date-parts': [[year]]}, 'type': 'journal-article',
                         'abstract': 'Temporal action localization method'} for i in range(20)]}})
                class AtomResponse(Response):
                    content = f'''<feed xmlns="http://www.w3.org/2005/Atom"><entry>
                        <id>https://arxiv.org/abs/2612.00000v1</id><title>Temporal Action Localization Paper 0</title>
                        <published>{year}-12-01</published><summary>A longer source abstract about temporal action localization.</summary>
                        </entry></feed>'''.encode()
                return AtomResponse({})
        corpus = collect('temporal action localization', session=FallbackSession(), ranker=PaperRanker(use_embeddings=False))
        report = analyze('temporal action localization', corpus)
        self.assertEqual(report['sampleSize'], 20)
        self.assertEqual(report['unavailableSources'], ['OpenAIRE'])
        merged = next(p for p in corpus['papers'] if p['title'].endswith('Paper 0'))
        self.assertEqual(merged['sources'], ['Crossref', 'arXiv'])
        self.assertIn('arxiv.org', merged['abstractSourceUrl'])
        self.assertEqual(report['trendBasis'], '本次检索样本年度分布')

    def test_builds_separate_twenty_paper_corpus_and_source_links(self):
        corpus = collect('temporal action localization', session=OpenAIRESample(), ranker=PaperRanker(use_embeddings=False))
        report = analyze('temporal action localization', corpus)
        self.assertEqual(report['sampleSize'], 20)
        self.assertEqual(len(report['trend']), 5)
        self.assertEqual(sum(row['count'] for row in report['trend']), 20)
        self.assertEqual(report['venues'][0]['type'], 'conference')
        self.assertEqual(len([node for node in report['graph']['nodes'] if node['type'] == 'paper']), 20)
        self.assertTrue(any(edge['type'] == 'publishedIn' for edge in report['graph']['edges']))
        self.assertTrue(any(edge['type'] == 'publishedInYear' for edge in report['graph']['edges']))
        self.assertTrue(report['opportunities'])
        self.assertTrue(all(idea['paperIds'] for idea in report['opportunities']))
        self.assertTrue(all(paper['sourceUrl'].startswith('https://') for paper in report['papers']))

    def test_refuses_to_claim_field_coverage_with_too_few_papers(self):
        with self.assertRaisesRegex(ValueError, '至少需要 20 篇'):
            collect('narrow query', session=OpenAIRESample(19), ranker=PaperRanker(use_embeddings=False))

    def test_abstract_synthesis_rejects_citations_outside_corpus(self):
        report = analyze('test field', collect('test field', session=OpenAIRESample(), ranker=PaperRanker(use_embeddings=False)))
        for paper in report['papers']:
            paper['abstract'] = 'This abstract describes a method and evaluation.'
        first = report['papers'][0]['id']
        response = {'content': __import__('json').dumps({
            'overview': '本轮摘要显示多个研究主题，但各论文的实验设置仍需逐篇核对。',
            'opportunities': [
                {'title': '核对跨方法组合的效果', 'basis': '两篇摘要分别讨论不同方法。',
                 'nextStep': '查原文消融并设计同条件对照实验。', 'paperIds': [first, 'https://openaire.org/unknown']},
            ]}, ensure_ascii=False)}
        with patch('src.feature_03_field_landscape.field_landscape._settings', return_value=('key', 'base', 'model')), \
             patch('src.feature_03_field_landscape.field_landscape._complete', return_value=response):
            output = synthesize(report)
        self.assertEqual(output['synthesisStatus'], 'abstract_based')
        self.assertFalse(any(item['title'] == '核对跨方法组合的效果' for item in output['opportunities']))
