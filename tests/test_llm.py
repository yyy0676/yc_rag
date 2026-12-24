import json
import time
import unittest

from support import MockOpenAIServer, tool_call

from yc_rag import llm
from yc_rag.llm import LLMError, chat_completion, embed_texts, embeddings, ensure_model_ready, test_connection


def chat_config(base_url: str, **overrides) -> dict:
    config = {
        "id": "chat_test",
        "display_name": "Test Chat",
        "kind": "chat",
        "base_url": base_url,
        "api_key": "sk-secret-abcdef123456",
        "model": "mock-chat",
    }
    config.update(overrides)
    return config


def embedding_config(base_url: str, **overrides) -> dict:
    config = {
        "id": "embed_test",
        "display_name": "Test Embedding",
        "kind": "embedding",
        "base_url": base_url,
        "api_key": "sk-embed-secret-abcdef",
        "model": "mock-embedding",
    }
    config.update(overrides)
    return config


class LLMClientTests(unittest.TestCase):
    def test_chat_completion_and_tool_calls(self) -> None:
        with MockOpenAIServer() as mock:
            mock.state.tool_calls = [tool_call("knowledge_search", {"query": "cache"})]
            config = chat_config(mock.base_url + "/")
            messages = [{"role": "user", "content": "hello"}]
            tools = [{"type": "function", "function": {"name": "knowledge_search", "description": "x", "parameters": {"type": "object", "properties": {}}}}]
            result = chat_completion(config, messages, tools=tools)
            self.assertEqual(result["content"], "")
            self.assertEqual(result["finish_reason"], "tool_calls")
            self.assertEqual(len(result["tool_calls"]), 1)
            call = result["tool_calls"][0]
            self.assertEqual(call["name"], "knowledge_search")
            self.assertEqual(call["arguments"], {"query": "cache"})
            self.assertEqual(call["parse_error"], None)
            self.assertEqual(mock.state.chat_requests[0]["model"], "mock-chat")
            self.assertIn("tools", mock.state.chat_requests[0])

            mock.state.tool_calls = None
            final = chat_completion(config, messages)
            self.assertEqual(final["content"], "这是模拟模型返回的最终答案。")
            self.assertEqual(final["tool_calls"], [])

    def test_invalid_tool_arguments_are_reported_not_raised(self) -> None:
        with MockOpenAIServer() as mock:
            mock.state.tool_calls = [
                {"id": "call_bad", "type": "function", "function": {"name": "echo", "arguments": "{not json"}}
            ]
            result = chat_completion(chat_config(mock.base_url), [{"role": "user", "content": "x"}], tools=[{"type": "function", "function": {"name": "echo"}}])
            call = result["tool_calls"][0]
            self.assertEqual(call["arguments"], {})
            self.assertIn("不是合法 JSON", call["parse_error"])

    def test_http_error_is_readable_and_api_key_is_redacted(self) -> None:
        with MockOpenAIServer() as mock:
            mock.state.chat_error = (401, "Incorrect API key provided: sk-secret-abcdef123456")
            with self.assertRaises(LLMError) as context:
                chat_completion(chat_config(mock.base_url), [{"role": "user", "content": "hi"}])
            message = str(context.exception)
            self.assertIn("HTTP 401", message)
            self.assertIn("模型接口返回错误", message)
            self.assertNotIn("sk-secret-abcdef123456", message)
            self.assertIn("***", message)

    def test_tool_related_http_error_is_flagged(self) -> None:
        with MockOpenAIServer() as mock:
            mock.state.reject_tools = True
            with self.assertRaises(LLMError) as context:
                chat_completion(chat_config(mock.base_url), [{"role": "user", "content": "hi"}], tools=[{"type": "function", "function": {"name": "x"}}])
            self.assertEqual(context.exception.status_code, 400)
            self.assertTrue(context.exception.tool_related)

    def test_non_json_response_is_readable(self) -> None:
        with MockOpenAIServer() as mock:
            mock.state.non_json = True
            with self.assertRaises(LLMError) as context:
                chat_completion(chat_config(mock.base_url), [{"role": "user", "content": "hi"}])
            self.assertIn("不是有效 JSON", str(context.exception))
            with self.assertRaises(LLMError) as context:
                embeddings(embedding_config(mock.base_url), ["x"])
            self.assertIn("不是有效 JSON", str(context.exception))

    def test_timeout_is_readable(self) -> None:
        with MockOpenAIServer() as mock:
            mock.state.delay = 0.5
            started = time.monotonic()
            with self.assertRaises(LLMError) as context:
                chat_completion(chat_config(mock.base_url), [{"role": "user", "content": "hi"}], timeout=0.05)
            self.assertIn("超时", str(context.exception))
            self.assertLess(time.monotonic() - started, 0.5)

    def test_missing_configuration_errors(self) -> None:
        with self.assertRaises(LLMError) as context:
            ensure_model_ready(None, "chat")
        self.assertIn("尚未配置对话模型", str(context.exception))
        with self.assertRaises(LLMError) as context:
            ensure_model_ready({"base_url": "https://x", "model": "m", "api_key": ""}, "embedding")
        self.assertIn("未配置 API Key", str(context.exception))
        with self.assertRaises(LLMError) as context:
            chat_completion({"base_url": "https://x", "model": "m", "api_key": ""}, [])
        self.assertIn("未配置 API Key", str(context.exception))

    def test_embeddings_and_batches(self) -> None:
        with MockOpenAIServer(dimension=6) as mock:
            config = embedding_config(mock.base_url)
            vectors = embed_texts(config, [f"text {index}" for index in range(20)], batch_size=16)
            self.assertEqual(len(vectors), 20)
            self.assertTrue(all(len(vector) == 6 for vector in vectors))
            self.assertEqual([len(request["input"]) for request in mock.state.embedding_requests], [16, 4])
            self.assertEqual(mock.state.embedding_requests[0]["model"], "mock-embedding")
            sorted_vectors = embeddings(config, ["a", "b", "c"])
            self.assertEqual(len(sorted_vectors), 3)
            self.assertEqual(mock.state.embedding_requests[-1]["input"], ["a", "b", "c"])

    def test_embeddings_error_and_dimension_validation(self) -> None:
        with MockOpenAIServer() as mock:
            mock.state.embedding_error = (500, "embedding backend unavailable")
            with self.assertRaises(LLMError) as context:
                embed_texts(embedding_config(mock.base_url), ["a", "b"], batch_size=1)
            self.assertIn("生成向量失败", str(context.exception))
            self.assertIn("第 1 批", str(context.exception))
            self.assertIn("embedding backend unavailable", str(context.exception))
            mock.state.embedding_error = None
            mock.state.embedding_function = lambda text: [1.0, 2.0] if "short" in text else [1.0, 2.0, 3.0]
            with self.assertRaises(LLMError) as context:
                embeddings(embedding_config(mock.base_url), ["short", "long"])
            self.assertIn("维度不一致", str(context.exception))

    def test_test_connection_for_chat_and_embedding(self) -> None:
        with MockOpenAIServer(dimension=5) as mock:
            mock.state.final_answer = "OK"
            chat_result = test_connection(chat_config(mock.base_url))
            self.assertTrue(chat_result["ok"])
            self.assertIn("连接成功", chat_result["message"])
            self.assertIn("OK", chat_result["message"])
            embed_result = test_connection(embedding_config(mock.base_url))
            self.assertTrue(embed_result["ok"])
            self.assertEqual(embed_result["dimension"], 5)
            self.assertIn("连接成功", embed_result["message"])

    def test_legacy_function_call_is_converted(self) -> None:
        self.assertEqual(llm._decode_content([{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]), "ab")
        self.assertEqual(llm._decode_content(None), "")
        calls = llm._normalise_tool_calls(
            {"function_call": {"name": "current_time", "arguments": "{}"}, "content": None}
        )
        self.assertEqual(calls[0]["name"], "current_time")
        self.assertEqual(calls[0]["arguments"], {})


if __name__ == "__main__":
    unittest.main()
