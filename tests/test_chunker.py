import unittest

from yc_rag.chunker import (
    MAX_CHUNK_CHARS,
    build_chunks,
    prepare_blocks,
    serialize_blocks,
)
from yc_rag.ingest import blocks_from_text


class ChunkerTests(unittest.TestCase):
    def test_explicit_heading_hierarchy_anchor_and_size(self) -> None:
        sentences = "".join(
            f"第{i}条规则说明缓存如何工作，以及浏览器在什么时候复用已经保存的响应。"
            for i in range(1, 91)
        )
        blocks = [
            {"kind": "heading", "level": 1, "text": "使用指南", "anchor": None},
            {"kind": "heading", "level": 2, "text": "缓存", "anchor": "cache"},
            {"kind": "heading", "level": 3, "text": "强制缓存", "anchor": "strong-cache"},
            {"kind": "paragraph", "text": sentences, "anchor": None},
        ]
        chunks = build_chunks(blocks, "使用指南", "https://example.com/guide#old")
        self.assertGreaterEqual(len(chunks), 4)
        self.assertEqual([chunk["seq"] for chunk in chunks], list(range(len(chunks))))
        self.assertTrue(all(chunk["heading"] == "使用指南 > 缓存 > 强制缓存" for chunk in chunks))
        self.assertTrue(all(chunk["url"] == "https://example.com/guide#strong-cache" for chunk in chunks))
        self.assertTrue(all(len(chunk["text"]) <= MAX_CHUNK_CHARS for chunk in chunks))
        self.assertGreaterEqual(len(chunks[0]["text"]), 650)
        self.assertGreaterEqual(len(chunks[1]["text"]), 700)
        overlap = chunks[1]["text"].split("\n\n", 1)[0]
        self.assertGreater(len(overlap), 20)
        self.assertIn(overlap, chunks[0]["text"])
        self.assertTrue(chunks[1]["text"].startswith(overlap))

    def test_heading_stack_returns_to_parent_and_inherits_anchor(self) -> None:
        blocks = [
            {"kind": "heading", "level": 1, "text": "Root", "anchor": None},
            {"kind": "heading", "level": 2, "text": "Alpha", "anchor": "alpha"},
            {"kind": "paragraph", "text": "Alpha body text.", "anchor": None},
            {"kind": "heading", "level": 3, "text": "Alpha Child", "anchor": None},
            {"kind": "paragraph", "text": "Child body text.", "anchor": None},
            {"kind": "heading", "level": 2, "text": "Beta", "anchor": "beta"},
            {"kind": "paragraph", "text": "Beta body text.", "anchor": None},
        ]
        chunks = build_chunks(blocks, "Root", "https://example.com/root")
        self.assertEqual(
            [chunk["heading"] for chunk in chunks],
            ["Root > Alpha", "Root > Alpha > Alpha Child", "Root > Beta"],
        )
        self.assertEqual(
            [chunk["url"] for chunk in chunks],
            [
                "https://example.com/root#alpha",
                "https://example.com/root#alpha",
                "https://example.com/root#beta",
            ],
        )

    def test_plain_text_without_headings_uses_title(self) -> None:
        paragraphs = "\n\n".join(
            f"第{i}段是一段没有标题的纯文本，用来确认会按段落切分并保留标题作为章节。" for i in range(1, 35)
        )
        blocks = blocks_from_text(paragraphs)
        chunks = build_chunks(blocks, "粘贴的说明", None)
        self.assertGreaterEqual(len(chunks), 2)
        self.assertTrue(all(chunk["heading"] == "粘贴的说明" for chunk in chunks))
        self.assertTrue(all(chunk["url"] == "" for chunk in chunks))
        self.assertTrue(all(len(chunk["text"]) <= MAX_CHUNK_CHARS for chunk in chunks))

    def test_markdown_blocks_preserve_code_and_lists(self) -> None:
        text = (
            "# 标题\n\n导语段落。\n\n"
            "## 步骤\n\n- 第一步\n- 第二步\n\n"
            "```python\nprint('hello')\nprint('world')\n```\n\n"
            "| 名称 | 说明 |\n| --- | --- |\n| cache | 缓存 |\n"
        )
        blocks = blocks_from_text(text)
        kinds = [block["kind"] for block in blocks]
        self.assertIn("heading", kinds)
        self.assertIn("code", kinds)
        self.assertIn("list_item", kinds)
        code = next(block["text"] for block in blocks if block["kind"] == "code")
        self.assertEqual(code, "print('hello')\nprint('world')")
        chunks = build_chunks(blocks, "标题")
        self.assertTrue(any("print('hello')" in chunk["text"] for chunk in chunks))
        self.assertTrue(any("第一步" in chunk["text"] for chunk in chunks))

    def test_short_heading_only_section_produces_no_empty_chunk(self) -> None:
        blocks = [
            {"kind": "heading", "level": 1, "text": "Root", "anchor": None},
            {"kind": "heading", "level": 2, "text": "Empty", "anchor": "empty"},
            {"kind": "heading", "level": 2, "text": "Real", "anchor": "real"},
            {"kind": "paragraph", "text": "Real content.", "anchor": None},
        ]
        chunks = build_chunks(blocks, "Root")
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0]["heading"], "Root > Real")
        self.assertEqual(chunks[0]["seq"], 0)

    def test_serialize_and_prepare_blocks(self) -> None:
        blocks = [
            {"kind": "heading", "level": 2, "text": "二级标题", "anchor": None},
            {"kind": "paragraph", "text": "正文", "anchor": None},
            {"kind": "code", "text": "a = 1", "anchor": None},
        ]
        prepared = prepare_blocks(blocks, "文档标题")
        self.assertEqual(prepared[0]["kind"], "heading")
        self.assertEqual(prepared[0]["level"], 1)
        self.assertEqual(prepared[0]["text"], "文档标题")
        text = serialize_blocks(prepared)
        self.assertIn("# 文档标题", text)
        self.assertIn("## 二级标题", text)
        self.assertIn("```\na = 1\n```", text)


if __name__ == "__main__":
    unittest.main()

