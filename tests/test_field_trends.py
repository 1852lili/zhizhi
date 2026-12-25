import json
import unittest
from unittest.mock import patch

from src.feature_03_field_landscape import field_trends


def sample():
    papers, cards = [], []
    for index, year in enumerate([2022, 2022, 2023, 2024, 2025, 2025, 2026, 2026, 2026]):
        paper_id = f'p{index}'
        papers.append({'id': paper_id, 'year': year, 'title': f'Paper {index}', 'citedByCount': index,
                       'venue': 'Example' if index % 2 else 'arXiv', 'venueType': 'conference' if index % 2 else 'preprint'})
        if index != 8:
            cards.append({'paperId': paper_id, 'status': 'ready', 'sourceUrl': f'https://example.org/{paper_id}',
                          'facts': {'method': [{'text': 'Temporal attention', 'quote': 'Our method uses temporal attention.'}]}})
    return {'topic': 'Temporal action localization', 'window': {'fromYear': 2022, 'toYear': 2026, 'recentFromYear': 2025},
            'papers': papers, 'paperCards': cards, 'graph': {'nodes': [
                {'id': 'method:1', 'type': 'method', 'label': 'Temporal attention', 'paperIds': ['p0', 'p4', 'p5', 'p6', 'p6', 'p8', 'unknown'],
                 'evidence': [{'paperId': 'p0', 'text': 'Earlier attention method', 'quote': 'Original early quote'},
                              {'paperId': 'p4', 'text': 'Recent attention method', 'quote': 'Original new quote'}]}
            ]}}


class FieldTrendsTests(unittest.TestCase):
    def test_coverage_normalizes_periods_and_deduplicates_papers(self):
        output = field_trends.build(sample(), use_model=False)['researchTrends']
        row = output['methods'][0]
        self.assertEqual(row['count'], 4)
        self.assertEqual(row['earlyShare'], 25.0)
        self.assertEqual(row['recentShare'], 75.0)
        self.assertEqual(row['shareChange'], 50.0)
        self.assertEqual(row['state'], '近期样本占比上升')
        self.assertEqual(output['coverage'][-1], {'year': 2026, 'papers': 3, 'analyzed': 2})
        self.assertEqual([m['year'] for m in output['threads'][0]['milestones']], [2022, 2025])
        self.assertEqual(output['recentPublications'][0]['type'], 'conference')
        self.assertEqual(output['recentUnclassifiedCount'], 3)

    def test_model_cannot_attach_unknown_or_same_year_only_milestones(self):
        response = {'threads': [
            {'name': '跨年技术脉络', 'description': '方法在不同年份中出现。', 'milestones': [{'factId': 't4'}, {'factId': 't0'}, {'factId': 'invented'}]},
            {'name': '不跨年', 'description': '同年论文。', 'milestones': [{'factId': 't0'}, {'factId': 't1'}]}]}
        with patch.object(field_trends, '_settings', return_value=('key', 'base', 'model')), \
             patch.object(field_trends, '_complete', return_value={'content': json.dumps(response)}):
            output = field_trends.build(sample())['researchTrends']
        self.assertEqual(len(output['threads']), 1)
        milestones = output['threads'][0]['milestones']
        self.assertEqual([entry['paperId'] for entry in milestones], ['p0', 'p4'])
        self.assertTrue(all(entry['quote'] for entry in milestones))

    def test_insufficient_earlier_coverage_does_not_claim_emergence(self):
        report = sample()
        report['paperCards'] = report['paperCards'][4:]
        output = field_trends.build(report, use_model=False)['researchTrends']
        self.assertIsNone(output['methods'][0]['shareChange'])
        self.assertEqual(output['frontiers'], [])

    def test_formal_publication_year_is_distinct_from_preprint_year(self):
        report = sample()
        report['papers'][0].update(venue='Formal Conference', venueType='conference', venueYear=2025,
                                   venueSourceUrl='https://doi.org/10.1234/example')
        output = field_trends.build(report, use_model=False)['researchTrends']
        formal = next(item for item in output['recentPublications'] if item['name'] == 'Formal Conference')
        self.assertEqual(formal['links'], [{'paperId': 'p0', 'year': 2025, 'url': 'https://doi.org/10.1234/example'}])
        self.assertEqual(output['methods'][0]['years'][0]['count'], 1)
