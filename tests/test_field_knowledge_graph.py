import json
import unittest
from unittest.mock import patch

from src.feature_03_field_landscape import field_knowledge_graph as kg


def report():
    papers = [{'id': 'p1', 'title': 'First', 'year': 2024}, {'id': 'p2', 'title': 'Second', 'year': 2025}]
    cards = [{'paperId': paper['id'], 'status': 'ready', 'sourceDepth': 'abstract',
              'sourceUrl': f'https://example.org/{paper["id"]}', 'facts': {
                  'method': [{'text': 'Temporal Attention' if paper['id'] == 'p1' else 'temporal attention', 'quote': 'Temporal attention targets boundary detection.'}],
                  'problem': [{'text': '边界检测', 'quote': 'Temporal attention targets boundary detection.'}]
              }} for paper in papers]
    return {'topic': 'Temporal localization', 'papers': papers, 'paperCards': cards,
            'graph': {'nodes': [{'id': 'field', 'type': 'field', 'label': 'Temporal localization'}], 'edges': []}}


class KnowledgeGraphTests(unittest.TestCase):
    def test_canonical_entities_retain_each_paper_and_evidence(self):
        result = kg.build(report(), use_model=False)
        methods = [node for node in result['graph']['nodes'] if node['type'] == 'method']
        self.assertEqual(len(methods), 1)
        self.assertEqual(methods[0]['paperIds'], ['p1', 'p2'])
        self.assertEqual(len(methods[0]['evidence']), 2)
        self.assertEqual(len([edge for edge in result['graph']['edges'] if edge['type'] == 'describesMethod']), 2)
        self.assertFalse(any(edge['type'] == 'targetsProblem' for edge in result['graph']['edges']))
        self.assertEqual(result['graphCoverage']['papersWithFacts'], 2)

    def test_relationship_requires_same_paper_typed_endpoints_and_exact_evidence(self):
        value = {'entities': [{'factId': f'f{i}_{j}', 'label': '边界检测' if j == 0 else 'Temporal Attention'}
                              for i in range(2) for j in range(2)],
                 'relations': [
                     {'fromFactId': 'f0_1', 'toFactId': 'f0_0', 'type': 'targetsProblem', 'quote': 'Temporal attention targets boundary detection.'},
                     {'fromFactId': 'f0_1', 'toFactId': 'f1_0', 'type': 'targetsProblem', 'quote': 'Temporal attention targets boundary detection.'},
                     {'fromFactId': 'f1_1', 'toFactId': 'f1_0', 'type': 'targetsProblem', 'quote': 'Invented evidence.'}]}
        with patch.object(kg, '_settings', return_value=('key', 'url', 'model')), \
             patch.object(kg, '_complete', return_value={'content': json.dumps(value)}):
            result = kg.build(report())
        relation = [edge for edge in result['graph']['edges'] if edge['type'] == 'targetsProblem']
        self.assertEqual(len(relation), 1)
        self.assertEqual(relation[0]['paperIds'], ['p1'])
        self.assertEqual(relation[0]['evidence'][0]['sourceUrl'], 'https://example.org/p1')
