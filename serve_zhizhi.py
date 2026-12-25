"""Serve the Zhizhi frontend and shared scholarly search workflow."""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import shutil
import socket
import subprocess
import time
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs, unquote, urlparse

import requests
from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parent / ".env")
from src.shared.zhizhi_translation import TranslationUnavailable, translate_paper, translate_texts, warmup_translation
from src.feature_02_literature_analysis.feature_02_02_paper_analysis.zhizhi_research import MAX_PDF_BYTES, analyze_paper, analyze_pdf, analyze_remote_paper, build_report
from src.feature_02_literature_analysis.feature_02_02_paper_analysis.zhizhi_llm import LLMUnavailable, analyze_paper as analyze_paper_llm
from src.feature_02_literature_analysis.feature_02_01_chat.zhizhi_chat import compact_history
from src.feature_02_literature_analysis.agent_graph import _choose_handoff, run_chat, run_initial_report
from src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research_jobs import active_job, control_job, create_job, public_job
from src.feature_02_literature_analysis.feature_02_01_chat.self_improvement import curate, learning_command, review_after_turn
from src.feature_02_literature_analysis.feature_02_01_chat.memory_commands import history_text, memory_text
from src.feature_02_literature_analysis.feature_02_02_paper_analysis import pdf_analysis_jobs
from src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion import field_discussion
from src.feature_03_field_landscape import field_landscape
from src.feature_02_literature_analysis.feature_02_02_paper_analysis.pdf_analysis_log import log_path
from src.feature_02_literature_analysis.feature_02_01_chat.session_goals import goal_status, pause_goal, start_goal
from src.feature_02_literature_analysis.feature_02_01_chat.zhizhi_knowledge import memories as chat_memories
from src.feature_02_literature_analysis.feature_02_02_paper_analysis import MineruParseError, parse_pdf
from src.feature_02_literature_analysis.feature_02_02_paper_analysis.figure_matcher import rank_model_figures
from src.shared.workspace_store import handle as handle_workspace, chat_context, append_chat
from src.shared.auth import COOKIE_NAME, SESSION_SECONDS, list_users, login, logout, register, storage_root, user_from_cookie

ROOT = Path(__file__).resolve().parent
FRONTEND = ROOT / "frontend"
UPLOAD_DIR = ROOT / "data" / "uploads"
PARSED_DIR = ROOT / "data" / "parsed"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
PARSED_DIR.mkdir(parents=True, exist_ok=True)

_log = logging.getLogger(__name__)


