import json
import math
import unittest
from unittest.mock import patch

from support import (
    MockOpenAIServer,
    WorkspaceTestCase,
    add_embedding_model,
)

from yc_rag.errors import ValidationError
from yc_rag.retrieval import cosine_similarity, normalize_vector, rrf_fuse


class FusionAndVectorTests(unittest.TestCase):
    def test_rrf_handles_overlap_and_ties(self) -> None:
        fused = rrf_fuse([["a", "b", "c"], ["b", "a", "d"]], k=60)
        mapping = dict(fused)
        self.assertAlmostEqual(mapping["a"], 1 / 61 + 1 / 62, places=12)
        self.assertAlmostEqual(mapping["b"], 1 / 62 + 1 / 61, places=12)
        self.assertAlmostEqual(mapping["c"], 1 / 63, places=12)
        self.assertAlmostEqual(mapping["d"], 1 / 63, places=12)
        self.assertEqual([item for item, _ in fused][:2], ["a", "b"])
        self.assertEqual(fused[2][0], "c")

    def test_rrf_top_n_and_duplicate_in_one_list(self) -> None:
        fused = rrf_fuse([["a", "a", "b"]], k=60, top_n=1)
        self.assertEqual(len(fused), 1)
        self.assertEqual(fused[0][0], "a")
        self.assertAlmostEqual(fused[0][1], 1 / 61, places=12)
        with self.assertRaises(ValueError):
            rrf_fuse([["a"]], k=-1)

    def test_vector_normalisation_and_cosine(self) -> None:
        normalized = normalize_vector([3.0, 4.0])
        self.assertAlmostEqual(normalized[0], 0.6)
        self.assertAlmostEqual(normalized[1], 0.8)
        self.assertAlmostEqual(cosine_similarity([1, 0], [1, 0]), 1.0)
        self.assertAlmostEqual(cosine_similarity([1, 0], [0, 1]), 0.0)
        self.assertAlmostEqual(cosine_similarity([1, 0], [-1, 0]), -1.0)
        self.assertEqual(cosine_similarity([0, 0], [1, 0]), 0.0)
        self.assertEqual(cosine_similarity([2, 0], [7, 0]), 1.0)
        with self.assertRaises(ValueError):
            cosine_similarity([1, 2], [1])
        with self.assertRaises(ValueError):
            normalize_vector([0, 0])


