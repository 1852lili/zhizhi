"""Optional live-model smoke test with synthetic papers and no database writes."""
import tempfile
import sys
from pathlib import Path
from unittest.mock import patch

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research import run_research


def main():
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    report = {'documents': [
        {'id': 'test-paper-a', 'title': 'Synthetic A: convolution for sequence classification'},
        {'id': 'test-paper-b', 'title': 'Synthetic B: transformer for sequence classification'},
    ]}
    passages = {
        'test-paper-a': 'Method A uses a two-layer one-dimensional convolutional encoder for sequence classification.',
        'test-paper-b': 'Method B uses a self-attention encoder for sequence classification.',
    }

    def find(root, space, session, query, paper_id):
        paper = next(item for item in report['documents'] if item['id'] == paper_id)
        return ([{'paperId': paper_id, 'title': paper['title'], 'text': passages[paper_id],
                  'page': 2, 'section': 'Methods', 'sourceUrl': 'https://example.org/' + paper_id}], 'test')

    with tempfile.TemporaryDirectory() as directory, patch(
            'src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research.sync'), patch(
            'src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research.search', side_effect=find):
        result = run_research('比较 Synthetic A 和 Synthetic B 的方法，不比较实验性能。',
                              report, root=Path(directory), space_id='test', session_id='test')
    assert {item['paperId'] for item in result['citations']} == set(passages), result
    print(result['answer'])
    print('live multi-paper research OK')


if __name__ == '__main__':
    main()
