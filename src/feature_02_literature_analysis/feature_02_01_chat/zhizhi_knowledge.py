"""Paper evidence extraction and PostgreSQL retrieval."""
import json
from html import unescape
import re
from pathlib import Path


def _chunks(paper, root, *, for_discussion=False):
    """Keep PDF page boundaries; organized excerpts supplement the raw parser."""
    source = paper.get('localPdfUrl') or paper.get('sourceUrl') or ''
    title = str(paper.get('title') or '未命名论文')
    pieces = []
    parsed = paper.get('parsedDocument') or {}
    doc_id = str(paper.get('id') or '').removeprefix('upload:')
    kinds = {'text', 'paragraph_title', 'table_caption', 'image_caption'}
    if for_discussion:
        kinds.add('table')
    if re.fullmatch(r'[a-f0-9]{24}', doc_id) and parsed.get('status') == 'completed':
        directory = (Path(root) / 'data' / 'parsed' / doc_id).resolve()
        path = (directory / str(parsed.get('structuredContent') or '')).resolve()
        if path.is_relative_to(directory) and path.is_file():
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                data = {}
            for n, page in enumerate(data.get('pages') or []):
                number = int(page.get('page_idx', n)) + 1
                for block in page.get('blocks') or []:
                    if isinstance(block, dict) and block.get('type') in kinds:
                        content = str(block.get('content') or '').strip()
                        if block['type'] == 'table':
                            content = re.sub(r'</(?:td|th)>', ' | ', content, flags=re.I)
                            content = re.sub(r'</tr>', ' / ', content, flags=re.I)
                            content = unescape(re.sub(r'<[^>]*>', '', content))
                        if len(content) >= 30:
                            pieces.append((number, str(block.get('type')), content))
    if not pieces:
        for kind, item in (paper.get('sections') or {}).items():
            if isinstance(item, dict) and item.get('text'):
                pieces.append((item.get('page'), kind, str(item['text'])))
        for section in (paper.get('organizedAnalysis') or {}).get('sections', []):
            for item in section.get('evidence') or []:
                if isinstance(item, dict) and (item.get('text') or item.get('content')):
                    pieces.append((item.get('page'), section.get('title') or section.get('id'), str(item.get('text') or item.get('content'))))
    rows, seen = [], set()
    for page, section, content in pieces:
        content = re.sub(r'\s+', ' ', content).strip()
        for start in range(0, len(content), 900):
            part = content[start:start + 1000]
            marker = (page, part)
            if len(part) < 20 or marker in seen:
                continue
            seen.add(marker)
            rows.append({'page': page, 'section': section, 'content': part, 'title': title, 'sourceUrl': source})
    if not for_discussion and len(rows) > 120:
        rows = [rows[round(i * (len(rows) - 1) / 119)] for i in range(120)]
    return rows


def sync(root, space_id, session_id, papers):
    from src.shared.pg_storage import sync as operation
    return operation(root, space_id, session_id, papers)


def search(root, space_id, session_id, question, paper_id=''):
    from src.shared.pg_storage import search as operation
    return operation(root, space_id, session_id, question, paper_id)


def memories(root, space_id, action='list', text='', kind='goal', memory_id=0):
    from src.shared.pg_storage import memories as operation
    return operation(root, space_id, action, text, kind, memory_id)
