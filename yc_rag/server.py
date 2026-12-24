import base64
import binascii
import errno
import json
import logging
import re
import threading
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from . import __version__
from .app import Application
from .errors import AppError, NotFoundError, ValidationError
from .llm import LLMError, test_connection


LOGGER = logging.getLogger("yc_rag.http")
WEB_DIR = Path(__file__).resolve().parent / "web"
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
    "/favicon.ico": ("favicon.svg", "image/svg+xml"),
}
MAX_JSON_BODY = 12 * 1024 * 1024
MAX_UPLOAD_BODY = 134 * 1024 * 1024
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}
CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)


def _decode_data_url(value: str) -> str:
    if value.startswith("data:") and "," in value:
        header, payload = value.split(",", 1)
        if ";base64" in header.lower():
            return payload
    return value


class YCRagHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, server_address: tuple[str, int], handler_class, app: Application) -> None:
        self.app = app
        super().__init__(server_address, handler_class)


class RequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "YCRag/1.0"
    sys_version = ""

    @property
    def app(self) -> Application:
        return self.server.app

    def log_message(self, format: str, *args) -> None:
        LOGGER.info("%s - %s", self.address_string(), format % args)

    def handle(self) -> None:
        try:
            super().handle()
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            self.close_connection = True

    def _send_bytes(
        self,
        status: int,
        data: bytes,
        content_type: str,
        extra_headers: dict[str, str] | None = None,
        *,
        include_csp: bool = False,
    ) -> None:
        self._sent = True
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for key, value in SECURITY_HEADERS.items():
            self.send_header(key, value)
        if include_csp:
            self.send_header("Content-Security-Policy", CSP)
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _send_json(self, status: int, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, data, "application/json; charset=utf-8")

    def _serve_static(self, path: str) -> None:
        static = STATIC_FILES.get(path)
        if static is None:
            raise NotFoundError("页面不存在。")
        filename, content_type = static
        file_path = WEB_DIR / filename
        if not file_path.is_file():
            raise AppError(f"静态资源缺失：{filename}", 500)
        self._send_bytes(200, file_path.read_bytes(), content_type, include_csp=filename == "index.html")

    def _read_body(self, limit: int = MAX_JSON_BODY) -> bytes:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            return b""
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise ValidationError("Content-Length 请求头无效。") from exc
        if length < 0:
            raise ValidationError("Content-Length 请求头无效。")
        if length > limit:
            raise AppError("请求体过大，已拒绝处理。", 413)
        data = self.rfile.read(length) if length else b""
        if len(data) != length:
            raise ValidationError("请求体读取不完整，请重试。")
        return data

    def _read_json(self, limit: int = MAX_JSON_BODY) -> dict:
        raw = self._read_body(limit)
        if not raw:
            return {}
        try:
            payload = json.loads(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValidationError("请求体不是有效的 JSON。") from exc
        if not isinstance(payload, dict):
            raise ValidationError("请求体应为 JSON 对象。")
        return payload

    def _read_uploaded_zip(self) -> bytes:
        content_type = self.headers.get("Content-Type", "")
        lowered = content_type.lower()
        if lowered.startswith("application/json"):
            payload = self._read_json(MAX_UPLOAD_BODY)
            encoded = None
            for key in ("zip_base64", "content_base64", "file_base64", "zip", "content", "file"):
                value = payload.get(key)
                if isinstance(value, str) and value.strip():
                    encoded = value.strip()
                    break
            if not encoded:
                raise ValidationError("请在 JSON 中提供 zip_base64 或 content_base64 字段。")
            encoded = re.sub(r"\s+", "", _decode_data_url(encoded))
            try:
                data = base64.b64decode(encoded, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ValidationError("上传内容不是有效的 Base64 ZIP 数据。") from exc
            if not data:
                raise ValidationError("上传的 ZIP 文件为空。")
            return data
        if lowered.startswith("multipart/form-data"):
            raw = self._read_body(MAX_UPLOAD_BODY)
            header = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8")
            try:
                message = BytesParser(policy=policy.default).parsebytes(header + raw)
            except Exception as exc:
                raise ValidationError("无法解析表单上传内容。") from exc
            if not message.is_multipart():
                raise ValidationError("表单格式无效，应为 multipart/form-data。")
            for part in message.iter_parts():
                if part.get_content_disposition() != "form-data":
                    continue
                name = part.get_param("name", header="content-disposition")
                filename = part.get_filename()
                if filename is None and name not in {"file", "zip", "archive"}:
                    continue
                payload = part.get_payload(decode=True)
                if isinstance(payload, bytes) and payload:
                    return payload
            raise ValidationError("表单中没有找到 ZIP 文件。")
        if lowered.startswith(("application/zip", "application/x-zip-compressed", "application/octet-stream")):
            return self._read_body(MAX_UPLOAD_BODY)
        raise ValidationError("请使用 multipart/form-data 或 JSON（zip_base64）上传 ZIP 文件。")

    def _segments(self, path: str) -> list[str]:
        return [unquote(part) for part in path.strip("/").split("/") if part]

    def _handle(self, method: str) -> None:
        self._sent = False
        try:
            parsed = urlsplit(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)
            if not path.startswith("/api/"):
                if method in {"GET", "HEAD"}:
                    self._serve_static(path)
                else:
                    raise NotFoundError("接口不存在。")
                return
            segments = self._segments(path)
            if method == "GET":
                self._route_get(segments, query)
            elif method == "POST":
                self._route_post(segments)
            elif method == "PATCH":
                self._route_patch(segments)
            elif method == "DELETE":
                self._route_delete(segments)
            else:
                raise AppError("不支持的请求方法。", 405)
        except AppError as exc:
            if not self._sent:
                self._send_json(exc.status_code, {"error": exc.message})
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            LOGGER.info("客户端提前关闭了连接")
        except Exception:
            LOGGER.exception("请求处理失败：%s %s", method, self.path)
            if not self._sent:
                try:
                    self._send_json(500, {"error": "服务器内部错误，请查看运行 YC-RAG 的终端日志。"})
                except OSError:
                    pass

    def do_GET(self) -> None:
        self._handle("GET")

    def do_HEAD(self) -> None:
        self._handle("HEAD")

    def do_POST(self) -> None:
        self._handle("POST")

    def do_PATCH(self) -> None:
        self._handle("PATCH")

    def do_DELETE(self) -> None:
        self._handle("DELETE")

    def _route_get(self, segments: list[str], query: dict[str, list[str]]) -> None:
        if segments == ["api", "health"]:
            self._send_json(200, {"ok": True, "version": __version__})
            return
        if segments == ["api", "status"]:
            self._send_json(200, self.app.status())
            return
        if segments == ["api", "tools"]:
            self._send_json(200, {"tools": self.app.registry.list_tools()})
            return
        if segments == ["api", "models"]:
            self._send_json(200, self.app.models.list_public())
            return
        if segments == ["api", "knowledge"]:
            self._send_json(200, {"indexes": self.app.knowledge.list_indexes()})
            return
        if len(segments) == 3 and segments[:2] == ["api", "knowledge"]:
            preview_raw = (query.get("preview") or ["10"])[0]
            try:
                preview = int(preview_raw)
            except ValueError as exc:
                raise ValidationError("preview 必须是整数。") from exc
            self._send_json(200, self.app.knowledge.get_detail(segments[2], preview=preview))
            return
        if len(segments) == 4 and segments[:2] == ["api", "knowledge"] and segments[3] == "export":
            data, filename = self.app.knowledge.export_zip(segments[2])
            self._send_bytes(
                200,
                data,
                "application/zip",
                {"Content-Disposition": f'attachment; filename="{filename}"'},
            )
            return
        if segments == ["api", "skills"]:
            self._send_json(200, self.app.skills.list_public())
            return
        if len(segments) == 3 and segments[:2] == ["api", "skills"]:
            self._send_json(200, {"skill": self.app.skills.get_public(segments[2])})
            return
        if segments == ["api", "mcp"]:
            self._send_json(200, {"servers": self.app.mcp.list_status()})
            return
        raise NotFoundError("接口不存在。")

    def _route_post(self, segments: list[str]) -> None:
        if segments == ["api", "chat"]:
            payload = self._read_json()
            result = self.app.agent.handle_chat(
                payload.get("message"),
                history=payload.get("history"),
                index_ids=payload.get("index_ids"),
            )
            self._send_json(200, result)
            return
        if segments == ["api", "models"]:
            payload = self._read_json()
            saved = self.app.models.save(payload)
            self._send_json(200, {"model": saved})
            return
        if segments == ["api", "models", "test"]:
            payload = self._read_json()
            self._test_model(payload)
            return
        if len(segments) == 4 and segments[:2] == ["api", "models"] and segments[3] == "test":
            payload = self._read_json()
            payload["id"] = segments[2]
            self._test_model(payload)
            return
        if len(segments) == 4 and segments[:2] == ["api", "models"] and segments[3] == "activate":
            activated = self.app.models.activate(segments[2])
            self._send_json(200, {"model": activated, "state": self.app.models.list_public()})
            return
        if segments == ["api", "knowledge"]:
            payload = self._read_json()
            source_type = payload.get("source_type") or payload.get("type")
            title = payload.get("title")
            if title is not None and not isinstance(title, str):
                raise ValidationError("title 必须是字符串。")
            if source_type == "url":
                result = self.app.knowledge.add_url(payload.get("url") or "", title=title)
            elif source_type == "text":
                result = self.app.knowledge.add_text(title, payload.get("text") or "")
            elif source_type == "file":
                filename = payload.get("filename") or "上传文件.txt"
                if not isinstance(filename, str):
                    raise ValidationError("filename 必须是字符串。")
                result = self.app.knowledge.add_text(
                    title,
                    payload.get("content", payload.get("text", "")),
                    source_type="file",
                    filename=filename,
                )
            else:
                raise ValidationError("source_type 必须是 url、text 或 file。")
            self._send_json(201, result)
            return
        if segments == ["api", "knowledge", "import"]:
            data = self._read_uploaded_zip()
            result = self.app.knowledge.import_zip(data)
            self._send_json(201, result)
            return
        if segments in (["api", "search"], ["api", "knowledge", "search"]):
            payload = self._read_json()
            result = self.app.knowledge.search(
                payload.get("query"),
                index_ids=payload.get("index_ids"),
                top_k=payload.get("top_k", 8),
            )
            self._send_json(200, result)
            return
        if segments in (["api", "skills", "install"], ["api", "skills"]):
            data = self._read_uploaded_zip()
            skill = self.app.skills.install_zip(data)
            self.app.sync_skill_tools()
            self._send_json(201, {"skill": skill})
            return
        if segments == ["api", "mcp"]:
            payload = self._read_json()
            server = self.app.mcp.upsert_server(payload)
            self._send_json(200, {"server": server})
            return
        if len(segments) == 4 and segments[:2] == ["api", "mcp"] and segments[3] == "reconnect":
            self._send_json(200, {"server": self.app.mcp.reconnect(segments[2])})
            return
        raise NotFoundError("接口不存在。")

    def _test_model(self, payload: dict) -> None:
        config = self.app.models.resolve_test_config(payload)
        try:
            result = test_connection(config)
        except LLMError as exc:
            self._send_json(200, {"ok": False, "error": exc.message})
            return
        self._send_json(200, result)

    def _route_patch(self, segments: list[str]) -> None:
        if len(segments) == 3 and segments[:2] == ["api", "knowledge"]:
            payload = self._read_json()
            if "enabled" not in payload:
                raise ValidationError("缺少 enabled 字段。")
            meta = self.app.knowledge.set_enabled(segments[2], payload["enabled"])
            self._send_json(200, {"index": meta})
            return
        if len(segments) == 3 and segments[:2] == ["api", "skills"]:
            payload = self._read_json()
            if "enabled" not in payload:
                raise ValidationError("缺少 enabled 字段。")
            skill = self.app.skills.set_enabled(segments[2], payload["enabled"])
            self.app.sync_skill_tools()
            self._send_json(200, {"skill": skill})
            return
        if len(segments) == 3 and segments[:2] == ["api", "mcp"]:
            payload = self._read_json()
            if "enabled" not in payload:
                raise ValidationError("缺少 enabled 字段。")
            server = self.app.mcp.set_enabled(segments[2], payload["enabled"])
            self._send_json(200, {"server": server})
            return
        raise NotFoundError("接口不存在。")

    def _route_delete(self, segments: list[str]) -> None:
        if len(segments) == 3 and segments[:2] == ["api", "models"]:
            self.app.models.delete(segments[2])
            self._send_json(200, {"deleted": segments[2], "state": self.app.models.list_public()})
            return
        if len(segments) == 3 and segments[:2] == ["api", "knowledge"]:
            self.app.knowledge.delete(segments[2])
            self._send_json(200, {"deleted": segments[2]})
            return
        if len(segments) == 3 and segments[:2] == ["api", "skills"]:
            self.app.skills.delete(segments[2])
            self.app.sync_skill_tools()
            self._send_json(200, {"deleted": segments[2]})
            return
        if len(segments) == 3 and segments[:2] == ["api", "mcp"]:
            self.app.mcp.delete_server(segments[2])
            self._send_json(200, {"deleted": segments[2]})
            return
        raise NotFoundError("接口不存在。")


def _is_address_in_use(exc: OSError) -> bool:
    return exc.errno in {errno.EADDRINUSE, errno.EACCES} or getattr(exc, "winerror", None) in {10048, 10013}


def create_server(
    app: Application,
    host: str = "127.0.0.1",
    port: int = 8770,
    *,
    attempts: int = 50,
) -> YCRagHTTPServer:
    if port == 0:
        return YCRagHTTPServer((host, 0), RequestHandler, app)
    last_error: OSError | None = None
    for offset in range(max(1, attempts)):
        candidate = port + offset
        if candidate > 65535:
            break
        try:
            return YCRagHTTPServer((host, candidate), RequestHandler, app)
        except OSError as exc:
            if not _is_address_in_use(exc):
                raise
            last_error = exc
    raise AppError(f"端口 {port} 起连续 {attempts} 个端口均无法使用：{last_error}", 500)


def start_background_server(
    app: Application,
    host: str = "127.0.0.1",
    port: int = 0,
) -> tuple[YCRagHTTPServer, threading.Thread, str]:
    server = create_server(app, host=host, port=port)
    thread = threading.Thread(target=server.serve_forever, name="yc-rag-http", daemon=True)
    thread.start()
    bound_host, bound_port = server.server_address[:2]
    return server, thread, f"http://{bound_host}:{bound_port}"
