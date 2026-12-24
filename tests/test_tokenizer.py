import unittest

from yc_rag.tokenizer import fts_query, like_terms, normalize_text, query_tokens, tokenize


class TokenizerTests(unittest.TestCase):
    def test_chinese_generates_unigrams_and_bigrams(self) -> None:
        self.assertEqual(
            tokenize("缓存API怎么用"),
            ["缓", "存", "缓存", "api", "怎", "么", "用", "怎么", "么用"],
        )

    def test_english_is_lowercased_and_split_on_punctuation(self) -> None:
        self.assertEqual(
            tokenize("Fetch API, fetch() 2 times!"),
            ["fetch", "api", "fetch", "2", "time"],
        )

    def test_mixed_text_with_fullwidth_and_punctuation(self) -> None:
        self.assertEqual(tokenize("Ｆｅｔｃｈ　缓存！"), ["fetch", "缓", "存", "缓存"])
        self.assertEqual(tokenize("中文，abc-检索"), ["中", "文", "中文", "abc", "检", "索", "检索"])

    def test_single_character_chinese_query(self) -> None:
        self.assertEqual(tokenize("缓"), ["缓"])
        self.assertEqual(tokenize(""), [])
        self.assertEqual(tokenize("，。！？"), [])

    def test_query_tokens_deduplicate_and_keep_order(self) -> None:
        self.assertEqual(
            query_tokens("缓存缓存 Cache cache"),
            ["缓存", "存缓", "cache"],
        )

    def test_fts_query_is_quoted_or_expression(self) -> None:
        expression = fts_query("缓存 API")
        self.assertEqual(expression, '"缓存" OR "api"')
        self.assertEqual(fts_query("！？"), "")
        malicious = fts_query('缓存" OR "x')
        self.assertNotIn('""x', malicious)
        self.assertIn('"缓存"', malicious)

    def test_query_tokens_drop_stopwords_and_keep_content(self) -> None:
        self.assertEqual(query_tokens("What does the Fetch API provide?"), ["fetch", "api", "provide"])
        self.assertEqual(query_tokens("请告诉我请求的缓存策略有哪些"), ["请告", "请求", "缓存", "存策", "策略", "略有"])
        self.assertEqual(query_tokens("the of and"), ["the", "of", "and"])
        self.assertEqual(tokenize("provides properties browsers"), ["provide", "property", "browser"])

    def test_like_terms_use_bigrams_for_chinese(self) -> None:
        self.assertEqual(like_terms("缓存策略 cache"), ["缓存", "存策", "策略", "cache"])
        self.assertEqual(like_terms("缓"), ["缓"])

    def test_normalize_text(self) -> None:
        self.assertEqual(normalize_text("ＡＢＣ"), "abc")


if __name__ == "__main__":
    unittest.main()
