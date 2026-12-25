import unittest
from unittest.mock import Mock, patch

from src.feature_03_field_landscape import abstract_recovery, paper_sources


class AbstractRecoveryTests(unittest.TestCase):
    def test_publisher_accepts_only_identified_explicit_abstract(self):
        paper = {'title': 'A boundary method', 'year': 2024, 'doi': '10.1007/example'}
        response = Mock()
        response.is_redirect = False
        response.headers = {'Content-Type': 'text/html'}
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        abstract = 'This is the explicitly labeled author abstract with detailed evidence of boundary method improvements.'
        response.iter_content.return_value = [f'<meta name="citation_doi" content="10.1007/example"><div id="Abs1-content">{abstract}</div>'.encode()]
        session = Mock()
        session.get.return_value = response
        self.assertEqual(abstract_recovery._public_abstract(paper, session)[0]['abstract'], abstract)
        response.iter_content.return_value = [b'<meta name="citation_doi" content="10.1007/other"><div id="Abs1-content">This is an unrelated abstract that must not be attached to this paper.</div>']
        self.assertEqual(abstract_recovery._public_abstract(paper, session), [])

    def test_falls_through_to_other_providers_and_preserves_identity(self):
        papers = [
            {'id': 'original1', 'title': 'A boundary method', 'year': 2024, 'doi': '10.1/a', 'sources': ['CVF'], 'abstract': ''},
            {'id': 'original2', 'title': 'A frequency method', 'year': 2025, 'doi': '10.1/b', 'sources': ['CVF'], 'abstract': ''},
        ]
        wrong = {'title': 'Different paper', 'year': 2025, 'doi': '10.1/c', 'abstract': 'Incorrect'}
        correct = {'title': 'A boundary method', 'year': 2024, 'doi': '10.1/a',
                   'abstract': 'Boundary evidence.', 'sourceUrl': 'https://doi.org/10.1/a'}
        preprint = {'title': 'A frequency method', 'year': 2024, 'arxivId': '2401.12345',
                    'abstract': 'Frequency evidence.', 'sourceUrl': 'https://arxiv.org/abs/2401.12345'}
        with (patch.object(paper_sources, 'openaire_by_dois', return_value=[wrong]),
              patch.object(paper_sources, 'crossref_by_doi', side_effect=lambda doi, session: [correct] if doi == '10.1/a' else []),
              patch.object(paper_sources, 'arxiv_by_titles', return_value=[preprint])):
            result = abstract_recovery.recover(papers)
        self.assertEqual(result['recovered'], 2)
        self.assertEqual([p['id'] for p in papers], ['original1', 'original2'])
        self.assertEqual([p['abstractSource'] for p in papers], ['Crossref', 'arXiv'])
        self.assertEqual(papers[1]['abstractSourceUrl'], preprint['sourceUrl'])
