import gzip
import io
import json
import shutil
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from support import MockOpenAIServer, WorkspaceTestCase, add_embedding_model, build_zip

from yc_rag.errors import ExternalServiceError, ValidationError
from yc_rag.ingest import (
    blocks_from_text,
    extract_html,
    fetch_url,
    validate_url,
)


SAMPLE_HTML = """<!doctype html>
<html><head><title>Fetch Guide | MDN</title><meta charset="utf-8"></head>
<body>
  <header>site header noise</header>
  <nav>navigation noise</nav>
  <article>
    <h1>Fetch Guide</h1>
    <p>Hello <strong>world</strong> &amp; more.</p>
    <h2 id="using-cache">Using cache</h2>
    <p>Cache-Control controls the browser cache.</p>
    <ul><li>First item</li><li>Second <code>item</code></li></ul>
    <pre><code>const x = 1;
  fetch(url);</code></pre>
    <table><tr><th>Name</th><th>Value</th></tr><tr><td>cache</td><td>no-store</td></tr></table>
    <h3 id="deep">Deep</h3>
    <p>Deep text.</p>
  </article>
  <aside>aside noise</aside>
  <footer>footer noise</footer>
  <script>alert('script noise')</script>
  <style>.noise { color: red; }</style>
</body></html>"""


class LocalPageHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args) -> None:
        return

    def _send(self, status: int, body: bytes, content_type: str, extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/gzip":
            html = (
                "<html><head><title>远程缓存说明 | MDN</title></head><body><main>"
                "<h1>远程缓存说明</h1><h2 id='cache'>浏览器缓存</h2>"
                "<p>缓存可以复用响应，Cache-Control 控制缓存策略。</p>"
                "</main><nav>menu noise</nav></body></html>"
            ).encode("utf-8")
            body = gzip.compress(html)
            self._send(200, body, "text/html", {"Content-Encoding": "gzip"})
            return
        if self.path == "/plain":
            body = "# 纯文本页面\n\n## 缓存\n\n这里是纯文本 cache 内容。".encode("utf-8")
            self._send(200, body, "text/plain; charset=utf-8")
            return
        if self.path == "/redirect":
            self._send(302, b"", "text/plain", {"Location": "/plain"})
            return
        if self.path == "/pdf":
            self._send(200, b"%PDF-1.4 fake", "application/pdf")
            return
        if self.path == "/latin":
            body = b"<html><head><title>Latin</title></head><body><main><h1>Caf\xe9</h1><p>Cr\xe8me br\xfbl\xe9e.</p></main></body></html>"
            self._send(200, body, "text/html; charset=windows-1252")
            return
        if self.path == "/badgzip":
            self._send(200, b"not gzip at all", "text/html", {"Content-Encoding": "gzip"})
            return
        self._send(404, b"not found", "text/plain")


class HtmlExtractionTests(unittest.TestCase):
    def test_article_is_preferred_and_noise_is_removed(self) -> None:
        result = extract_html(SAMPLE_HTML)
        self.assertEqual(result["root_tag"], "article")
        self.assertEqual(result["title"], "Fetch Guide")
        blocks = result["blocks"]
        texts = "\n".join(block["text"] for block in blocks)
        for noise in ("site header noise", "navigation noise", "aside noise", "footer noise", "script noise", "color: red"):
            self.assertNotIn(noise, texts)
        headings = [(block["level"], block["text"], block["anchor"]) for block in blocks if block["kind"] == "heading"]
        self.assertEqual(
            headings,
            [(1, "Fetch Guide", None), (2, "Using cache", "using-cache"), (3, "Deep", "deep")],
        )
        self.assertIn("Hello world & more.", texts)
        self.assertIn("First item", texts)
        self.assertIn("Second item", texts)
        code = next(block["text"] for block in blocks if block["kind"] == "code")
        self.assertIn("const x = 1;", code)
        self.assertIn("  fetch(url);", code)
        table_rows = [block["text"] for block in blocks if block["kind"] == "table_row"]
        self.assertEqual(table_rows, ["Name | Value", "cache | no-store"])
        self.assertFalse(any(block["kind"] == "paragraph" and not block["text"].strip() for block in blocks))

    def test_article_has_priority_over_main(self) -> None:
        html = "<html><body><main><h1>Main title</h1><p>Main intro text that is long enough to be noticed.</p><article><h1>Article title</h1><p>Article body.</p></article></main></body></html>"
        result = extract_html(html)
        self.assertEqual(result["root_tag"], "article")
        self.assertEqual(result["title"], "Article title")
        self.assertNotIn("Main intro", "\n".join(block["text"] for block in result["blocks"]))

    def test_main_then_body_fallback_and_document_title(self) -> None:
        main_html = "<html><head><title>Plain Title | MDN</title></head><body><header>noise</header><main><p>Main body only.</p></main></body></html>"
        result = extract_html(main_html)
        self.assertEqual(result["root_tag"], "main")
        self.assertEqual(result["title"], "Plain Title")
        body_html = "<html><head><title>Body Page</title></head><body><div><h1>Body Heading</h1><p>Body content.</p></div></body></html>"
        result = extract_html(body_html)
        self.assertEqual(result["root_tag"], "body")
        self.assertEqual(result["title"], "Body Heading")
        self.assertIn("Body content.", "\n".join(block["text"] for block in result["blocks"]))

    def test_nested_lists_keep_depth_and_ordered_markers(self) -> None:
        html = "<html><body><main><ol><li>First<ul><li>Nested A</li><li>Nested B</li></ul></li><li>Second</li></ol></main></body></html>"
        blocks = extract_html(html)["blocks"]
        list_texts = [block["text"] for block in blocks if block["kind"] == "list_item"]
        self.assertEqual(list_texts, ["1. First", "  - Nested A", "  - Nested B", "2. Second"])

    def test_plain_text_markdown_blocks(self) -> None:
        blocks = blocks_from_text("# 标题\n\n第一段。\n\n## 章节\n\n- 条目一\n- 条目二\n\n```\ncode\n```")
        self.assertEqual(blocks[0], {"kind": "heading", "level": 1, "text": "标题", "anchor": None})
        self.assertTrue(any(block["kind"] == "code" and block["text"] == "code" for block in blocks))
        self.assertEqual([block["text"] for block in blocks if block["kind"] == "list_item"], ["- 条目一", "- 条目二"])

    def test_validate_url(self) -> None:
        self.assertEqual(validate_url("https://example.com/a"), "https://example.com/a")
        with self.assertRaises(ValidationError):
            validate_url("file:///C:/secret.txt")
        with self.assertRaises(ValidationError):
            validate_url("not a url")


class UrlFetchTests(WorkspaceTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        class Server(ThreadingHTTPServer):
            daemon_threads = True

        cls.httpd = Server(("127.0.0.1", 0), LocalPageHandler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=3)

    def test_gzip_html_is_decoded_and_cleaned(self) -> None:
        result = fetch_url(self.base + "/gzip")
        self.assertEqual(result["title"], "远程缓存说明")
        self.assertIn("Cache-Control", result["content"])
        self.assertNotIn("menu noise", result["content"])
        self.assertIn("## 浏览器缓存", result["content"])
        self.assertEqual(result["url"], self.base + "/gzip")

    def test_redirect_plain_text_and_unsupported_content_type(self) -> None:
        redirected = fetch_url(self.base + "/redirect")
        self.assertEqual(redirected["url"], self.base + "/plain")
        self.assertEqual(redirected["content_type"], "text/plain")
        self.assertIn("纯文本 cache", redirected["content"])
        with self.assertRaises(ValidationError) as context:
            fetch_url(self.base + "/pdf")
        self.assertIn("仅支持 HTML 或纯文本", str(context.exception))
        with self.assertRaises(ExternalServiceError):
            fetch_url(self.base + "/missing")
        with self.assertRaises(ExternalServiceError):
            fetch_url(self.base + "/badgzip")

    def test_non_utf8_charset_fallback(self) -> None:
        result = fetch_url(self.base + "/latin")
        self.assertIn("Café", result["content"])
        self.assertIn("Crème brûlée", result["content"])

    def test_add_url_creates_searchable_index_with_anchor_url(self) -> None:
        result = self.app.knowledge.add_url(self.base + "/gzip")
        meta = result["index"]
        self.assertEqual(meta["source_type"], "url")
        self.assertEqual(meta["url"], self.base + "/gzip")
        self.assertEqual(meta["embedding_status"], "none")
        self.assertTrue(meta["chunk_count"] >= 1)
        chunks = [json.loads(line) for line in (self.root / "data" / "knowledge" / meta["id"] / "chunks.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertTrue(any(chunk["url"].endswith("#cache") for chunk in chunks))
        search = self.app.knowledge.search("浏览器 缓存", top_k=5)
        self.assertTrue(search["results"])
        self.assertTrue(any("#cache" in result["url"] for result in search["results"]))

    def setUp(self) -> None:
        super().setUp()
        self.app = self.make_app(assets=False)


class TextAndIndexStorageTests(WorkspaceTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.app = self.make_app(assets=False)

    def test_add_text_and_file_validation(self) -> None:
        with self.assertRaises(ValidationError):
            self.app.knowledge.add_text("空内容", "   \n\t ")
        with self.assertRaises(ValidationError):
            self.app.knowledge.add_text("PDF", "%PDF", source_type="file", filename="manual.pdf")
        result = self.app.knowledge.add_text(
            "上传的笔记",
            "# 笔记标题\n\n## 缓存\n\n这里是关于缓存的说明。",
            source_type="file",
            filename="notes.md",
        )
        meta = result["index"]
        self.assertEqual(meta["title"], "上传的笔记")
        self.assertEqual(meta["source_type"], "file")
        self.assertEqual(meta["filename"], "notes.md")
        self.assertEqual(meta["embedding_status"], "none")
        self.assertEqual(meta["embedding_dim"], 0)
        self.assertEqual(len(meta["content_hash"]), 64)
        directory = self.root / "data" / "knowledge" / meta["id"]
        for name in ("meta.json", "content.txt", "chunks.jsonl", "index.sqlite"):
            self.assertTrue((directory / name).is_file(), name)
        self.assertFalse((directory / "vectors.jsonl").exists())
        chunks = [json.loads(line) for line in (directory / "chunks.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(chunks), meta["chunk_count"])
        self.assertEqual([chunk["seq"] for chunk in chunks], list(range(len(chunks))))
        self.assertEqual(chunks[0]["heading"], "笔记标题 > 缓存")
        self.assertEqual(meta["char_count"], len((directory / "content.txt").read_text(encoding="utf-8")))
        detail = self.app.knowledge.get_detail(meta["id"], preview=1)
        self.assertEqual(len(detail["chunks"]), 1)
        self.assertEqual(detail["chunks"][0]["text"], chunks[0]["text"])

    def test_title_is_derived_when_omitted(self) -> None:
        meta = self.app.knowledge.add_text("", "# 自动标题\n\n正文内容。")["index"]
        self.assertEqual(meta["title"], "自动标题")
        other = self.app.knowledge.add_text("", "第一段讲缓存。\n\n第二段讲请求。")["index"]
        self.assertEqual(other["title"], "第一段讲缓存。")

    def test_enable_toggle_persists_and_delete_only_removes_index(self) -> None:
        meta = self.app.knowledge.add_text("缓存笔记", "# 缓存\n\n缓存笔记正文。")["index"]
        keep = self.root / "data" / "config.json"
        keep.write_text('{"marker": true}', encoding="utf-8")
        updated = self.app.knowledge.set_enabled(meta["id"], False)
        self.assertFalse(updated["enabled"])
        reloaded = json.loads((self.root / "data" / "knowledge" / meta["id"] / "meta.json").read_text(encoding="utf-8"))
        self.assertFalse(reloaded["enabled"])
        self.app.knowledge.set_enabled(meta["id"], True)
        self.assertTrue(self.app.knowledge.search("缓存笔记", top_k=3)["results"])
        self.app.knowledge.delete(meta["id"])
        self.assertFalse((self.root / "data" / "knowledge" / meta["id"]).exists())
        self.assertTrue(keep.exists())
        with self.assertRaises(Exception):
            self.app.knowledge.delete(meta["id"])
        with self.assertRaises(Exception):
            self.app.knowledge.delete("../config")

    def test_export_and_import_round_trip(self) -> None:
        meta = self.app.knowledge.add_text("导出测试", "# 导出测试\n\n## 缓存\n\n缓存内容可以导出迁移。")["index"]
        data, filename = self.app.knowledge.export_zip(meta["id"])
        self.assertEqual(filename, meta["id"] + ".zip")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = set(archive.namelist())
            self.assertEqual(names, {"meta.json", "content.txt", "chunks.jsonl", "index.sqlite"})
            exported_meta = json.loads(archive.read("meta.json").decode("utf-8"))
            self.assertEqual(exported_meta["id"], meta["id"])
        imported = self.app.knowledge.import_zip(data)
        new_meta = imported["index"]
        self.assertNotEqual(new_meta["id"], meta["id"])
        self.assertEqual(new_meta["title"], "导出测试")
        self.assertEqual(new_meta["chunk_count"], meta["chunk_count"])
        self.assertEqual(new_meta["content_hash"], meta["content_hash"])
        self.assertEqual(imported["warnings"], [])
        self.assertTrue((self.root / "data" / "knowledge" / new_meta["id"] / "index.sqlite").is_file())
        hits = self.app.knowledge.search("缓存迁移", top_k=10)["results"]
        self.assertEqual({hit["index_id"] for hit in hits}, {meta["id"], new_meta["id"]})

        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            prefixed = build_zip({f"exported/{name}": archive.read(name) for name in archive.namelist()})
        prefixed_result = self.app.knowledge.import_zip(prefixed)
        self.assertEqual(prefixed_result["index"]["title"], "导出测试")

    def test_import_rejects_zip_slip_and_bad_archives(self) -> None:
        meta = self.app.knowledge.add_text("合法索引", "# 合法索引\n\n正文。")["index"]
        good, _ = self.app.knowledge.export_zip(meta["id"])
        with zipfile.ZipFile(io.BytesIO(good)) as archive:
            files = {name: archive.read(name) for name in archive.namelist()}
        files["../evil.txt"] = b"bad"
        bad_zip = build_zip(files)
        before = set((self.root / "data" / "knowledge").iterdir())
        with self.assertRaises(ValidationError) as context:
            self.app.knowledge.import_zip(bad_zip)
        self.assertIn("路径穿越", str(context.exception))
        self.assertEqual(set((self.root / "data" / "knowledge").iterdir()), before)
        self.assertFalse((self.root / "evil.txt").exists())
        with self.assertRaises(ValidationError):
            self.app.knowledge.import_zip(b"not a zip")
        with self.assertRaises(ValidationError):
            self.app.knowledge.import_zip(build_zip({"meta.json": "{}", "content.txt": "x", "chunks.jsonl": ""}))
        with self.assertRaises(ValidationError):
            self.app.knowledge.import_zip(build_zip({"other.txt": "x"}))

    def test_import_preserves_vectors_and_hybrid_search(self) -> None:
        with MockOpenAIServer(dimension=4) as mock:
            add_embedding_model(self.app, mock.base_url)
            def fake(text: str) -> list[float]:
                if "苹果" in text and "哪一款" not in text:
                    return [1.0, 0.0, 0.0, 0.0]
                if "香蕉" in text and "哪一款" not in text:
                    return [0.0, 1.0, 0.0, 0.0]
                return [0.95, 0.05, 0.0, 0.0]
            mock.state.embedding_function = fake
            original = self.app.knowledge.add_text("苹果档案", "# 苹果档案\n\n苹果富含维生素。")["index"]
            data, _ = self.app.knowledge.export_zip(original["id"])
            imported = self.app.knowledge.import_zip(data)["index"]
            self.assertEqual(imported["embedding_status"], "ready")
            self.assertEqual(imported["embedding_model_id"], original["embedding_model_id"])
            self.assertEqual(imported["embedding_dim"], 4)
            self.assertTrue((self.root / "data" / "knowledge" / imported["id"] / "vectors.jsonl").is_file())
            results = self.app.knowledge.search("哪一款更甜", top_k=5)["results"]
            self.assertEqual({item["index_id"] for item in results}, {original["id"], imported["id"]})
            self.assertTrue(all(item["matched_by"] == ["semantic"] for item in results))


if __name__ == "__main__":
    unittest.main()
