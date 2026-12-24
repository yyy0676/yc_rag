import os
import time
import unittest

from support import WorkspaceTestCase


LIVE_ENABLED = os.environ.get("YC_RAG_LIVE_TESTS") == "1"
FETCH_API_URL = "https://developer.mozilla.org/en-US/docs/Web/API/Fetch_API"
REQUEST_CACHE_URL = "https://developer.mozilla.org/en-US/docs/Web/API/Request/cache"


@unittest.skipUnless(LIVE_ENABLED, "设置 YC_RAG_LIVE_TESTS=1 后才运行真实 MDN 联网测试")
class LiveMDNTests(WorkspaceTestCase):
    def test_fetch_mdn_pages_and_keyword_search(self) -> None:
        app = self.make_app(assets=False)
        started = time.monotonic()
        fetch_result = app.knowledge.add_url(FETCH_API_URL)
        fetch_meta = fetch_result["index"]
        fetch_dir = self.root / "data" / "knowledge" / fetch_meta["id"]
        fetch_content = (fetch_dir / "content.txt").read_text(encoding="utf-8")
        print(
            f"\n[live] Fetch API: title={fetch_meta['title']!r}, "
            f"chars={fetch_meta['char_count']}, chunks={fetch_meta['chunk_count']}, "
            f"content_chars={len(fetch_content)}"
        )
        self.assertEqual(fetch_meta["title"], "Fetch API")
        self.assertEqual(fetch_meta["source_type"], "url")
        self.assertEqual(fetch_meta["embedding_status"], "none")
        self.assertGreaterEqual(fetch_meta["char_count"], 2000)
        self.assertGreaterEqual(fetch_meta["chunk_count"], 5)
        self.assertIn("The Fetch API provides an interface for fetching resources", fetch_content)
        self.assertIn("fetch()", fetch_content)
        self.assertTrue(fetch_content.startswith("# Fetch API\n"))
        for noise in (
            "Skip to main content",
            "In this article",
            "Help improve MDN",
            "Report a problem with this content",
            "Enable JavaScript to view this browser compatibility table",
        ):
            self.assertNotIn(noise, fetch_content)

        fetch_hits = app.knowledge.search("Fetch API", top_k=5)
        self.assertTrue(fetch_hits["results"])
        self.assertFalse(fetch_hits["semantic_used"])
        self.assertEqual(fetch_hits["warnings"], [])
        self.assertEqual(fetch_hits["results"][0]["index_id"], fetch_meta["id"])
        self.assertEqual(fetch_hits["results"][0]["matched_by"], ["keyword"])
        print("[live] search 'Fetch API':", [(hit["heading"], hit["matched_by"]) for hit in fetch_hits["results"][:3]])
        self.assertTrue(any("fetch" in (hit["text"] + hit["heading"]).lower() for hit in fetch_hits["results"]))

        cache_result = app.knowledge.add_url(REQUEST_CACHE_URL)
        cache_meta = cache_result["index"]
        cache_content = (self.root / "data" / "knowledge" / cache_meta["id"] / "content.txt").read_text(encoding="utf-8")
        print(
            f"[live] Request: cache: title={cache_meta['title']!r}, "
            f"chars={cache_meta['char_count']}, chunks={cache_meta['chunk_count']}"
        )
        self.assertEqual(cache_meta["title"], "Request: cache property")
        self.assertGreaterEqual(cache_meta["char_count"], 3000)
        self.assertGreaterEqual(cache_meta["chunk_count"], 5)
        self.assertIn("cache", cache_content.lower())
        self.assertNotIn("Widely available", cache_content)
        self.assertNotIn("See full compatibility", cache_content)

        cache_hits = app.knowledge.search("cache", top_k=6)
        self.assertTrue(cache_hits["results"])
        self.assertEqual(cache_hits["results"][0]["index_id"], cache_meta["id"])
        self.assertIn("cache", cache_hits["results"][0]["text"].lower())
        self.assertTrue(any(hit["url"].startswith(REQUEST_CACHE_URL) and "#" in hit["url"] for hit in cache_hits["results"]))
        print("[live] search 'cache':", [(hit["index_title"], hit["heading"], hit["url"].split("#")[-1]) for hit in cache_hits["results"][:3]])

        browser_cache = app.knowledge.search("browser cache", top_k=6)
        self.assertTrue(browser_cache["results"])
        self.assertTrue(any("cache" in (hit["text"] + hit["heading"]).lower() for hit in browser_cache["results"]))
        all_hits = app.knowledge.search("Fetch API", top_k=8)
        self.assertEqual(all_hits["results"][0]["index_id"], fetch_meta["id"])
        print(
            f"[live] elapsed={time.monotonic() - started:.1f}s, indexes=2, "
            f"total_chunks={fetch_meta['chunk_count'] + cache_meta['chunk_count']}"
        )


if __name__ == "__main__":
    unittest.main()
