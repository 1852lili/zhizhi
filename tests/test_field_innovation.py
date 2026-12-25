import unittest
from unittest.mock import patch

from src.feature_03_field_landscape import field_innovation as innovation


def paper(identifier, year, title):
    return {'id': identifier, 'year': year, 'title': title, 'sourceUrl': f'https://example.org/{identifier}',
            'abstract': 'Temporal attention improves boundary prediction.', 'topics': [], 'citedByCount': 0,
            'venueType': 'preprint', 'venue': 'Example', 'sources': ['arXiv'], 'openAccessUrl': '', 'doi': '', 'arxivId': ''}


def report():
    papers = [paper('a', 2023, 'Early action work'), paper('b', 2025, 'New action work')]
    cards = [{'paperId': p['id'], 'status': 'ready', 'sourceUrl': p['sourceUrl'],
              'facts': {'problem': [{'text': '边界问题', 'quote': p['abstract']}],
                        'method': [{'text': '时序注意力', 'quote': p['abstract']}]}} for p in papers]
    return {'topic': 'Temporal action localization', 'papers': papers, 'paperCards': cards, 'graph': {}}


def candidate():
    return {**{key: '具体可验证的研究假设' for key in innovation._FIELDS},
            'evidenceIds': ['i0', 'i2'], 'queries': ['temporal localization', 'boundary attention', 'sequence segmentation']}


class InnovationTests(unittest.TestCase):
    def test_valid_candidates_need_two_papers_and_gap_evidence(self):
        valid = candidate()
        invalid = dict(valid, evidenceIds=['i0', 'invented'])
        methods_only = dict(valid, evidenceIds=['i1', 'i3'])
        with patch.object(innovation, '_model', return_value={'candidates': [valid, invalid, methods_only]}):
            result, count = innovation._candidates(report())
        self.assertEqual(count, 2)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['paperIds'], ['a', 'b'])

    def test_review_rejects_invented_quote_and_unknown_paper(self):
        with patch.object(innovation, '_model', return_value={'comparisons': [
            {'paperId': 'p0', 'stance': 'overlap', 'quote': 'Temporal attention improves boundary prediction.', 'discussion': '重合'},
            {'paperId': 'unknown', 'stance': 'overlap', 'quote': 'Temporal attention improves boundary prediction.', 'discussion': '重合'},
            {'paperId': 'p1', 'stance': 'different', 'quote': 'A fabricated result.', 'discussion': '区别'}]}):
            comparisons, _ = innovation._review(candidate(), report()['papers'])
        self.assertEqual(len(comparisons), 1)
        self.assertEqual(comparisons[0]['stance'], 'overlap')

    def test_no_external_results_does_not_claim_novelty(self):
        generated = {**candidate(), 'evidence': [], 'paperIds': ['a', 'b']}
        comparison = {'paperId': 'a', 'stance': 'different'}
        with patch.object(innovation, '_settings', return_value=('key', 'base', 'model')), \
             patch.object(innovation, '_candidates', return_value=([generated], 2)), \
             patch.object(innovation, '_search', return_value=([], [{'source': 'arXiv', 'status': 'ok', 'count': 0}])), \
             patch.object(innovation, '_review', return_value=([comparison], [])):
            result = innovation.build(report())['innovation']['candidates'][0]
        self.assertEqual(result['externalSearchCount'], 3)
        self.assertEqual(result['status'], '相近工作核查证据不足')
        self.assertFalse(result['comparisons'][0]['retrievedExternally'])
