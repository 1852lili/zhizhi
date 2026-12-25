import json
import unittest
from unittest.mock import patch

from src.feature_03_field_landscape import field_paper_cards as cards


def facts(quote):
    result = {field: [] for field in cards.FIELDS}
    result['method'] = [{'text': '方法描述', 'quote': quote}]
    return result


class PaperCardTests(unittest.TestCase):
    def test_rejects_cross_paper_quote_and_retries_only_missing_card(self):
        papers = [{'id': 'a', 'title': 'A', 'abstract': 'A paper applies temporal attention.'},
                  {'id': 'b', 'title': 'B', 'abstract': 'A paper applies boundary regression.'}]
        requests = []
        def complete(messages, **kwargs):
            requests.append(json.loads(messages[1]['content'])['papers'])
            items = [{'paperId': 'a', 'facts': facts('applies temporal attention')},
                     {'paperId': 'b', 'facts': facts('applies temporal attention')}]
            if len(requests) == 2:
                items = [{'paperId': 'b', 'facts': facts('applies boundary regression')}]
            return {'content': json.dumps({'cards': items})}
        with patch.object(cards, '_complete', side_effect=complete):
            result = cards._extract_batch(papers, 'rules')
        self.assertEqual([paper['paperId'] for paper in requests[1]], ['b'])
        self.assertEqual(result['b']['method'][0]['quote'], 'applies boundary regression')

    def test_cache_reuse_and_missing_abstract_keep_source_identity(self):
        rules = 'rules'
        papers = [{'id': 'a', 'title': 'A', 'abstract': 'A paper applies temporal attention.', 'sourceUrl': 'https://example.org/a'},
                  {'id': 'b', 'title': 'B', 'abstract': ''}]
        with patch.object(cards, 'load_task_skill', return_value=rules), \
             patch.object(cards, '_settings', return_value=(None, None, None)), \
             patch.object(cards, '_cached', return_value={cards.fingerprint(papers[0], rules): facts('applies temporal attention')}), \
             patch.object(cards, '_complete') as complete:
            result = cards.extract(papers, 'owner')
        complete.assert_not_called()
        self.assertEqual(result[0]['status'], 'ready')
        self.assertEqual(result[0]['sourceUrl'], 'https://example.org/a')
        self.assertEqual(result[1]['status'], 'missing_abstract')
