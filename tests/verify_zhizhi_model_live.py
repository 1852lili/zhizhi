"""Optional real-model routing smoke test using synthetic dialogue only."""
import sys
import tempfile
from pathlib import Path

from dotenv import load_dotenv
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.feature_02_literature_analysis.feature_02_01_chat.zhizhi_agent import _route, _settings, run


def main():
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    assert _settings()[2] == 'qwen4-max'
    paper_turn = [{'role': 'user', 'text': '这篇论文的方法是什么？'},
                  {'role': 'assistant', 'text': '方法采用注意力机制[1]。'}]
    cases = [
        ('人呢', paper_turn, 'respond'),
        ('你在不', paper_turn, 'respond'),
        ('学习好累', paper_turn, 'respond'),
        ('有空说两句吗', [], 'respond'),
        ('这篇论文主要解决什么问题？', [], 'search_knowledge_base'),
        ('它的实验结果呢？', paper_turn, 'search_knowledge_base'),
    ]
    for question, history, expected in cases:
        route = _route(question, history)
        print(f'{question}: {route["action"]}')
        assert route['action'] == expected, (question, route)
    synthetic_report = {'documents': [{'id': 'synthetic-paper', 'title': 'Synthetic Method Study',
        'sourceUrl': 'https://example.org/synthetic', 'sections': {'result': {
            'text': 'In a toy benchmark, Method A reduced runtime by 20 percent compared with Method B.',
            'page': 2}}, 'organizedAnalysis': {'sections': [{'id': 'method', 'title': '方法路线',
                'media': [{'id': 'figure-1', 'type': 'image', 'page': 3,
                           'caption': 'Figure 1: Method A receives an input sequence, uses a memory module, and produces an output sequence.',
                           'captionZh': '图1：方法A输入序列、记忆模块与输出序列'}]}]}}]}
    direct = run('人呢', synthetic_report, paper_turn, root=None, space_id='', session_id='')
    assert direct['citations'] == [], direct
    print('direct reply:', direct['answer'])
    grounded = run('这篇测试论文的主要结果是什么？', synthetic_report, [],
                   root=None, space_id='', session_id='')
    assert grounded['citations'] and '[1]' in grounded['answer'], grounded
    print('paper reply:', grounded['answer'])
    with tempfile.TemporaryDirectory() as directory:
        doc_id = 'a' * 24
        path = Path(directory) / 'data' / 'parsed' / doc_id / 'figure.png'
        path.parent.mkdir(parents=True)
        canvas = Image.new('RGB', (720, 180), '#ffffff')
        draw = ImageDraw.Draw(canvas)
        for x, label in ((20, 'INPUT'), (270, 'MEMORY'), (520, 'OUTPUT')):
            draw.rounded_rectangle((x, 55, x + 170, 125), radius=10, outline='#235c72', width=3)
            draw.text((x + 52, 82), label, fill='#153f50')
        draw.line((190, 90, 260, 90), fill='#235c72', width=4)
        draw.line((440, 90, 510, 90), fill='#235c72', width=4)
        canvas.save(path)
        synthetic_report['documents'][0]['organizedAnalysis']['sections'][0]['media'][0]['url'] = (
            f'/api/parsed/{doc_id}/figure.png')
        figure = run('请解释这篇测试论文图1的输入、记忆模块和输出关系。', synthetic_report, [],
                     root=Path(directory), space_id='', session_id='')
    assert any(item.get('mediaType') == 'image' for item in figure['citations']), figure
    print('figure reply:', figure['answer'])
    print('real model routing OK')


if __name__ == '__main__':
    main()
