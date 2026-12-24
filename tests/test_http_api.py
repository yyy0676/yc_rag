import base64
import io
import json
import shutil
import sys
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from support import (
    REPO_ROOT,
    MockOpenAIServer,
    WorkspaceTestCase,
    build_zip,
    http_bytes,
    http_json,
    tool_call,
)

from yc_rag.server import create_server, start_background_server


ARTICLE_HTML = """<!doctype html><html><head><title>HTTP API 测试页</title></head><body>
<header>noise header</header><main><h1>HTTP API 测试页</h1>
<h2 id="cache">浏览器缓存</h2><p>缓存可以复用响应，Cache-Control 控制缓存策略。</p>
<h2 id="fetch">Fetch</h2><p>fetch() 返回 Promise，解析为 Response 对象。</p></main>
<footer>noise footer</footer></body></html>"""


class ArticlePageHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args) -> None:
        return

    def do_GET(self) -> None:
        body = ARTICLE_HTML.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def multipart_file(field_name: str, filename: str, data: bytes, content_type: str = "application/zip") -> tuple[bytes, str]:
    boundary = "----ycragtestboundary7MA4YWxkTrZu0gW"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n"
    ).encode("utf-8") + data + f"\r\n--{boundary}--\r\n".encode("utf-8")
    return body, f"multipart/form-data; boundary={boundary}"