def render_model_page_images(pdf_path: Path, pages: list[int], prefix: str) -> list[dict]:
    """Crop one likely model figure around its Figure/Fig. caption."""
    executable = shutil.which("pdftoppm")
    text_executable = shutil.which("pdftotext")
    if not executable:
        return []
    figures = []
    for page in pages[:1]:
        output_root = UPLOAD_DIR / f"{prefix}_model_page_{page}"
        crop_args = []
        if text_executable:
            try:
                bbox = subprocess.run(
                    [text_executable, "-f", str(page), "-l", str(page), "-bbox", str(pdf_path), "-"],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=20,
                ).stdout
                words = [
                    (float(x1), float(y1), float(x2), float(y2), text)
                    for x1, y1, x2, y2, text in re.findall(
                        r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">(.*?)</word>', bbox, flags=re.IGNORECASE | re.DOTALL
                    )
                ]
                caption = next((word for word in words if re.match(r"^(figure|fig\.?)[\s-]*\d+", word[4].strip(), flags=re.IGNORECASE)), None)
                if caption:
                    same_line = [word for word in words if abs(word[1] - caption[1]) < 8]
                    x1 = max(0, min(word[0] for word in same_line) - 24)
                    x2 = max(word[2] for word in same_line) + 24
                    y1 = max(0, caption[1] - 330)
                    y2 = caption[3] + 28
                    scale = 130 / 72
                    crop_args = ["-x", str(round(x1 * scale)), "-y", str(round(y1 * scale)), "-W", str(round((x2 - x1) * scale)), "-H", str(round((y2 - y1) * scale))]
            except (OSError, subprocess.SubprocessError, ValueError):
                crop_args = []
        try:
            subprocess.run(
                [executable, "-f", str(page), "-l", str(page), "-png", "-r", "130", *crop_args, str(pdf_path), str(output_root)],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        rendered = Path(f"{output_root}-{page:02d}.png")
        if not rendered.is_file():
            matches = list(UPLOAD_DIR.glob(f"{output_root.name}-*.png"))
            rendered = matches[0] if matches else rendered
        if rendered.is_file():
            label = f"PDF 第 {page} 页模型图截图" if crop_args else f"PDF 第 {page} 页模型图候选页截图"
            figures.append({"page": page, "url": f"/api/uploads/{rendered.name}", "label": label})
    return figures


def enhance_report_with_llm(report: dict, parsed_root=PARSED_DIR, upload_root=UPLOAD_DIR) -> dict:
    from src.feature_02_literature_analysis.feature_02_02_paper_analysis.organizer import organize
    for paper in report.get('documents', []):
        if paper.get('parsedDocument', {}).get('status') == 'completed':
            try:
                paper['organizedAnalysis'] = organize(paper, parsed_root, guided=True)
            except requests.RequestException:
                paper['organizerError'] = '论文整理模型连接失败，请稍后重试。'
            except (ValueError, OSError, KeyError, TypeError) as exc:
                paper['organizerError'] = str(exc)[:200]
    if all(p.get('organizedAnalysis') or p.get('organizerError') for p in report.get('documents', [])):
        report['llm'] = {'enabled': True, 'model': os.getenv('ORGANIZER_MODEL', 'qwen3.7-plus'), 'agent': 'paper-organizer'}
        return report
    if not os.getenv("LLM_API_KEY") or not os.getenv("LLM_MODEL"):
        report["llm"] = {"enabled": False, "reason": "未配置 LLM_API_KEY 或 LLM_MODEL。"}
        return report
    for paper in report.get("documents", []):
        if paper.get('organizedAnalysis') or paper.get('organizerError'):
            continue
        try:
            paper["llmAnalysis"] = analyze_paper_llm(paper, upload_root)
        except (LLMUnavailable, requests.RequestException, KeyError, ValueError) as exc:
            paper["llmError"] = str(exc)[:180]
    report["llm"] = {"enabled": True, "model": os.getenv("LLM_MODEL")}
    return report


def parse_uploaded_document(asset_path, parsed_dir, filename, payload, progress=None, diagnostic=None):
    asset_name = asset_path.name
    parsed = None
    parse_error = None
    try:
        kwargs = {'progress': progress} if progress else {}
        if diagnostic:
            kwargs['diagnostic'] = diagnostic
        parsed = parse_pdf(asset_path, parsed_dir / asset_name[:-4], **kwargs)
    except MineruParseError as exc:
        parse_error = str(exc)

    try:
        record = analyze_pdf(payload, filename)
    except ValueError as exc:
        # Let MinerU's OCR/layout pipeline rescue scanned PDFs.
        if parsed and "几乎没有可提取文字" in str(exc):
            if diagnostic:
                diagnostic('INFO', 'pdf_text', 'PDF 文字层不足，使用 MinerU OCR 结果。')
            markdown_path = parsed_dir / asset_name[:-4] / str(parsed.get("markdown") or "")
            markdown = markdown_path.read_text(encoding="utf-8", errors="replace") if markdown_path.is_file() else ""
            if len(markdown.strip()) < 80:
                raise
            record = analyze_paper(
                {"id": f"upload:{asset_name[:-4]}", "title": Path(filename).stem, "firstAuthor": "上传文件", "keywords": []},
                pages=[markdown],
            )
            record["scope"] = "MinerU 解析全文"
            record["sourceNote"] = "PDF 文字层不足，当前分析依据 MinerU 解析结果；页码证据需回到原 PDF 核对。"
        else:
            raise
    record["id"] = f"upload:{asset_name[:-4]}"
    if parsed:
        if progress:
            progress('parsed')
        parsed["baseUrl"] = f"/api/parsed/{asset_name[:-4]}"
        selection = rank_model_figures(parsed_dir / asset_name[:-4], parsed, parsed["baseUrl"])
        record["modelFigureSelection"] = {key: value for key, value in selection.items() if key != "figures"}
        record["modelFigures"] = selection["figures"]
        if diagnostic:
            diagnostic('INFO', 'parsed', f"解析交付：{parsed.get('images', 0)} 张图片，{parsed.get('tables', 0)} 个表格。")
            if selection.get('status') in ('unavailable', 'failed') and selection.get('reason'):
                diagnostic('WARNING', 'figure_selection', selection['reason'])
        for key in ("markdown", "middleJson", "structuredContent"):
            if parsed.get(key):
                parsed[f"{key}Url"] = f"{parsed['baseUrl']}/{parsed[key]}"
        if parsed.get("package"):
            parsed["packageUrl"] = f"{parsed['baseUrl']}/{parsed['package']}"
        parsed["imagesUrl"] = f"{parsed['baseUrl']}/images/"
        record["parsedDocument"] = parsed
    else:
        record["modelFigures"] = []
        record["modelFigureSelection"] = {"status": "unavailable", "reason": "MinerU 解析失败，无法进行模型图向量匹配。"}
        record["parsedDocument"] = {"status": "failed", "engine": "MinerU", "error": parse_error or "解析未完成。"}
    record["localPdfUrl"] = f"/api/uploads/{asset_name}"
    return record


from src.feature_01_technical_search.search import search_papers, start_search, search_status, page_abstracts

class ZhizhiHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(FRONTEND), **kwargs)

    def send_json(self, status: HTTPStatus, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        if getattr(self, '_next_cookie', None):
            self.send_header('Set-Cookie', self._next_cookie)
            self._next_cookie = None
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError):
            pass  # The browser may leave the page while a translation finishes.

    def send_chat_event(self, kind, payload):
        if getattr(self, '_chat_disconnected', False):
            return
        try:
            if not getattr(self, '_chat_streaming', False):
                self.close_connection = True
                self._chat_streaming = True
                self.send_response(HTTPStatus.OK)
                self.send_header('Content-Type', 'application/x-ndjson; charset=utf-8')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Connection', 'close')
                self.end_headers()
            self.wfile.write((json.dumps({'type': kind, **payload}, ensure_ascii=False) + '\n').encode('utf-8'))
            self.wfile.flush()
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            self._chat_disconnected = True

    def finish_chat_response(self, status, payload):
        if getattr(self, '_chat_streaming', False):
            self.send_chat_event('error' if status >= 400 else 'result', payload)
        else:
            self.send_json(status, payload)

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.end_headers()

    def _current_user(self):
        return user_from_cookie(ROOT, self.headers.get('Cookie'))

    def _same_origin(self):
        origin = self.headers.get('Origin')
        return not origin or origin == f"http://{self.headers.get('Host', '')}"

    def _auth_post(self, path):
        if path not in ('/api/auth/register', '/api/auth/login', '/api/auth/logout'):
            return False
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 <= length <= 4096:
                raise ValueError('请求过大。')
            body = json.loads(self.rfile.read(length)) if length else {}
            if not isinstance(body, dict):
                raise ValueError('请求格式无效。')
            if path == '/api/auth/logout':
                logout(ROOT, self.headers.get('Cookie'))
                self._next_cookie = f'{COOKIE_NAME}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0'
                self.send_json(HTTPStatus.OK, {'ok': True})
                return True
            if path == '/api/auth/register':
                register(ROOT, body.get('name'), body.get('email'), body.get('password'))
            user, token = login(ROOT, body.get('email'), body.get('password'))
            self._next_cookie = (f'{COOKIE_NAME}={token}; HttpOnly; SameSite=Lax; Path=/; '
                                 f'Max-Age={SESSION_SECONDS}')
            self.send_json(HTTPStatus.OK, {'user': user})
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self.send_json(HTTPStatus.BAD_REQUEST, {'error': str(exc)})
        return True

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == '/api/auth/me':
            user = self._current_user()
            self.send_json(HTTPStatus.OK if user else HTTPStatus.UNAUTHORIZED,
                           {'user': user} if user else {'error': '请先登录。'})
            return
        if parsed.path == "/api/health":
            self.send_json(HTTPStatus.OK, {"ok": True, "service": "知之论文检索"})
            return
        if parsed.path.startswith('/api/'):
            user = self._current_user()
            if not user:
                self.send_json(HTTPStatus.UNAUTHORIZED, {'error': '请先登录。'})
                return
            if parsed.path == '/api/admin/users':
                if user['role'] != 'admin':
                    self.send_json(HTTPStatus.FORBIDDEN, {'error': '需要管理员权限。'})
                    return
                self.send_json(HTTPStatus.OK, {'users': list_users(ROOT)})
                return
            user_root = storage_root(ROOT, user)
            if parsed.path == '/api/field-landscape':
                values = parse_qs(parsed.query)
                try:
                    result = field_landscape.get(user_root, values.get('spaceId', [''])[0], values.get('id', [''])[0])
                    self.send_json(HTTPStatus.OK, result)
                except ValueError as exc:
                    self.send_json(HTTPStatus.BAD_REQUEST, {'error': str(exc)})
                return
            if parsed.path == '/api/field-discussion':
                query = parse_qs(parsed.query)
                space = query.get('spaceId', [''])[0]
                discussion = query.get('id', [''])[0]
                try:
                    result = (field_discussion.get_discussion(user_root, space, discussion) if discussion
                              else field_discussion.list_discussions(user_root, space))
                    self.send_json(HTTPStatus.OK, result)
                except ValueError as exc:
                    self.send_json(HTTPStatus.BAD_REQUEST, {'error': str(exc)})
                except Exception:
                    _log.exception('Failed to read field discussion in space %s.', space)
                    self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {'error': '暂时无法读取领域研讨，请重试。'})
                return
            if parsed.path == '/api/pdf-analysis/log':
                try:
                    query = parse_qs(parsed.query)
                    paper = query.get('paper', [''])[0]
                    target = log_path(user_root, query.get('batch', [''])[0], paper)
                    payload = target.read_bytes()
                except (ValueError, FileNotFoundError):
                    self.send_json(HTTPStatus.NOT_FOUND, {'error': '解析日志不存在。'})
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header('Content-Type', 'text/plain; charset=utf-8')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Content-Length', str(len(payload)))
                if query.get('download') == ['1']:
                    self.send_header('Content-Disposition', f'attachment; filename="pdf-{paper}-analysis.log"')
                self.end_headers()
                self.wfile.write(payload)
                return
            if parsed.path == '/api/pdf-analysis':
                try:
                    values = parse_qs(parsed.query)
                    self.send_json(HTTPStatus.OK, pdf_analysis_jobs.status(
                        user_root, values.get('spaceId', [''])[0], values.get('sessionId', [''])[0],
                        values.get('seen', [''])[0]))
                except ValueError as exc:
                    self.send_json(HTTPStatus.BAD_REQUEST, {'error': str(exc)})
                return
            if parsed.path == '/api/goal':
                try:
                    values = parse_qs(parsed.query)
                    space = values.get('spaceId', [''])[0]
                    session = values.get('sessionId', [''])[0]
                    cursor = max(0, int(values.get('cursor', ['0'])[0]))
                    self.send_json(HTTPStatus.OK, goal_status(user_root, space, session, cursor))
                except ValueError as exc:
                    self.send_json(HTTPStatus.BAD_REQUEST, {'error': str(exc)})
                return
            if parsed.path in ('/api/research/job', '/api/research/active'):
                try:
                    values = parse_qs(parsed.query)
                    if parsed.path.endswith('/job'):
                        job = public_job(user_root, values.get('id', [''])[0])
                    else:
                        job = active_job(user_root, values.get('spaceId', [''])[0],
                                         values.get('sessionId', [''])[0])
                    self.send_json(HTTPStatus.OK, {'job': job})
                except ValueError as exc:
                    self.send_json(HTTPStatus.BAD_REQUEST, {'error': str(exc)})
                return
            if handle_workspace(self, user_root):
                return
            upload_dir, parsed_dir = user_root / 'data' / 'uploads', user_root / 'data' / 'parsed'
        if parsed.path.startswith("/api/parsed/"):
            parts = [unquote(part) for part in parsed.path.removeprefix("/api/parsed/").split("/") if part]
            if len(parts) < 2:
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "解析资源不存在。"})
                return
            document_id = Path(parts[0]).name
            target = (parsed_dir / document_id / Path(*parts[1:])).resolve()
            try:
                target.relative_to(parsed_dir.resolve())
            except ValueError:
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "解析资源不存在。"})
                return
            content_types = {
                ".md": "text/markdown; charset=utf-8",
                ".json": "application/json; charset=utf-8",
                ".zip": "application/zip",
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".webp": "image/webp",
            }
            if target.suffix.lower() not in content_types or not target.is_file():
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "解析资源不存在。"})
                return
            payload = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_types[target.suffix.lower()])
            self.send_header("Content-Length", str(len(payload)))
            disposition = "attachment" if parse_qs(parsed.query).get("download") == ["1"] else "inline"
            self.send_header("Content-Disposition", f'{disposition}; filename="{target.name}"')
            self.end_headers()
            self.wfile.write(payload)
            return
        if parsed.path.startswith("/api/uploads/"):
            asset_name = Path(unquote(parsed.path.removeprefix("/api/uploads/"))).name
            asset = upload_dir / asset_name
            content_types = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
            if asset.suffix.lower() not in content_types or not asset.is_file():
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "文件不存在。"})
                return
            payload = asset.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_types[asset.suffix.lower()])
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Content-Disposition", "inline")
            self.end_headers()
            self.wfile.write(payload)
            return
        if parsed.path == "/api/search":
            values = parse_qs(parsed.query)
            if job_id := values.get('jobId', [''])[0]:
                try:
                    if 'abstracts' in values:
                        indexes = [int(i) for i in values['abstracts'][0].split(',')]
                        self.send_json(HTTPStatus.OK, page_abstracts(user['id'], job_id, indexes))
                        return
                    self.send_json(HTTPStatus.OK, search_status(user['id'], job_id))
                except ValueError as exc:
                    self.send_json(HTTPStatus.NOT_FOUND, {'error': str(exc)})
                return
            query = values.get("q", [""])[0].strip()
            year = values.get("year", ["all"])[0]
            access = values.get("access", ["all"])[0]
            sort = values.get("sort", ["relevance"])[0]
            if not query or len(query) > 200:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "请输入 1—200 个字符的检索词。"})
                return
            if year not in {"all", "5", "10"} or access not in {"all", "oa"} or sort not in {"relevance", "recent"}:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "检索条件无效。"})
                return
            try:
                if values.get('async', [''])[0] == '1':
                    self.send_json(HTTPStatus.ACCEPTED, start_search(user['id'], query, year, access, sort))
                    return
                result = search_papers(query, year, access, sort)
            except (requests.RequestException, ValueError):
                self.send_json(HTTPStatus.BAD_GATEWAY, {"error": "论文检索服务暂时不可用，请稍后重试。"})
                return
            self.send_json(HTTPStatus.OK, result)
            return
        super().do_GET()

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if not self._same_origin():
            self.send_json(HTTPStatus.FORBIDDEN, {'error': '跨站请求已拒绝。'})
            return
        if self._auth_post(path):
            return
        user = self._current_user()
        if not user:
            self.send_json(HTTPStatus.UNAUTHORIZED, {'error': '请先登录。'})
            return
        user_root = storage_root(ROOT, user)
        if path == '/api/field-landscape':
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 2048:
                    raise ValueError('请求大小无效。')
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise ValueError('请求格式无效。')
                if body.get('action') in ('rebuild_lineage', 'rebuild_analysis'):
                    result = field_landscape.rebuild_lineage(user_root, body.get('spaceId'), body.get('id'),
                                                              rebuild_analysis=body.get('action') == 'rebuild_analysis')
                else:
                    result = field_landscape.start(user_root, body.get('spaceId'), body.get('topic'))
                self.send_json(HTTPStatus.ACCEPTED, result)
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                self.send_json(HTTPStatus.BAD_REQUEST, {'error': str(exc)})
            return
        if path in ('/api/field-discussion', '/api/field-discussion/models'):
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 8192:
                    raise ValueError('研讨请求大小无效。')
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise ValueError('研讨请求格式无效。')
                space_id = str(body.get('spaceId') or '')
                if path.endswith('/models'):
                    result = field_discussion.start_model_comparison(user_root, space_id, body.get('id'))
                else:
                    result = field_discussion.start_discussion(user_root, space_id, body.get('topic'), body.get('paperIds'))
                self.send_json(HTTPStatus.ACCEPTED, result)
            except (ValueError, TypeError) as exc:
                self.send_json(HTTPStatus.BAD_REQUEST, {'error': str(exc)})
            return
        if path == '/api/research/control':
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 5000:
                    raise ValueError('任务操作请求过大。')
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise ValueError('任务操作格式无效。')
                job = control_job(user_root, str(body.get('id') or ''),
                                  str(body.get('action') or ''),
                                  paper_ids=body.get('paperIds'), aspects=body.get('aspects'))
                self.send_json(HTTPStatus.OK, {'job': job})
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                self.send_json(HTTPStatus.BAD_REQUEST, {'error': str(exc)})
            return
        upload_dir, parsed_dir = user_root / 'data' / 'uploads', user_root / 'data' / 'parsed'
        upload_dir.mkdir(parents=True, exist_ok=True)
        parsed_dir.mkdir(parents=True, exist_ok=True)
        if handle_workspace(self, user_root):
            return
        if path == '/api/memory':
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 2000:
                    raise ValueError('记忆请求过大。')
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise ValueError('记忆请求格式无效。')
                space_id, session_id = str(body.get('spaceId') or ''), str(body.get('sessionId') or '')
                chat_context(user_root, space_id, session_id)
                items = chat_memories(user_root, space_id, str(body.get('action') or 'list'),
                                      body.get('text') or '', str(body.get('kind') or 'goal'), body.get('id') or 0)
                self.send_json(HTTPStatus.OK, {'memories': items})
            except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
                self.send_json(HTTPStatus.BAD_REQUEST, {'error': str(exc)})
            return
        if path == '/api/pdf-analysis':
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 5000:
                    raise ValueError('论文任务请求大小无效。')
                body = json.loads(self.rfile.read(length))
                space, session = body['spaceId'], body['sessionId']
                if not isinstance(space, str) or not isinstance(session, str):
                    raise ValueError('论文任务会话无效。')
                pdf_analysis_jobs.start(user_root, space, session, body.get('filenames'), parse_uploaded_document,
                                        retry=body.get('retry', False))
                self.send_json(HTTPStatus.ACCEPTED, pdf_analysis_jobs.status(user_root, space, session))
            except (ValueError, KeyError, TypeError) as exc:
                self.send_json(HTTPStatus.BAD_REQUEST, {'error': str(exc)})
            return
        if path == "/api/upload":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= MAX_PDF_BYTES:
                    raise ValueError("PDF 文件需小于 15 MB。")
                if self.headers.get("Content-Type") != "application/pdf":
                    raise ValueError("仅支持 PDF 文件。")
                filename = unquote(self.headers.get("X-Filename", "paper.pdf"))[:200]
                payload = self.rfile.read(length)
                asset_name = f"{secrets.token_hex(12)}.pdf"
                asset_path = upload_dir / asset_name
                try:
                    asset_path.write_bytes(payload)
                    record = parse_uploaded_document(asset_path, parsed_dir, filename, payload)
                except Exception:
                    asset_path.unlink(missing_ok=True)
                    raise
            except (ValueError, TypeError) as exc:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self.send_json(HTTPStatus.OK, {"document": record})
            return
        if path in {"/api/analyze", "/api/report", "/api/assistant"}:
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 250_000:
                    raise ValueError("请求数据过大。")
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise ValueError("请求格式无效。")
                if path == "/api/analyze":
                    papers = body.get("papers")
                    if not isinstance(papers, list) or not 1 <= len(papers) <= 20 or any(not isinstance(item, dict) or not item.get("id") or not item.get("title") for item in papers):
                        raise ValueError("请选择 1—20 篇论文。")
                    report = build_report([analyze_remote_paper(paper) for paper in papers], str(body.get("query") or ""))
                    if body.get("useLLM") is True:
                        report = run_initial_report(report, lambda item: enhance_report_with_llm(item, parsed_dir, upload_dir))
                    self.send_json(HTTPStatus.OK, {"report": report})
                    return
                if path == "/api/report":
                    documents = body.get("documents")
                    if not isinstance(documents, list) or not 1 <= len(documents) <= 20 or any(not isinstance(item, dict) or not item.get("id") or not isinstance(item.get("sections"), dict) for item in documents):
                        raise ValueError("分析资料无效。")
                    report = build_report(documents, str(body.get("query") or ""))
                    if body.get("useLLM") is True:
                        report = run_initial_report(report, lambda item: enhance_report_with_llm(item, parsed_dir, upload_dir))
                    self.send_json(HTTPStatus.OK, {"report": report})
                    return
                question = str(body.get("question") or "").strip()
                if not 0 < len(question) <= 1000:
                    raise ValueError("请输入有效问题。")
                space_id, session_id = str(body.get('spaceId') or ''), str(body.get('sessionId') or '')
                _, session = chat_context(user_root, space_id, session_id)
                history = session.get('messages') or []
                command, _, argument = question.partition(' ')
                if command in ('/history', '/memory'):
                    answer = (history_text if command == '/history' else memory_text)(user_root, space_id, argument)
                    self.send_json(HTTPStatus.OK, {'answer': answer, 'control': True, 'plainText': True})
                    return
                if command in ('/learn', '/review'):
                    if command == '/review' and argument.strip():
                        raise ValueError('输入 /review 复盘当前会话。')
                    answer = learning_command(user_root, space_id, question, history)
                    self.send_json(HTTPStatus.OK, {'answer': answer, 'control': True})
                    return
                if command == '/goal':
                    argument = argument.strip()
                    if argument == 'stop':
                        pause_goal(user_root, session_id)
                    elif argument:
                        start_goal(user_root, space_id, session_id, argument, resume=argument == 'resume')
                    status = goal_status(user_root, space_id, session_id)
                    self.send_json(HTTPStatus.OK, {
                        'answer': '输入 /goal 目标 启动续跑，/goal stop 暂停，/goal resume 恢复。',
                        'control': True, **status,
                    })
                    return
                if goal_status(user_root, space_id, session_id)['goal']:
                    pause_goal(user_root, session_id, '收到新的用户消息。')
                    _, session = chat_context(user_root, space_id, session_id)
                    history = session.get('messages') or []
                report = session.get('report') or {}
                recent = [{'role': item.get('role'), 'text': str(item.get('text') or '')[:1000]}
                          for item in (session.get('messages') or [])[-6:] if isinstance(item, dict)]
                route = _choose_handoff(question, report, recent)
                if route[0] == 'multi_paper':
                    job = create_job(user_root, space_id, session_id, question)
                    self.send_json(HTTPStatus.ACCEPTED, {'job': job})
                    return
                summary, through = compact_history(session.get('messages') or [], session.get('chatSummary') or '', session.get('summaryThrough') or 0)
                steps = []

                def progress(message):
                    steps.append(message)
                    self.send_chat_event('progress', {'message': message})

                result = run_chat(question, report, session.get('messages') or [],
                                  root=user_root, user_id=user['id'], space_id=space_id, session_id=session_id,
                                  memories=chat_memories(user_root, space_id), summary=summary,
                                  preselected_route=route,
                                  progress=progress if 'application/x-ndjson' in self.headers.get('Accept', '') else None)
                if steps:
                    result['decision'] = {**(result.get('decision') or {}), 'progress': steps}
                focused_analysis = result.pop('_focusedAnalysis', None)
                result['messageCount'] = append_chat(user_root, space_id, session_id, question, result['answer'], summary, through,
                                                      result.get('citations'), result.get('agent') or 'zhizhi-chat', result.get('decision'),
                                                      secondary_analysis=focused_analysis,
                                                      secondary_paper_id=(result.get('secondaryAnalysis') or {}).get('paperId'))
                self.finish_chat_response(HTTPStatus.OK, result)
                review_after_turn(user_root, space_id, [
                    *history[-18:], {'role': 'user', 'text': question},
                    {'role': 'assistant', 'text': result['answer']},
                ])
                return
            except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
                self.finish_chat_response(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            except RuntimeError as exc:
                self.finish_chat_response(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
                return
            except Exception:
                if not getattr(self, '_chat_streaming', False):
                    raise
                self.finish_chat_response(HTTPStatus.BAD_GATEWAY, {"error": "处理论文问题时发生错误，请稍后重试。"})
                return
        if path == "/api/translate-texts":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 50000:
                    raise ValueError("翻译请求过大。")
                texts = json.loads(self.rfile.read(length)).get("texts")
                if not isinstance(texts, list) or not 1 <= len(texts) <= 30 or any(not isinstance(t, str) or len(t) > 6000 for t in texts):
                    raise ValueError("翻译文本无效。")
                self.send_json(HTTPStatus.OK, {"translations": translate_texts(texts), "engine": "Argos Translate"})
            except (ValueError, TypeError, AttributeError, json.JSONDecodeError) as exc:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except TranslationUnavailable as exc:
                self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc)})
            except Exception:
                self.send_json(HTTPStatus.BAD_GATEWAY, {"error": "本地翻译暂时不可用。"})
            return
        if path != "/api/translate":
            self.send_json(HTTPStatus.NOT_FOUND, {"error": "接口不存在。"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 32768:
                raise ValueError("请求过大。")
            paper = json.loads(self.rfile.read(length))
            title = paper["title"]
            summary = paper["summary"]
            abstract = paper.get("abstract", "")
            keywords = paper["keywords"]
            if (not isinstance(title, str) or not 0 < len(title) <= 500
                or not isinstance(summary, str) or len(summary) > 1500
                or not isinstance(abstract, str) or len(abstract) > 12000
                or not isinstance(keywords, list) or len(keywords) > 6
                or any(not isinstance(item, str) or len(item) > 100 for item in keywords)):
                raise ValueError("论文信息无效。")
        except (ValueError, KeyError, TypeError, json.JSONDecodeError):
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "论文信息无效。"})
            return
        try:
            translated = translate_paper({"title": title, "summary": summary, "abstract": abstract, "keywords": keywords})
        except TranslationUnavailable as exc:
            self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc)})
            return
        except Exception:
            self.send_json(HTTPStatus.BAD_GATEWAY, {"error": "本地翻译暂时不可用。"})
            return
        self.send_json(HTTPStatus.OK, translated)


class ExclusiveHTTPServer(ThreadingHTTPServer):
    _next_curator_check = 0.0

    def service_actions(self):
        now = time.monotonic()
        if now >= self._next_curator_check:
            self._next_curator_check = now + 60
            curate()

    def server_bind(self):
        if os.name == 'nt':
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


if __name__ == "__main__":
    from src.shared.pg_storage import connect as connect_postgres
    with connect_postgres() as database:
        database.execute('SELECT 1')
    port = int(os.getenv("ZHIZHI_PORT", "8502"))
    server = ExclusiveHTTPServer(("127.0.0.1", port), ZhizhiHandler)
    Thread(target=warmup_translation, name="translation-warmup", daemon=True).start()
    print(f"知之已启动：http://127.0.0.1:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
