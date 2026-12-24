import hashlib
import io
import json
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from yc_rag.app import Application
from yc_rag.tokenizer import tokenize


REPO_ROOT = Path(__file__).resolve().parents[1]
TEMP_BASE = REPO_ROOT / ".test-tmp"
TEMP_BASE.mkdir(parents=True, exist_ok=True)


class WorkspaceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        TEMP_BASE.mkdir(parents=True, exist_ok=True)
        self._workspace = Path(tempfile.mkdtemp(prefix="yc-rag-test-", dir=str(TEMP_BASE)))
        self.root = self._workspace
        self.addCleanup(shutil.rmtree, self._workspace, True)

    def make_app(self, *, assets: bool = True) -> Application:
        if assets:
            (self.root / "skills").mkdir(parents=True, exist_ok=True)
            (self.root / "plugins").mkdir(parents=True, exist_ok=True)
            for name in ("echo", "meeting_notes"):
                shutil.copytree(REPO_ROOT / "skills" / name, self.root / "skills" / name)
            shutil.copy2(REPO_ROOT / "plugins" / "example_plugin.py", self.root / "plugins" / "example_plugin.py")
        return Application(self.root)


class MockLLMState:
    def __init__(self, dimension: int = 12) -> None:
        self.dimension = dimension
        self.chat_requests: list[dict] = []
        self.requests = self.chat_requests
        self.embedding_requests: list[dict] = []
        self.final_answer = "这是模拟模型返回的最终答案。"
        self.tool_calls: list[dict] | None = None
        self.reject_tools = False
        self.chat_error: tuple[int, str] | None = None
        self.embedding_error: tuple[int, str] | None = None
        self.non_json = False
        self.delay = 0.0
        self.embedding_function = None
        self.last_chat_body: dict | None = None
        self.last_embedding_body: dict | None = None


def _hash_embedding(text: str, dimension: int) -> list[float]:
    vector = [0.0] * dimension
    tokens = tokenize(text) or [text]
    for token in tokens:
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        bucket = int.from_bytes(digest[:4], "big") % dimension
        vector[bucket] += 1.0
    if not any(vector):
        vector[0] = 1.0
    return vector


class _MockHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args) -> None:
        return

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_error_json(self, status: int, message: str) -> None:
        self._send_json(status, {"error": {"message": message, "type": "mock_error"}})

    def do_POST(self) -> None:
        state: MockLLMState = self.server.state  # type: ignore[attr-defined]
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_error_json(400, "invalid json")
            return
        path = urlsplit(self.path).path
        if state.delay:
            import time
            time.sleep(state.delay)
        if state.non_json:
            payload = b"this is not json"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        if path == "/v1/chat/completions":
            self._handle_chat(state, body)
            return
        if path == "/v1/embeddings":
            self._handle_embeddings(state, body)
            return
        self._send_error_json(404, "unknown mock endpoint")

    def _handle_chat(self, state: MockLLMState, body: dict) -> None:
        state.chat_requests.append(body)
        state.last_chat_body = body
        if state.chat_error:
            self._send_error_json(state.chat_error[0], state.chat_error[1])
            return
        if state.reject_tools and "tools" in body:
            self._send_error_json(400, "tools are not supported by this compatible endpoint")
            return
        messages = body.get("messages") or []
        has_tool_result = any(isinstance(message, dict) and message.get("role") == "tool" for message in messages)
        if state.tool_calls and "tools" in body and not has_tool_result:
            message = {"role": "assistant", "content": None, "tool_calls": state.tool_calls}
            finish_reason = "tool_calls"
        else:
            answer = state.final_answer(body) if callable(state.final_answer) else state.final_answer
            message = {"role": "assistant", "content": answer}
            finish_reason = "stop"
        self._send_json(
            200,
            {
                "id": "chatcmpl-mock",
                "object": "chat.completion",
                "model": body.get("model", "mock-chat"),
                "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 8, "total_tokens": 18},
            },
        )

    def _handle_embeddings(self, state: MockLLMState, body: dict) -> None:
        state.embedding_requests.append(body)
        state.last_embedding_body = body
        if state.embedding_error:
            self._send_error_json(state.embedding_error[0], state.embedding_error[1])
            return
        inputs = body.get("input")
        if not isinstance(inputs, list):
            self._send_error_json(400, "input must be a list")
            return
        data = []
        for index, text in enumerate(inputs):
            if state.embedding_function is not None:
                vector = state.embedding_function(text)
            else:
                vector = _hash_embedding(str(text), state.dimension)
            data.append({"object": "embedding", "index": index, "embedding": vector})
        self._send_json(
            200,
            {
                "object": "list",
                "data": data,
                "model": body.get("model", "mock-embedding"),
                "usage": {"prompt_tokens": 5, "total_tokens": 5},
            },
        )


class MockOpenAIServer:
    def __init__(self, dimension: int = 12) -> None:
        self.state = MockLLMState(dimension=dimension)
        self.server: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.base_url = ""

    def __enter__(self) -> "MockOpenAIServer":
        class Server(ThreadingHTTPServer):
            daemon_threads = True

        self.server = Server(("127.0.0.1", 0), _MockHandler)
        self.server.state = self.state  # type: ignore[attr-defined]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
        if self.thread is not None:
            self.thread.join(timeout=3)


def add_chat_model(
    app: Application,
    base_url: str,
    *,
    model: str = "mock-chat",
    key: str = "sk-test-secret-1234",
    display_name: str = "Mock 对话模型",
    model_id: str | None = None,
    activate: bool = True,
) -> dict:
    payload = {
        "display_name": display_name,
        "kind": "chat",
        "base_url": base_url,
        "api_key": key,
        "model": model,
    }
    if model_id:
        payload["id"] = model_id
    saved = app.models.save(payload)
    if activate:
        app.models.activate(saved["id"])
    return saved


def add_embedding_model(
    app: Application,
    base_url: str,
    *,
    model: str = "mock-embedding",
    key: str = "sk-embed-secret-5678",
    display_name: str = "Mock 嵌入模型",
    model_id: str | None = None,
    activate: bool = True,
) -> dict:
    payload = {
        "display_name": display_name,
        "kind": "embedding",
        "base_url": base_url,
        "api_key": key,
        "model": model,
    }
    if model_id:
        payload["id"] = model_id
    saved = app.models.save(payload)
    if activate:
        app.models.activate(saved["id"])
    return saved


def tool_call(name: str, arguments: dict, call_id: str = "call_mock_1") -> dict:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
    }


def build_zip(files: dict[str, bytes | str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def http_json(
    base_url: str,
    path: str,
    method: str = "GET",
    body: dict | None = None,
    headers: dict | None = None,
) -> tuple[int, dict]:
    request_headers = {"Accept": "application/json"}
    if body is not None:
        request_headers["Content-Type"] = "application/json"
    request_headers.update(headers or {})
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    request = urllib.request.Request(base_url + path, data=data, headers=request_headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            raw = response.read()
            return response.status, json.loads(raw.decode("utf-8")) if raw else {}
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read()
        finally:
            exc.close()
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            payload = {"raw": raw.decode("utf-8", "replace")}
        return exc.code, payload


def http_bytes(
    base_url: str,
    path: str,
    method: str = "GET",
    data: bytes | None = None,
    headers: dict | None = None,
) -> tuple[int, dict, bytes]:
    request = urllib.request.Request(base_url + path, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, dict(response.headers.items()), response.read()
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, dict(exc.headers.items()), exc.read()
        finally:
            exc.close()