class KeywordRetrievalTests(WorkspaceTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.app = self.make_app(assets=False)
        self.first = self.app.knowledge.add_text(
            "缓存策略",
            "# 缓存策略\n\n## 强缓存\n\n强缓存命中时，浏览器不会向服务器发送请求。Cache-Control 控制缓存时间。\n\n"
            "## 协商缓存\n\n协商缓存通过 ETag 和 Last-Modified 验证资源是否变化。",
        )["index"]

    def test_chinese_keyword_search(self) -> None:
        result = self.app.knowledge.search("浏览器 缓存", top_k=5)
        self.assertTrue(result["results"])
        self.assertFalse(result["semantic_used"])
        top = result["results"][0]
        self.assertEqual(top["index_id"], self.first["id"])
        self.assertEqual(top["index_title"], "缓存策略")
        self.assertEqual(top["matched_by"], ["keyword"])
        self.assertIn("浏览器", top["text"])
        self.assertIn("缓存", top["heading"])
        self.assertGreater(top["score"], 0)
        self.assertEqual(
            {"chunk_id", "index_id", "index_title", "url", "heading", "text", "score", "matched_by"} - set(top),
            set(),
        )

    def test_english_and_identifier_search(self) -> None:
        etag = self.app.knowledge.search("etag", top_k=5)
        self.assertTrue(etag["results"])
        self.assertIn("ETag", etag["results"][0]["text"])
        cache_control = self.app.knowledge.search("Cache-Control", top_k=5)
        self.assertTrue(cache_control["results"])
        self.assertIn("Cache-Control", cache_control["results"][0]["text"])

    def test_cross_index_results_are_fused(self) -> None:
        second = self.app.knowledge.add_text(
            "浏览器缓存补充",
            "# 浏览器缓存补充\n\n## 内存缓存\n\n浏览器也会把部分资源缓存在内存中，页面关闭后通常失效。",
        )["index"]
        result = self.app.knowledge.search("浏览器 缓存", top_k=10)
        index_ids = {item["index_id"] for item in result["results"]}
        self.assertEqual(index_ids, {self.first["id"], second["id"]})

    def test_like_fallback_when_fts_returns_nothing(self) -> None:
        with patch.object(self.app.knowledge, "_fts_search", return_value=[]):
            result = self.app.knowledge.search("缓存", top_k=5)
        self.assertTrue(result["results"])
        self.assertIn("缓存", result["results"][0]["text"] + result["results"][0]["heading"])
        self.assertTrue(all(item["matched_by"] == ["keyword"] for item in result["results"]))

    def test_empty_query_and_index_filter(self) -> None:
        with self.assertRaises(ValidationError):
            self.app.knowledge.search("   ")
        result = self.app.knowledge.search("缓存", index_ids=[], top_k=5)
        self.assertEqual(result["results"], [])
        result = self.app.knowledge.search("缓存", index_ids=["missing-id"], top_k=5)
        self.assertEqual(result["results"], [])
        self.assertTrue(any("不存在" in warning for warning in result["warnings"]))

    def test_disabled_index_is_not_searched(self) -> None:
        self.app.knowledge.set_enabled(self.first["id"], False)
        result = self.app.knowledge.search("缓存", top_k=5)
        self.assertEqual(result["results"], [])
        explicit = self.app.knowledge.search("缓存", index_ids=[self.first["id"]], top_k=5)
        self.assertEqual(explicit["results"], [])
        self.assertTrue(any("停用" in warning for warning in explicit["warnings"]))


class HybridRetrievalTests(WorkspaceTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.mock = MockOpenAIServer(dimension=4)
        self.mock.__enter__()
        self.addCleanup(self.mock.__exit__, None, None, None)
        self.app = self.make_app(assets=False)

        def fake_embedding(text: str) -> list[float]:
            if "苹果" in text and "哪一款" not in text and "xyzzy" not in text:
                return [1.0, 0.0, 0.0, 0.0]
            if "香蕉" in text and "哪一款" not in text and "xyzzy" not in text:
                return [0.0, 1.0, 0.0, 0.0]
            if "xyzzy" in text:
                return [0.2, 0.2, 0.2, 0.2, 0.2]
            return [0.95, 0.05, 0.0, 0.0]

        self.mock.state.embedding_function = fake_embedding
        self.embedding = add_embedding_model(self.app, self.mock.base_url)
        self.apple = self.app.knowledge.add_text("苹果档案", "# 苹果档案\n\n苹果富含维生素，口感清脆。")["index"]
        self.banana = self.app.knowledge.add_text("香蕉档案", "# 香蕉档案\n\n香蕉软糯，适合补充能量。")["index"]

    def test_index_creation_stores_vectors_and_metadata(self) -> None:
        meta = self.apple
        self.assertEqual(meta["embedding_status"], "ready")
        self.assertEqual(meta["embedding_model_id"], self.embedding["id"])
        self.assertEqual(meta["embedding_model_name"], "mock-embedding")
        self.assertEqual(meta["embedding_dim"], 4)
        vector_path = self.root / "data" / "knowledge" / meta["id"] / "vectors.jsonl"
        lines = [json.loads(line) for line in vector_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(lines), meta["chunk_count"])
        vector = lines[0]["vector"]
        self.assertEqual(len(vector), 4)
        self.assertAlmostEqual(math.sqrt(sum(value * value for value in vector)), 1.0, places=9)
        self.assertAlmostEqual(vector[0], 1.0, places=9)
        self.assertTrue(self.mock.state.embedding_requests)
        self.assertEqual(self.mock.state.embedding_requests[0]["model"], "mock-embedding")

    def test_semantic_only_query_uses_cosine_ranking(self) -> None:
        result = self.app.knowledge.search("哪一款更甜", top_k=5)
        self.assertTrue(result["semantic_used"])
        self.assertTrue(result["results"])
        top = result["results"][0]
        self.assertEqual(top["index_id"], self.apple["id"])
        self.assertEqual(top["matched_by"], ["semantic"])
        self.assertFalse(result["warnings"])
        self.assertIn(self.banana["id"], {item["index_id"] for item in result["results"]})

    def test_keyword_and_semantic_both_matched(self) -> None:
        result = self.app.knowledge.search("苹果", top_k=5)
        top = result["results"][0]
        self.assertEqual(top["index_id"], self.apple["id"])
        self.assertEqual(set(top["matched_by"]), {"keyword", "semantic"})

    def test_model_mismatch_falls_back_to_keyword_with_warning(self) -> None:
        add_embedding_model(
            self.app,
            self.mock.base_url,
            model="mock-embedding",
            model_id="embed_other",
            activate=True,
        )
        calls_before = len(self.mock.state.embedding_requests)
        result = self.app.knowledge.search("哪一款更甜", top_k=5)
        self.assertFalse(result["semantic_used"])
        self.assertEqual(result["results"], [])
        self.assertTrue(any("向量模型" in warning for warning in result["warnings"]))
        self.assertEqual(len(self.mock.state.embedding_requests), calls_before)

    def test_dimension_mismatch_skips_cosine_with_warning(self) -> None:
        result = self.app.knowledge.search("xyzzy probe", top_k=5)
        self.assertFalse(result["semantic_used"])
        self.assertEqual(result["results"], [])
        self.assertTrue(any("维度" in warning for warning in result["warnings"]))

    def test_embedding_is_batched_by_sixteen(self) -> None:
        self.mock.state.embedding_function = None
        self.mock.state.dimension = 12
        sections = []
        for index in range(20):
            sentences = "".join(
                f"第{item}条关于主题{index}的说明，用于凑足分块所需长度并验证批量向量请求。"
                for item in range(1, 12)
            )
            sections.append(f"## 章节{index}\n\n{sentences}")
        result = self.app.knowledge.add_text("批量向量测试", "# 批量向量测试\n\n" + "\n\n".join(sections))
        meta = result["index"]
        self.assertEqual(meta["embedding_status"], "ready")
        self.assertGreater(meta["chunk_count"], 16)
        batches = self.mock.state.embedding_requests[2:]
        self.assertEqual([len(batch["input"]) for batch in batches], [16, meta["chunk_count"] - 16])
        self.assertTrue(all(len(batch["input"]) <= 16 for batch in batches))
        vector_path = self.root / "data" / "knowledge" / meta["id"] / "vectors.jsonl"
        vectors = [json.loads(line)["vector"] for line in vector_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(vectors), meta["chunk_count"])
        for vector in vectors:
            self.assertEqual(len(vector), 12)
            self.assertAlmostEqual(math.sqrt(sum(value * value for value in vector)), 1.0, places=8)


if __name__ == "__main__":
    unittest.main()
