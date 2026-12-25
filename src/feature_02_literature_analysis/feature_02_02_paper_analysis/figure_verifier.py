"""Visual PDF figure verification with bounded, auditable pixel crops."""
import base64
import io
import json
import re
from pathlib import Path

import pypdfium2 as pdfium
import requests
from PIL import Image


def _uri(image):
    output = io.BytesIO()
    image.thumbnail((1500, 1800))
    image.convert('RGB').save(output, format='JPEG', quality=82)
    return 'data:image/jpeg;base64,' + base64.b64encode(output.getvalue()).decode('ascii')


def _ask(client, base, key, model, page, candidate, prompt, original=None):
    content = [{'type': 'text', 'text': prompt},
               {'type': 'image_url', 'image_url': {'url': _uri(page.copy())}},
               {'type': 'image_url', 'image_url': {'url': _uri(candidate.copy())}}]
    if original is not None:
        content.append({'type': 'image_url', 'image_url': {'url': _uri(original.copy())}})
    response = client.post(base.rstrip('/') + '/chat/completions',
        headers={'Authorization': 'Bearer ' + key},
        json={'model': model, 'messages': [{'role': 'user', 'content': content}],
              'temperature': 0, 'max_tokens': 400, 'enable_thinking': False}, timeout=90)
    if not response.ok:
        raise ValueError(f'图像复核接口 HTTP {response.status_code}')
    raw = response.json()['choices'][0]['message']['content']
    match = re.search(r'\{.*\}', raw, re.S)
    if not match:
        raise ValueError('图像复核没有返回 JSON')
    return json.loads(match.group())


def _bbox(value, seed):
    if not isinstance(value, list) or len(value) != 4 or any(type(x) not in (float, int) for x in value):
        raise ValueError('图像复核边界格式无效')
    x1, y1, x2, y2 = map(float, value)
    if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1) or (x2-x1)*(y2-y1) < .008:
        raise ValueError('图像复核边界超出页面或过小')
    if seed and len(seed) == 4 and all(isinstance(v, (int, float)) for v in seed):
        sx1, sy1, sx2, sy2 = seed
        if not (x1 <= sx1 + .025 and y1 <= sy1 + .025 and x2 >= sx2 - .025 and y2 >= sy2 - .025):
            raise ValueError('建议边界没有覆盖 MinerU 图像区域')
    return [x1, y1, x2, y2]


def verify_figure(pdf_path, image_path, output_path, page_number, seed, caption, *, base, key, model, client=None, review_guidance=''):
    """Return status and optional corrected path. Never replace the source image."""
    result = {'status': 'needs_review', 'model': model, 'reason': ''}
    if not Path(pdf_path).is_file() or not Path(image_path).is_file():
        result['reason'] = 'PDF 原页或 MinerU 图片不存在'; return result
    try:
        with pdfium.PdfDocument(str(pdf_path)) as pdf:
            if not 1 <= page_number <= len(pdf):
                raise ValueError('PDF 页码无效')
            page = pdf[page_number-1].render(scale=1.7).to_pil().convert('RGB')
        with Image.open(image_path) as source:
            candidate = source.convert('RGB')
        session = client or requests.Session()
        if client is None:
            session.trust_env = False
        prompt = ('第一张图是完整 PDF 页，第二张是 MinerU 提取的候选图。'
                  '只判断图形本体是否缺失：对照图中的标题、子图、模块、连线、坐标轴和标签。'
                  '图注在网页上另行展示；候选图没有包含图注、页码、正文或周围留白，不算截断。'
                  '如果图形本体完整，必须返回 complete=true，不要为了改变留白或重新裁紧而建议边框。'
                  '只输出 JSON：{"complete":true|false,"bbox":[x1,y1,x2,y2],"reason":"简短原因"}。'
                  'bbox 是第一张 PDF 页的归一化坐标，左上角(0,0)、右下角(1,1)。'
                  '仅当图形本体有实际缺失时，框住整个目标图（包括图内标题、所有线条和底部内容），四周留约 1% 安全边距；'
                  '不要框入相邻的另一幅图或大段正文。若完整，bbox 可设 null。'
                  f'目标图注：{caption[:500]}\n'
                  f'项目审查规则：{review_guidance[:1200]}')
        verdict = _ask(session, base, key, model, page, candidate, prompt)
        if type(verdict.get('complete')) is not bool:
            raise ValueError('图像复核没有明确判断')
        result['reason'] = str(verdict.get('reason') or '')[:200]
        if verdict['complete']:
            result['status'] = 'verified_original'; return result
        box = _bbox(verdict.get('bbox'), seed)
        left = int(box[0]*page.width); top = int(box[1]*page.height)
        right = int(box[2]*page.width); bottom = int(box[3]*page.height)
        corrected = page.crop((left, top, right, bottom))
        # A proposed replacement must be at least as wide in shape as a
        # candidate reported cut off horizontally. Otherwise it may discard
        # existing subfigures even when the model says it looks complete.
        horizontal = any(word in result['reason'].lower() for word in ('左', '右', 'left', 'right'))
        if horizontal and corrected.width / corrected.height < candidate.width / candidate.height * 1.05:
            result['reason'] = '建议重截区域比缺边候选图更窄，可能丢失已有子图；保留原图待核对'
            return result
        second = _ask(session, base, key, model, page, corrected,
            '第一张是 PDF 原页，第二张是建议重截图，第三张是原候选图。'
            '第二张必须包含第三张已有的全部子图、标题、模块、线条、标签，且补齐缺失部分。'
            '逐一检查 (a)(b) 等子图，不允许为了补右侧而丢左侧。'
            '只输出 JSON：{"complete":true|false,"reason":"简短原因"}。', original=candidate)
        if second.get('complete') is not True:
            result['reason'] = str(second.get('reason') or '重截后仍未通过完整性复核')[:200]
            return result
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        corrected.save(output_path, format='PNG')
        result.update(status='verified_crop', bbox=box, path=str(output_path))
    except (OSError, ValueError, KeyError, TypeError, requests.RequestException) as exc:
        result['reason'] = str(exc)[:200]
    return result
