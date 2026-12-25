import unittest
from unittest.mock import Mock

from src.feature_03_field_landscape import citation_expander, paper_sources


class OpenAIRETests(unittest.TestCase):
    def setUp(self):
        self.work = {
            'id': 'doi_dedup___::sample', 'mainTitle': 'Patent retrieval',
            'publicationDate': '2024-03-01', 'descriptions': ['Short', 'Longer abstract'],
            'pids': [{'scheme': 'doi', 'value': '10.1234/example'}],
            'instances': [{'type': 'Article', 'accessRight': {'label': 'OPEN'},
                           'urls': ['https://example.org/article', 'https://example.org/article.pdf']}],
            'indicators': {'citationImpact': {'citationCount': 5.0}},
        }

    def test_publication_filter_excludes_patents_and_future_records(self):
        session = Mock()
        session.get.return_value.json.return_value = {'results': [
            self.work, dict(self.work, instances=[{'type': 'Patent'}]),
            dict(self.work, publicationDate='2030-01-01')]}
        paper, = paper_sources.openaire('patent retrieval', 2022, 2026, session)
        self.assertEqual(paper['abstract'], 'Longer abstract')
        self.assertEqual(paper['openAccessUrl'], 'https://example.org/article.pdf')
        self.assertEqual(paper['citedByCount'], 5)
        self.assertEqual(session.get.call_args.kwargs['params']['search'], 'patent retrieval')

    def test_expansion_matches_only_cited_dois_and_tracks_seed(self):
        session = Mock()
        session.get.return_value.json.side_effect = [
            {'message': {'reference': [{'DOI': '10.1234/EXAMPLE'}, {'unstructured': 'other'}]}},
            {'results': [self.work, dict(self.work, pids=[{'scheme': 'doi', 'value': '10.1234/other'}])]}]
        seeds = [{'id': 's', 'title': 'Seed', 'doi': 'https://doi.org/10.1234/seed'}]
        papers, records = citation_expander.expand(seeds, 2022, 2026, session)
        self.assertEqual([p['doi'] for p in papers], ['10.1234/example'])
        self.assertEqual(papers[0]['citationExpansion'], [{'seedId': 's', 'direction': 'references'}])
        self.assertEqual(records[0]['retrieved'], 1)
        self.assertIn('pids.value:10.1234/example', session.get.call_args.kwargs['params']['filter'])
