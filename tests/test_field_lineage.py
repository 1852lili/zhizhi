import json
import unittest
from unittest.mock import patch

from src.feature_03_field_landscape import field_lineage, paper_sources


class FieldLineageTests(unittest.TestCase):
    def test_keyword_classification_does_not_invent_innovation(self):
        papers = [
            {'id': 'p1', 'title': 'A temporal localization study', 'year': 2024, 'keywords': ['FFT'], 'abstract': ''},
            {'id': 'p2', 'title': 'A different study', 'year': 2025, 'keywords': ['Video'], 'abstract': ''},
        ]

        def complete(messages, **kwargs):
            payload = json.loads(messages[1]['content'])
            if payload['stage'] == 'discover':
                self.assertEqual(len(payload['papers']), 2)
                return {'content': json.dumps({'branches': [{'name': '频域建模', 'definition': '频域特征', 'terms': ['FFT']}]})}
            self.assertEqual(payload['branches'][0]['name'], '频域建模')
            self.assertEqual(payload['papers'][0]['keywords'], ['FFT'])
            return {'content': json.dumps({'lineage': [
                {'paperId': 'p1', 'branch': '频域建模', 'focus': 'FFT', 'quote': 'FFT', 'innovation': '未经证实的创新'},
                {'paperId': 'p2', 'branch': '任意新类别', 'focus': 'Video', 'quote': 'Video'},
            ]})}

        with (patch.object(field_lineage, '_settings', return_value=('key', 'base', 'model')),
              patch.object(field_lineage, '_complete', side_effect=complete)):
            result = field_lineage.build({'topic': '时间动作定位', 'papers': papers})
        self.assertEqual(result['classified'], 1)
        row = result['branches'][0]['papers'][0]
        self.assertEqual(row['focusEvidence']['kind'], 'keyword')
        self.assertEqual(row['innovations'], [])
        self.assertEqual(result['branches'][1]['name'], field_lineage.UNKNOWN)

    def test_openaire_preserves_keywords_separately_from_topics(self):
        work = {'id': 'work-123', 'mainTitle': 'A paper', 'publicationDate': '2025',
                'instances': [{'type': 'Article'}],
                'subjects': [{'subject': {'scheme': 'FOS', 'value': f'Topic {i}'}} for i in range(5)] +
                            [{'subject': {'scheme': 'keyword', 'value': k}} for k in ('Frequency domain', 'FFT')]}
        paper = paper_sources.openaire_paper(work, 2022)
        self.assertEqual(paper['keywords'], ['Frequency domain', 'FFT'])
        self.assertEqual(paper['keywordSourceUrl'], paper['id'])

    def test_model_failure_uses_explicit_keyword_direction(self):
        papers = [{'id': 'p1', 'title': 'A localization study', 'year': 2024, 'keywords': ['frequency domain']},
                  {'id': 'p2', 'title': 'A localization paper', 'year': 2024, 'keywords': ['video understanding']}]
        with (patch.object(field_lineage, '_settings', return_value=('key', 'base', 'model')),
              patch.object(field_lineage, '_complete', side_effect=RuntimeError('HTTP 403'))):
            result = field_lineage.build({'topic': '时间动作定位', 'papers': papers})
        self.assertEqual(result['mode'], 'keyword_fallback')
        self.assertEqual(result['classified'], 1)
        self.assertEqual(result['branches'][0]['name'], '频域建模')
        self.assertEqual(result['branches'][0]['papers'][0]['innovations'], [])

    def test_metadata_recovery_matches_only_identifier(self):
        paper = {'id': 'p1', 'title': 'A study', 'year': 2024, 'doi': '10.1234/example', 'abstract': ''}
        record = {'id': 'work-123', 'doi': 'https://doi.org/10.1234/example',
                  'abstract': 'A study of frequency-domain features.', 'keywords': ['Frequency domain']}
        with patch.object(paper_sources, 'openaire_by_dois', return_value=[record]):
            self.assertEqual(field_lineage._recover_metadata([paper]), {'p1'})
        self.assertEqual(paper['keywords'], ['Frequency domain'])
        self.assertEqual(paper['abstract'], record['abstract'])
        self.assertEqual(paper['id'], 'p1')
