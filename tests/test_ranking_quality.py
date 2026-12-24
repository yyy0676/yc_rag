import unittest

from support import WorkspaceTestCase


class RankingQualityTests(WorkspaceTestCase):
    def test_natural_question_prefers_title_document_intro(self) -> None:
        app = self.make_app(assets=False)
        app.knowledge.add_text(
            "Fetch API",
            "# Fetch API\n\n"
            "The Fetch API provides an interface for fetching resources. It is a replacement for XMLHttpRequest.\n\n"
            "## Concepts and usage\n\n"
            "The Fetch API uses Request and Response objects. Use fetch() to make a request and read the response.\n\n"
            "## Specifications\n\n"
            "Fetch # fetch-method",
        )
        app.knowledge.add_text(
            "Using the Fetch API",
            "# Using the Fetch API\n\n"
            "The Fetch API provides a JavaScript interface for making HTTP requests and processing responses.\n\n"
            "## Reading the response body\n\n"
            "The Response interface provides methods to retrieve the body. Call response.json() after fetch resolves.\n\n"
            "## Setting headers\n\n"
            "Construct a Headers object before calling fetch with the request API.\n\n"
            "## Canceling a request\n\n"
            "Use AbortController to cancel fetch requests and provide a fallback response.",
        )
        result = app.knowledge.search("What does the Fetch API provide?", top_k=5)
        self.assertTrue(result["results"])
        top = result["results"][0]
        self.assertEqual(top["index_title"], "Fetch API")
        self.assertIn("provides an interface", top["text"])
        self.assertEqual(top["matched_by"], ["keyword"])

    def test_query_term_in_every_chunk_still_ranks_by_body_relevance(self) -> None:
        app = self.make_app(assets=False)
        app.knowledge.add_text(
            "Request: cache property",
            "# Request: cache property\n\n"
            "The cache read-only property of the Request interface contains the cache mode of the request. "
            "It controls how the request interacts with the browser HTTP cache.\n\n"
            "## Value\n\n"
            "A RequestCache value that controls the request cache mode.\n\n"
            "## Specifications\n\n"
            "Fetch # ref-for-dom-request-cache",
        )
        app.knowledge.add_text(
            "Other notes",
            "# Other notes\n\n"
            "## Streaming\n\n"
            "The response body is a readable stream; call cancel() when you abort a download.",
        )
        result = app.knowledge.search("What is the cache property of Request?", top_k=5)
        self.assertTrue(result["results"])
        top = result["results"][0]
        self.assertEqual(top["index_title"], "Request: cache property")
        self.assertIn("cache", top["text"].lower())

    def test_stopwords_do_not_swamp_english_query(self) -> None:
        app = self.make_app(assets=False)
        app.knowledge.add_text(
            "How does it work?",
            "# How does it work?\n\n"
            "What is this? How does the process work? The process is what it is. This is how it works.",
        )
        app.knowledge.add_text(
            "Storage",
            "# Storage\n\n"
            "The browser cache stores responses. This is how the cache works when the page is loaded.\n\n"
            "## Eviction\n\n"
            "The cache is evicted when storage is full.",
        )
        result = app.knowledge.search("How does the browser cache work?", top_k=5)
        self.assertTrue(result["results"])
        top = result["results"][0]
        self.assertEqual(top["index_title"], "Storage")
        self.assertIn("cache", top["text"].lower())


if __name__ == "__main__":
    unittest.main()
