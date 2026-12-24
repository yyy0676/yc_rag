import json
import unittest

from support import MockOpenAIServer, WorkspaceTestCase, add_chat_model, tool_call

from yc_rag.errors import ChatError


class AgentTests(WorkspaceTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.mock_context = MockOpenAIServer(dimension=8)
        self.mock = self.mock_context.__enter__()
        self.addCleanup(self.mock_context.__exit__, None, None, None)
        self.app = self.make_app(assets=True)

    def configure_model(self) -> dict:
        return add_chat_model(self.app, self.mock.base_url, key="sk-agent-secret-9876")

    def add_fetch_doc(self) -> dict:
        return self.app.knowledge.add_text(
            "MDN Fetch 笔记",
            "# Fetch API\n\nFetch API 提供一个获取资源的接口，它返回一个 Promise。\n\n"
            "## 缓存\n\nCache-Control 响应头控制浏览器缓存策略，例如 no-store。",
        )["index"]

    def test_missing_chat_model_gives_clear_error_while_keyword_search_still_works(self) -> None:
        self.add_fetch_doc()
        with self.assertRaises(ChatError) as context:
            self.app.agent.handle_chat("Fetch API 是什么？")
        self.assertIn("尚未配置对话模型", str(context.exception))
        self.assertEqual(self.mock.state.chat_requests, [])
        self.assertTrue(self.app.knowledge.search("Fetch API", top_k=3)["results"])

    def test_auto_retrieval_and_knowledge_search_tool_round_trip(self) -> None:
        meta = self.add_fetch_doc()
        self.configure_model()
        self.mock.state.tool_calls = [tool_call("knowledge_search", {"query": "Fetch API 缓存", "top_k": 3})]
        self.mock.state.final_answer = "Fetch API 用于获取资源，Cache-Control 控制缓存。"
        result = self.app.agent.handle_chat("Fetch API 是什么？它和缓存有什么关系？")
        self.assertIn("Fetch API 用于获取资源", result["answer"])
        self.assertEqual(result["skill"], None)
        self.assertFalse(result["fallback_used"])
        self.assertEqual(result["warnings"], [])
        self.assertEqual(len(result["tool_calls"]), 1)
        trace = result["tool_calls"][0]
        self.assertEqual(trace["name"], "knowledge_search")
        self.assertEqual(trace["arguments"], {"query": "Fetch API 缓存", "top_k": 3})
        self.assertIsNone(trace["error"])
        self.assertIn("results", json.loads(trace["result"]))
        self.assertTrue(result["sources"])
        chunk_ids = [source["chunk_id"] for source in result["sources"]]
        self.assertEqual(len(chunk_ids), len(set(chunk_ids)))
        source = result["sources"][0]
        self.assertEqual(source["index_id"], meta["id"])
        self.assertEqual(source["index_title"], "MDN Fetch 笔记")
        self.assertIn("Fetch API", source["heading"] + source["snippet"])
        self.assertEqual(set(source.keys()), {"chunk_id", "index_id", "index_title", "url", "heading", "snippet"})

        self.assertEqual(len(self.mock.state.chat_requests), 2)
        first = self.mock.state.chat_requests[0]
        self.assertEqual(first["messages"][0]["role"], "system")
        self.assertIn("以下是系统自动从已启用知识库中检索到的资料", first["messages"][0]["content"])
        self.assertIn("Fetch API 提供一个获取资源的接口", first["messages"][0]["content"])
        names = {tool["function"]["name"] for tool in first["tools"]}
        self.assertTrue({"knowledge_search", "current_time", "skill_echo", "skill_meeting_notes"} <= names)
        self.assertEqual(first["messages"][-1], {"role": "user", "content": "Fetch API 是什么？它和缓存有什么关系？"})

        second = self.mock.state.chat_requests[1]
        self.assertEqual(second["messages"][-1]["role"], "tool")
        self.assertEqual(second["messages"][-1]["tool_call_id"], "call_mock_1")
        tool_payload = json.loads(second["messages"][-1]["content"])
        self.assertEqual(tool_payload["query"], "Fetch API 缓存")
        self.assertTrue(tool_payload["results"])
        self.assertTrue(all("text" in item and "url" in item for item in tool_payload["results"]))
        assistant_call_message = second["messages"][-2]
        self.assertEqual(assistant_call_message["role"], "assistant")
        self.assertEqual(assistant_call_message["tool_calls"][0]["id"], "call_mock_1")

    def test_history_is_validated_and_forwarded(self) -> None:
        self.configure_model()
        self.mock.state.final_answer = "继续回答。"
        history = [
            {"role": "user", "content": "上一轮问题"},
            {"role": "assistant", "content": "上一轮回答"},
            {"role": "system", "content": "should be dropped"},
            {"role": "tool", "content": "should be dropped"},
            {"role": "user", "content": 123},
        ]
        result = self.app.agent.handle_chat("这一轮问题", history=history)
        self.assertEqual(result["answer"], "继续回答。")
        messages = self.mock.state.chat_requests[0]["messages"]
        self.assertEqual(messages[0]["role"], "system")
        self.assertEqual(
            messages[1:-1],
            [
                {"role": "user", "content": "上一轮问题"},
                {"role": "assistant", "content": "上一轮回答"},
            ],
        )
        self.assertEqual(messages[-1], {"role": "user", "content": "这一轮问题"})
        with self.assertRaises(ChatError):
            self.app.agent.handle_chat("x", history="not a list")

    def test_tool_failure_triggers_fallback_without_tools(self) -> None:
        self.add_fetch_doc()
        self.configure_model()
        self.mock.state.reject_tools = True
        self.mock.state.tool_calls = [tool_call("knowledge_search", {"query": "Fetch API"})]
        self.mock.state.final_answer = "降级后仅基于上下文回答：Fetch API 用于获取资源。"
        result = self.app.agent.handle_chat("Fetch API 是做什么的？")
        self.assertTrue(result["fallback_used"])
        self.assertIn("降级后仅基于上下文回答", result["answer"])
        self.assertTrue(any("降级" in warning for warning in result["warnings"]))
        self.assertEqual(result["tool_calls"], [])
        self.assertTrue(result["sources"])
        self.assertEqual(len(self.mock.state.chat_requests), 2)
        self.assertIn("tools", self.mock.state.chat_requests[0])
        self.assertNotIn("tools", self.mock.state.chat_requests[1])
        self.assertIn("以下是系统自动从已启用知识库中检索到的资料", self.mock.state.chat_requests[1]["messages"][0]["content"])

    def test_no_knowledge_indexes_still_calls_model_with_rules(self) -> None:
        self.configure_model()
        self.mock.state.final_answer = "知识库中暂无资料，无法确认。"
        result = self.app.agent.handle_chat("请告诉我资料里的内容。")
        self.assertEqual(result["sources"], [])
        self.assertEqual(result["answer"], "知识库中暂无资料，无法确认。")
        first = self.mock.state.chat_requests[0]
        self.assertIn("本次自动检索没有找到可用的知识库资料", first["messages"][0]["content"])
        self.assertIn("knowledge_search", {tool["function"]["name"] for tool in first["tools"]})

    def test_slash_script_skill_runs_without_any_model(self) -> None:
        result = self.app.agent.handle_chat("/echo 你好 YC-RAG")
        self.assertEqual(result["answer"], "Echo: 你好 YC-RAG")
        self.assertEqual(result["sources"], [])
        self.assertEqual(result["skill"]["slash"], "/echo")
        self.assertEqual(result["skill"]["kind"], "script")
        self.assertEqual(result["tool_calls"][0]["name"], "skill_echo")
        self.assertEqual(result["tool_calls"][0]["arguments"], {"input": "你好 YC-RAG"})
        self.assertEqual(self.mock.state.chat_requests, [])

    def test_slash_prompt_skill_injects_body_as_system_instruction(self) -> None:
        self.configure_model()
        self.mock.state.final_answer = "会议纪要：……"
        result = self.app.agent.handle_chat("/meeting_notes 讨论缓存方案，下周上线。")
        self.assertEqual(result["answer"], "会议纪要：……")
        self.assertEqual(result["skill"]["slash"], "/meeting_notes")
        self.assertEqual(result["skill"]["kind"], "prompt")
        self.assertEqual(result["tool_calls"], [])
        self.assertEqual(result["sources"], [])
        request = self.mock.state.chat_requests[0]
        self.assertNotIn("tools", request)
        self.assertIn("会议纪要助手", request["messages"][0]["content"])
        self.assertIn("行动项", request["messages"][0]["content"])
        self.assertNotIn("以下是系统自动从已启用知识库中检索到的资料", request["messages"][0]["content"])
        self.assertEqual(request["messages"][1], {"role": "user", "content": "讨论缓存方案，下周上线。"})

    def test_slash_errors_are_readable(self) -> None:
        with self.assertRaises(ChatError) as context:
            self.app.agent.handle_chat("/does_not_exist hi")
        self.assertIn("未找到技能 /does_not_exist", str(context.exception))
        self.assertIn("/echo", str(context.exception))
        with self.assertRaises(ChatError) as context:
            self.app.agent.handle_chat("/echo")
        self.assertIn("请在 /echo 后面输入内容", str(context.exception))
        with self.assertRaises(ChatError):
            self.app.agent.handle_chat("   ")

    def test_model_can_call_entry_skill_prompt_skill_and_plugin_tools(self) -> None:
        self.configure_model()
        self.mock.state.tool_calls = [
            tool_call("skill_echo", {"input": "来自模型"}, "call_echo"),
            tool_call("skill_meeting_notes", {"input": "材料"}, "call_prompt"),
            tool_call("current_time", {}, "call_time"),
        ]
        self.mock.state.final_answer = "工具都调用完了。"
        result = self.app.agent.handle_chat("请使用工具。")
        self.assertEqual(result["answer"], "工具都调用完了。")
        self.assertEqual([call["name"] for call in result["tool_calls"]], ["skill_echo", "skill_meeting_notes", "current_time"])
        self.assertTrue(result["tool_calls"][0]["result"].startswith("Echo: 来自模型"))
        self.assertIn("会议纪要助手", result["tool_calls"][1]["result"])
        self.assertNotIn("description:", result["tool_calls"][1]["result"])
        self.assertTrue(result["tool_calls"][2]["result"].startswith("当前时间："))
        self.assertTrue(all(call["error"] is None for call in result["tool_calls"]))
        second = self.mock.state.chat_requests[1]
        tool_messages = [message for message in second["messages"] if message["role"] == "tool"]
        self.assertEqual(len(tool_messages), 3)
        self.assertEqual([message["tool_call_id"] for message in tool_messages], ["call_echo", "call_prompt", "call_time"])
        self.assertEqual(tool_messages[0]["content"], "Echo: 来自模型")

    def test_index_scope_restricts_auto_retrieval_and_empty_scope_skips_it(self) -> None:
        first = self.app.knowledge.add_text("缓存文档一", "# 缓存文档一\n\n## 缓存\n\n缓存命中可以提升性能。")["index"]
        second = self.app.knowledge.add_text("缓存文档二", "# 缓存文档二\n\n## 缓存\n\n缓存失效以后需要重新请求。")["index"]
        self.configure_model()
        self.mock.state.final_answer = "限定范围的回答。"
        result = self.app.agent.handle_chat("缓存怎么工作？", index_ids=[second["id"]])
        self.assertTrue(result["sources"])
        self.assertEqual({source["index_id"] for source in result["sources"]}, {second["id"]})
        system_prompt = self.mock.state.chat_requests[0]["messages"][0]["content"]
        self.assertIn("缓存失效以后需要重新请求", system_prompt)
        self.assertNotIn("缓存命中可以提升性能", system_prompt)
        self.mock.state.chat_requests.clear()
        result = self.app.agent.handle_chat("缓存怎么工作？", index_ids=[])
        self.assertEqual(result["sources"], [])
        system_prompt = self.mock.state.chat_requests[0]["messages"][0]["content"]
        self.assertNotIn("缓存命中可以提升性能", system_prompt)
        self.assertNotIn("缓存失效以后需要重新请求", system_prompt)

    def test_empty_model_tool_result_is_handled_as_readable_error(self) -> None:
        self.configure_model()
        self.mock.state.tool_calls = [tool_call("skill_echo", {}, "call_missing_input")]
        self.mock.state.final_answer = "工具参数有误，我已向用户说明。"
        result = self.app.agent.handle_chat("试试工具")
        self.assertEqual(result["answer"], "工具参数有误，我已向用户说明。")
        self.assertEqual(result["tool_calls"][0]["error"], "技能工具需要非空字符串参数 input。")
        tool_message = self.mock.state.chat_requests[1]["messages"][-1]
        self.assertIn("工具执行失败", tool_message["content"])


if __name__ == "__main__":
    unittest.main()