class HttpApiTests(WorkspaceTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.mock_context = MockOpenAIServer(dimension=6)
        self.mock = self.mock_context.__enter__()
        self.addCleanup(self.mock_context.__exit__, None, None, None)
        self.app = self.make_app(assets=True)
        self.server, self.thread, self.base = start_background_server(self.app, port=0)
        self.addCleanup(self._stop_server)

    def _stop_server(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=3)
            self.app.shutdown()

    def test_static_pages_health_and_unknown_routes(self) -> None:
        status, headers, body = http_bytes(self.base, "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        self.assertIn("Content-Security-Policy", headers)
        html = body.decode("utf-8")
        for text in ("YC-RAG", "对话", "知识库", "Skills", "MCP", "模型设置", "清空对话", "知识范围"):
            self.assertIn(text, html)
        self.assertNotIn("http://", html.replace("http://www.w3.org", ""))
        for path, content_type in (("/styles.css", "text/css"), ("/app.js", "text/javascript"), ("/favicon.svg", "image/svg+xml")):
            status, headers, body = http_bytes(self.base, path)
            self.assertEqual(status, 200)
            self.assertIn(content_type, headers.get("Content-Type", ""))
            self.assertTrue(body)
        status, payload = http_json(self.base, "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        status, payload = http_json(self.base, "/api/models")
        self.assertEqual(status, 200)
        self.assertEqual(payload["models"], [])
        self.assertIsNone(payload["active_chat_id"])
        status, payload = http_json(self.base, "/api/unknown")
        self.assertEqual(status, 404)
        self.assertIn("error", payload)
        status, payload = http_json(self.base, "/nope")
        self.assertEqual(status, 404)

    def test_models_api_masking_crud_test_activate(self) -> None:
        raw_key = "sk-very-secret-key-1234"
        status, created = http_json(
            self.base,
            "/api/models",
            "POST",
            {"display_name": "HTTP 对话", "kind": "chat", "base_url": self.mock.base_url, "model": "mock-chat", "api_key": raw_key},
        )
        self.assertEqual(status, 200)
        model = created["model"]
        model_id = model["id"]
        self.assertEqual(model["api_key"], "****1234")
        self.assertTrue(model["has_api_key"])
        self.assertNotIn(raw_key, json.dumps(created, ensure_ascii=False))
        config_text = (self.root / "data" / "config.json").read_text(encoding="utf-8")
        self.assertIn(raw_key, config_text)

        status, listing = http_json(self.base, "/api/models")
        self.assertEqual(status, 200)
        self.assertEqual(listing["active_chat_id"], model_id)
        self.assertEqual(listing["models"][0]["api_key"], "****1234")
        self.assertNotIn(raw_key, json.dumps(listing, ensure_ascii=False))

        status, updated = http_json(self.base, "/api/models", "POST", {"id": model_id, "display_name": "改名后的对话", "api_key": ""})
        self.assertEqual(status, 200)
        self.assertEqual(updated["model"]["display_name"], "改名后的对话")
        self.assertEqual(updated["model"]["api_key"], "****1234")
        self.assertIn(raw_key, (self.root / "data" / "config.json").read_text(encoding="utf-8"))
        status, updated = http_json(self.base, "/api/models", "POST", {"id": model_id, "api_key": "sk-new-secret-9876"})
        self.assertEqual(updated["model"]["api_key"], "****9876")
        self.assertIn("sk-new-secret-9876", (self.root / "data" / "config.json").read_text(encoding="utf-8"))

        status, embedding = http_json(
            self.base,
            "/api/models",
            "POST",
            {"display_name": "HTTP 嵌入", "kind": "embedding", "base_url": self.mock.base_url, "model": "mock-embedding", "api_key": "sk-embed-secret-5555"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(embedding["model"]["api_key"], "****5555")
        status, listing = http_json(self.base, "/api/models")
        self.assertEqual(listing["active_chat_id"], model_id)
        self.assertEqual(listing["active_embedding_id"], embedding["model"]["id"])

        self.mock.state.final_answer = "OK"
        status, tested = http_json(self.base, "/api/models/test", "POST", {"id": model_id})
        self.assertEqual(status, 200)
        self.assertTrue(tested["ok"])
        self.assertIn("连接成功", tested["message"])
        self.assertIn("OK", tested["message"])
        status, tested = http_json(self.base, f"/api/models/{embedding['model']['id']}/test", "POST", {})
        self.assertEqual(status, 200)
        self.assertTrue(tested["ok"])
        self.assertEqual(tested["dimension"], 6)
        status, tested = http_json(self.base, "/api/models/test", "POST", {"kind": "chat", "base_url": self.mock.base_url, "model": "mock-chat"})
        self.assertEqual(status, 200)
        self.assertFalse(tested["ok"])
        self.assertIn("API Key", tested["error"])

        status, second = http_json(
            self.base,
            "/api/models",
            "POST",
            {"display_name": "第二个对话", "kind": "chat", "base_url": self.mock.base_url, "model": "mock-chat-2", "api_key": "sk-second-key-0000"},
        )
        self.assertEqual(status, 200)
        second_id = second["model"]["id"]
        status, listed = http_json(self.base, "/api/models")
        self.assertEqual(listed["active_chat_id"], model_id)
        status, activated = http_json(self.base, f"/api/models/{second_id}/activate", "POST", {})
        self.assertEqual(status, 200)
        self.assertEqual(activated["state"]["active_chat_id"], second_id)

        status, invalid = http_json(self.base, "/api/models", "POST", {"display_name": "Bad", "kind": "chat", "base_url": "not-a-url", "model": "x"})
        self.assertEqual(status, 400)
        self.assertIn("Base URL", invalid["error"])
        status, invalid = http_json(self.base, "/api/models", "POST", {"display_name": "", "kind": "chat", "base_url": self.mock.base_url, "model": "x"})
        self.assertEqual(status, 400)
        status, missing = http_json(self.base, "/api/models/missing/activate", "POST", {})
        self.assertEqual(status, 404)

        status, tested = http_json(self.base, "/api/models/test", "POST", {"id": second_id})
        self.assertEqual(status, 200)
        self.assertTrue(tested["ok"])

        status, deleted = http_json(self.base, f"/api/models/{second_id}", "DELETE")
        self.assertEqual(status, 200)
        self.assertIsNone(deleted["state"]["active_chat_id"])
        status, missing = http_json(self.base, f"/api/models/{second_id}", "DELETE")
        self.assertEqual(status, 404)
        status_text = json.dumps(http_json(self.base, "/api/status")[1], ensure_ascii=False)
        self.assertNotIn(raw_key, status_text)
        self.assertNotIn("sk-new-secret-9876", status_text)

    def test_knowledge_api_url_text_file_search_export_import_toggle_delete(self) -> None:
        page_server = ThreadingHTTPServer(("127.0.0.1", 0), ArticlePageHandler)
        page_server.daemon_threads = True
        page_thread = threading.Thread(target=page_server.serve_forever, daemon=True)
        page_thread.start()
        try:
            page_url = f"http://127.0.0.1:{page_server.server_address[1]}/article"
            status, result = http_json(self.base, "/api/knowledge", "POST", {"source_type": "url", "url": page_url})
            self.assertEqual(status, 201)
            url_index = result["index"]
            self.assertEqual(url_index["source_type"], "url")
            self.assertEqual(url_index["title"], "HTTP API 测试页")
            self.assertEqual(url_index["embedding_status"], "none")
            self.assertGreaterEqual(url_index["chunk_count"], 2)
        finally:
            page_server.shutdown()
            page_server.server_close()
            page_thread.join(timeout=3)

        url_meta = self.app.knowledge.get_meta(url_index["id"])
        content = (self.root / "data" / "knowledge" / url_meta["id"] / "content.txt").read_text(encoding="utf-8")
        self.assertIn("缓存可以复用响应", content)
        self.assertNotIn("noise header", content)
        self.assertNotIn("noise footer", content)

        status, text_result = http_json(
            self.base, "/api/knowledge", "POST", {"source_type": "text", "title": "粘贴的向量笔记", "text": "# 粘贴的向量笔记\n\n这里说明向量检索和混合召回。"}
        )
        self.assertEqual(status, 201)
        text_index = text_result["index"]
        status, file_result = http_json(
            self.base,
            "/api/knowledge",
            "POST",
            {"source_type": "file", "filename": "guide.md", "content": "# 文件指南\n\n文件入库内容与排错步骤。"},
        )
        self.assertEqual(status, 201)
        file_index = file_result["index"]
        self.assertEqual(file_index["filename"], "guide.md")
        self.assertEqual(file_index["source_type"], "file")
        status, bad = http_json(self.base, "/api/knowledge", "POST", {"source_type": "file", "filename": "guide.pdf", "content": "x"})
        self.assertEqual(status, 400)
        self.assertIn("仅支持", bad["error"])
        status, bad = http_json(self.base, "/api/knowledge", "POST", {"source_type": "unknown"})
        self.assertEqual(status, 400)

        status, listing = http_json(self.base, "/api/knowledge")
        self.assertEqual(status, 200)
        self.assertEqual(len(listing["indexes"]), 3)
        status, detail = http_json(self.base, f"/api/knowledge/{url_meta['id']}?preview=1")
        self.assertEqual(status, 200)
        self.assertEqual(len(detail["chunks"]), 1)
        self.assertEqual(detail["index"]["id"], url_meta["id"])
        self.assertIn("缓存", detail["index"]["title"] + detail["chunks"][0]["heading"])

        status, search = http_json(self.base, "/api/search", "POST", {"query": "缓存", "top_k": 5})
        self.assertEqual(status, 200)
        self.assertTrue(search["results"])
        self.assertTrue(any(item["index_id"] == url_meta["id"] for item in search["results"]))
        self.assertTrue(any(item["url"].endswith("#cache") for item in search["results"]))
        status, search = http_json(self.base, "/api/knowledge/search", "POST", {"query": "向量检索", "top_k": 5})
        self.assertEqual(status, 200)
        self.assertEqual(search["results"][0]["index_id"], text_index["id"])
        status, search = http_json(self.base, "/api/search", "POST", {"query": "   "})
        self.assertEqual(status, 400)

        status, toggled = http_json(self.base, f"/api/knowledge/{url_meta['id']}", "PATCH", {"enabled": False})
        self.assertEqual(status, 200)
        self.assertFalse(toggled["index"]["enabled"])
        status, search = http_json(self.base, "/api/search", "POST", {"query": "缓存", "top_k": 5})
        self.assertEqual(search["results"], [])
        status, bad = http_json(self.base, f"/api/knowledge/{url_meta['id']}", "PATCH", {"enabled": "no"})
        self.assertEqual(status, 400)
        http_json(self.base, f"/api/knowledge/{url_meta['id']}", "PATCH", {"enabled": True})
        status, search = http_json(self.base, "/api/search", "POST", {"query": "缓存", "top_k": 5})
        self.assertTrue(search["results"])

        status, headers, exported = http_bytes(self.base, f"/api/knowledge/{text_index['id']}/export")
        self.assertEqual(status, 200)
        self.assertIn("application/zip", headers.get("Content-Type", ""))
        self.assertIn("attachment", headers.get("Content-Disposition", ""))
        with zipfile.ZipFile(io.BytesIO(exported)) as archive:
            self.assertEqual(set(archive.namelist()), {"meta.json", "content.txt", "chunks.jsonl", "index.sqlite"})

        status, imported = http_json(self.base, "/api/knowledge/import", "POST", {"zip_base64": base64.b64encode(exported).decode("ascii")})
        self.assertEqual(status, 201)
        self.assertNotEqual(imported["index"]["id"], text_index["id"])
        self.assertEqual(imported["index"]["title"], "粘贴的向量笔记")
        self.assertEqual(imported["warnings"], [])
        status, listing = http_json(self.base, "/api/knowledge")
        self.assertEqual(len(listing["indexes"]), 4)
        status, search = http_json(self.base, "/api/search", "POST", {"query": "向量检索", "top_k": 10})
        self.assertEqual({item["index_id"] for item in search["results"]}, {text_index["id"], imported["index"]["id"]})

        status, bad = http_json(self.base, "/api/knowledge/import", "POST", {"zip_base64": "not-base64!!"})
        self.assertEqual(status, 400)
        status, bad = http_json(self.base, "/api/knowledge/import", "POST", {"zip_base64": base64.b64encode(b"not a zip").decode()})
        self.assertEqual(status, 400)

        status, deleted = http_json(self.base, f"/api/knowledge/{file_index['id']}", "DELETE")
        self.assertEqual(status, 200)
        self.assertFalse((self.root / "data" / "knowledge" / file_index["id"]).exists())
        status, missing = http_json(self.base, f"/api/knowledge/{file_index['id']}", "GET")
        self.assertEqual(status, 404)
        status, missing = http_json(self.base, "/api/knowledge/..%2Fconfig", "GET")
        self.assertEqual(status, 404)
        status, missing = http_json(self.base, "/api/knowledge/..%2Fconfig", "DELETE")
        self.assertEqual(status, 404)
        self.assertTrue((self.root / "data" / "knowledge").is_dir())

    def test_skills_api_install_multipart_json_toggle_detail_delete(self) -> None:
        status, listing = http_json(self.base, "/api/skills")
        self.assertEqual(status, 200)
        self.assertEqual({item["id"] for item in listing["skills"]}, {"echo", "meeting_notes"})
        self.assertEqual(listing["errors"], [])
        for item in listing["skills"]:
            self.assertNotIn("body", item)
            self.assertNotIn("content", item)
        status, tools = http_json(self.base, "/api/tools")
        tool_names = {tool["name"] for tool in tools["tools"]}
        self.assertTrue({"knowledge_search", "current_time", "skill_echo", "skill_meeting_notes"} <= tool_names)
        status, detail = http_json(self.base, "/api/skills/echo")
        self.assertEqual(status, 200)
        self.assertIn("entry: main.py", detail["skill"]["content"])
        self.assertIn("stdin", detail["skill"]["body"])
        status, missing = http_json(self.base, "/api/skills/missing")
        self.assertEqual(status, 404)

        status, chat = http_json(self.base, "/api/chat", "POST", {"message": "/echo 来自 API"})
        self.assertEqual(status, 200)
        self.assertEqual(chat["answer"], "Echo: 来自 API")
        self.assertEqual(chat["skill"]["slash"], "/echo")

        status, disabled = http_json(self.base, "/api/skills/echo", "PATCH", {"enabled": False})
        self.assertEqual(status, 200)
        self.assertFalse(disabled["skill"]["enabled"])
        status, tools = http_json(self.base, "/api/tools")
        self.assertNotIn("skill_echo", {tool["name"] for tool in tools["tools"]})
        status, chat = http_json(self.base, "/api/chat", "POST", {"message": "/echo hi"})
        self.assertEqual(status, 400)
        self.assertIn("已停用", chat["error"])
        status, enabled = http_json(self.base, "/api/skills/echo", "PATCH", {"enabled": True})
        self.assertTrue(enabled["skill"]["enabled"])

        api_skill_zip = build_zip(
            {
                "api_skill/SKILL.md": "---\nname: api_skill\ndescription: Installed over HTTP\nslash: /api_skill\nversion: 1.0.0\nentry: main.py\n---\n\nScript skill.\n",
                "api_skill/main.py": "import json, sys\nprint('API-SKILL:' + json.loads(sys.stdin.read())['input'])\n",
            }
        )
        body, content_type = multipart_file("file", "api_skill.zip", api_skill_zip)
        status, headers, raw = http_bytes(self.base, "/api/skills/install", "POST", body, {"Content-Type": content_type})
        self.assertEqual(status, 201, raw.decode("utf-8", "replace"))
        installed = json.loads(raw.decode("utf-8"))["skill"]
        self.assertEqual(installed["id"], "api_skill")
        status, tools = http_json(self.base, "/api/tools")
        self.assertIn("skill_api_skill", {tool["name"] for tool in tools["tools"]})
        status, chat = http_json(self.base, "/api/chat", "POST", {"message": "/api_skill 你好"})
        self.assertEqual(status, 200)
        self.assertEqual(chat["answer"], "API-SKILL:你好")

        json_skill_zip = build_zip(
            {
                "SKILL.md": "---\nname: json_skill\ndescription: Installed as JSON base64\n---\n\nJSON skill body for prompting.",
            }
        )
        status, data = http_json(self.base, "/api/skills/install", "POST", {"zip_base64": base64.b64encode(json_skill_zip).decode("ascii")})
        self.assertEqual(status, 201)
        self.assertEqual(data["skill"]["id"], "json_skill")
        self.assertEqual(data["skill"]["kind"], "prompt")
        status, tools = http_json(self.base, "/api/tools")
        self.assertIn("skill_json_skill", {tool["name"] for tool in tools["tools"]})

        evil_zip = build_zip({"../evil.txt": "bad", "SKILL.md": "---\nname: evil\ndescription: Evil\n---\n\nBody"})
        status, data = http_json(self.base, "/api/skills/install", "POST", {"zip_base64": base64.b64encode(evil_zip).decode("ascii")})
        self.assertEqual(status, 400)
        self.assertIn("路径穿越", data["error"])
        self.assertFalse((self.root / "evil.txt").exists())

        status, deleted = http_json(self.base, "/api/skills/api_skill", "DELETE")
        self.assertEqual(status, 200)
        status, listing = http_json(self.base, "/api/skills")
        self.assertNotIn("api_skill", {item["id"] for item in listing["skills"]})
        status, tools = http_json(self.base, "/api/tools")
        self.assertNotIn("skill_api_skill", {tool["name"] for tool in tools["tools"]})
        status, missing = http_json(self.base, "/api/skills/api_skill", "DELETE")
        self.assertEqual(status, 404)

    def test_mcp_api_connect_toggle_reconnect_failure_and_delete(self) -> None:
        example_path = str(REPO_ROOT / "examples" / "example_mcp_server.py")
        secret = "super-secret-http-env"
        status, created = http_json(
            self.base,
            "/api/mcp",
            "POST",
            {"name": "demo_http", "command": sys.executable, "args": [example_path], "env": {"SECRET": secret}, "enabled": True},
        )
        self.assertEqual(status, 200, created)
        server = created["server"]
        self.assertEqual(server["status"], "connected")
        self.assertEqual(server["env"], {"SECRET": "****"})
        self.assertNotIn(secret, json.dumps(created, ensure_ascii=False))
        self.assertEqual([tool["registered_name"] for tool in server["tools"]], ["mcp__demo_http__echo", "mcp__demo_http__add"])
        status_text = json.dumps(http_json(self.base, "/api/mcp")[1], ensure_ascii=False)
        self.assertNotIn(secret, status_text)
        status, tools = http_json(self.base, "/api/tools")
        self.assertTrue({"mcp__demo_http__echo", "mcp__demo_http__add"} <= {tool["name"] for tool in tools["tools"]})

        status, disabled = http_json(self.base, "/api/mcp/demo_http", "PATCH", {"enabled": False})
        self.assertEqual(status, 200)
        self.assertEqual(disabled["server"]["status"], "disabled")
        self.assertEqual(disabled["server"]["tools"], [])
        status, tools = http_json(self.base, "/api/tools")
        self.assertNotIn("mcp__demo_http__echo", {tool["name"] for tool in tools["tools"]})
        status, enabled = http_json(self.base, "/api/mcp/demo_http", "PATCH", {"enabled": True})
        self.assertEqual(enabled["server"]["status"], "connected")
        status, tools = http_json(self.base, "/api/tools")
        self.assertIn("mcp__demo_http__echo", {tool["name"] for tool in tools["tools"]})
        status, reconnected = http_json(self.base, "/api/mcp/demo_http/reconnect", "POST", {})
        self.assertEqual(reconnected["server"]["status"], "connected")

        status, broken = http_json(
            self.base,
            "/api/mcp",
            "POST",
            {"name": "broken_http", "command": "definitely_missing_mcp_command", "args": [], "env": {}, "enabled": True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(broken["server"]["status"], "error")
        self.assertIn("启动失败", broken["server"]["error"])
        status, listing = http_json(self.base, "/api/mcp")
        self.assertEqual(len(listing["servers"]), 2)
        self.assertEqual({item["name"]: item["status"] for item in listing["servers"]}, {"demo_http": "connected", "broken_http": "error"})
        status, bad = http_json(self.base, "/api/mcp", "POST", {"name": "bad name!", "command": "python"})
        self.assertEqual(status, 400)
        status, deleted = http_json(self.base, "/api/mcp/demo_http", "DELETE")
        self.assertEqual(status, 200)
        status, listing = http_json(self.base, "/api/mcp")
        self.assertEqual([item["name"] for item in listing["servers"]], ["broken_http"])

    def test_chat_api_sources_trace_history_and_model_missing(self) -> None:
        first = http_json(self.base, "/api/knowledge", "POST", {"source_type": "text", "title": "缓存知识", "text": "# 缓存知识\n\n## 缓存策略\n\nCache-Control 控制浏览器缓存，命中缓存时不需要重新请求。"})[1]["index"]
        status, created = http_json(
            self.base,
            "/api/models",
            "POST",
            {"display_name": "聊天模型", "kind": "chat", "base_url": self.mock.base_url, "model": "mock-chat", "api_key": "sk-chat-secret-1111"},
        )
        self.assertEqual(status, 200)
        self.mock.state.tool_calls = [tool_call("knowledge_search", {"query": "缓存策略", "top_k": 3})]
        self.mock.state.final_answer = "根据资料，Cache-Control 用于控制浏览器缓存。"
        status, result = http_json(
            self.base,
            "/api/chat",
            "POST",
            {"message": "缓存策略是什么？", "history": [{"role": "user", "content": "之前的问题"}, {"role": "assistant", "content": "之前的回答"}]},
        )
        self.assertEqual(status, 200)
        self.assertIn("Cache-Control", result["answer"])
        self.assertTrue(result["sources"])
        self.assertEqual(result["sources"][0]["index_id"], first["id"])
        for field in ("index_title", "url", "heading", "snippet"):
            self.assertIn(field, result["sources"][0])
        self.assertEqual(result["tool_calls"][0]["name"], "knowledge_search")
        self.assertIsNone(result["tool_calls"][0]["error"])
        self.assertEqual(result["skill"], None)
        self.assertEqual(len(self.mock.state.chat_requests), 2)
        history_messages = self.mock.state.chat_requests[0]["messages"]
        self.assertEqual([message["role"] for message in history_messages[:4]], ["system", "user", "assistant", "user"])
        self.assertEqual(history_messages[1]["content"], "之前的问题")
        self.assertEqual(history_messages[2]["content"], "之前的回答")
        self.assertEqual(history_messages[-1]["content"], "缓存策略是什么？")

        status, bad = http_json(self.base, "/api/chat", "POST", {})
        self.assertEqual(status, 400)
        self.assertIn("请输入问题内容", bad["error"])
        status, bad = http_json(self.base, "/api/chat", "POST", {"message": "/echo no model needed"})
        self.assertEqual(status, 200)
        self.assertEqual(bad["answer"], "Echo: no model needed")
        status, bad = http_json(self.base, "/api/chat", "POST", {"message": "/unknown hi"})
        self.assertEqual(status, 400)
        self.assertIn("未找到技能", bad["error"])

        http_json(self.base, f"/api/models/{created['model']['id']}", "DELETE")
        status, missing = http_json(self.base, "/api/chat", "POST", {"message": "没有模型时提问"})
        self.assertEqual(status, 400)
        self.assertIn("尚未配置对话模型", missing["error"])

    def test_malformed_json_and_body_limit_errors(self) -> None:
        request_headers = {"Content-Type": "application/json"}
        status, headers, raw = http_bytes(self.base, "/api/models", "POST", b"{not json", request_headers)
        self.assertEqual(status, 400)
        self.assertIn("JSON", json.loads(raw.decode("utf-8"))["error"])
        status, headers, raw = http_bytes(self.base, "/api/models", "POST", b"[1, 2, 3]", request_headers)
        self.assertEqual(status, 400)
        status, headers, raw = http_bytes(self.base, "/api/knowledge/import", "POST", b"zipdata", {"Content-Type": "application/zip"})
        self.assertEqual(status, 400)
        self.assertIn("ZIP", json.loads(raw.decode("utf-8"))["error"])

    def test_occupied_port_advances_to_the_next_port(self) -> None:
        busy_port = self.server.server_address[1]
        second = create_server(self.app, host="127.0.0.1", port=busy_port, attempts=5)
        self.addCleanup(second.server_close)
        self.assertEqual(second.server_address[1], busy_port + 1)
        self.assertEqual(second.server_port, busy_port + 1)


if __name__ == "__main__":
    unittest.main()
