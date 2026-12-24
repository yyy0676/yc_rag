import shutil
import unittest

from support import WorkspaceTestCase

from yc_rag.errors import ToolError, ToolExecutionError, ToolNotFoundError
from yc_rag.plugins_kernel import EventBus, PluginLoader, ToolRegistry, normalize_schema, normalize_tool_result


class EventBusTests(unittest.TestCase):
    def test_events_run_in_order_and_isolate_failures(self) -> None:
        bus = EventBus()
        calls = []

        def first(**kwargs):
            calls.append(("first", kwargs["value"]))
            return "a"

        def broken(**kwargs):
            calls.append(("broken", kwargs["value"]))
            raise RuntimeError("plugin failure")

        def last(**kwargs):
            calls.append(("last", kwargs["value"]))
            return "b"

        bus.on("startup", first)
        bus.on("startup", broken)
        bus.on("startup", last)
        self.assertEqual(bus.listener_count("startup"), 3)
        results = bus.emit("startup", value=7)
        self.assertEqual(results, ["a", "b"])
        self.assertEqual(calls, [("first", 7), ("broken", 7), ("last", 7)])
        self.assertTrue(bus.off("startup", broken))
        self.assertFalse(bus.off("startup", broken))
        self.assertEqual(len(bus.emit("startup", value=8)), 2)
        with self.assertRaises(ValueError):
            bus.on("", first)
        with self.assertRaises(ValueError):
            bus.on("startup", "not callable")


class ToolRegistryTests(unittest.TestCase):
    def test_register_list_and_call(self) -> None:
        registry = ToolRegistry()

        def add(arguments):
            return {"sum": arguments["a"] + arguments["b"]}

        registry.register_tool(
            "add_numbers",
            "Add two numbers",
            {"type": "object", "properties": {"a": {"type": "number"}, "b": {"type": "number"}}, "required": ["a", "b"]},
            add,
        )
        tools = registry.list_tools()
        self.assertEqual(tools[0]["name"], "add_numbers")
        self.assertEqual(tools[0]["source"], "core")
        definition = registry.openai_tools()[0]
        self.assertEqual(definition["type"], "function")
        self.assertEqual(definition["function"]["name"], "add_numbers")
        self.assertEqual(registry.call_tool("add_numbers", {"a": 2, "b": 3}), '{"sum": 5}')
        self.assertEqual(registry.call_tool("add_numbers", {"a": 2, "b": 3}), '{"sum": 5}')

    def test_validation_and_errors(self) -> None:
        registry = ToolRegistry()
        with self.assertRaises(ToolError):
            registry.register_tool("bad-name", "desc", None, lambda args: "")
        with self.assertRaises(ToolError):
            registry.register_tool("x" * 65, "desc", None, lambda args: "")
        with self.assertRaises(ToolError):
            registry.register_tool("valid_name", "desc", None, "not callable")
        registry.register_tool("valid_name", "desc", None, lambda args: args.get("x", ""), source="plugin:demo")
        with self.assertRaises(ToolError):
            registry.register_tool("valid_name", "desc", None, lambda args: "")
        self.assertEqual(registry.call_tool("valid_name", {"x": "ok"}), "ok")
        with self.assertRaises(ToolNotFoundError):
            registry.call_tool("missing")
        with self.assertRaises(ToolExecutionError):
            registry.call_tool("valid_name", ["not", "a", "dict"])
        registry.register_tool("fails", "desc", None, lambda args: 1 / 0)
        with self.assertRaises(ToolExecutionError) as context:
            registry.call_tool("fails")
        self.assertIn("执行失败", str(context.exception))
        self.assertEqual(registry.unregister_by_source("plugin:demo"), 1)
        self.assertIsNone(registry.get_tool("valid_name"))
        self.assertIsNotNone(registry.get_tool("fails"))

    def test_schema_and_result_normalisation(self) -> None:
        self.assertEqual(normalize_schema(None), {"type": "object", "properties": {}})
        self.assertEqual(normalize_schema({"type": "string"}), {"type": "object", "properties": {}})
        schema = normalize_schema(
            {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a", "missing"], "additionalProperties": False}
        )
        self.assertEqual(schema["required"], ["a"])
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(normalize_schema({"type": "object"}), {"type": "object", "properties": {}})
        self.assertEqual(normalize_tool_result(None), "")
        self.assertEqual(normalize_tool_result("text"), "text")
        self.assertEqual(normalize_tool_result(b"bytes"), "bytes")
        self.assertEqual(normalize_tool_result({"a": 1}), '{"a": 1}')
        self.assertEqual(normalize_tool_result([1, 2]), "[1, 2]")
        self.assertEqual(normalize_tool_result(5), "5")


class PluginLoaderTests(WorkspaceTestCase):
    def test_example_plugin_loads_and_current_time_works(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        plugins = self.root / "plugins"
        plugins.mkdir()
        shutil.copy2(self.root.parents[1] / "plugins" / "example_plugin.py", plugins / "example_plugin.py")
        events = EventBus()
        registry = ToolRegistry()
        loader = PluginLoader(plugins, registry, events, self.root)
        self.assertEqual(loader.load_all(), ["example_plugin"])
        self.assertEqual(loader.errors, [])
        self.assertIn("current_time", registry.tool_names())
        result = registry.call_tool("current_time", {})
        self.assertTrue(result.startswith("当前时间："))
        self.assertTrue(("UTC" in result) or ("中国标准时间" in result) or (":" in result))
        self.assertEqual(events.listener_count("startup"), 1)
        events.emit("startup")

    def test_broken_plugin_does_not_break_loader_or_remove_other_tools(self) -> None:
        plugins = self.root / "plugins"
        plugins.mkdir()
        (plugins / "a_bad.py").write_text(
            "def register(api):\n"
            "    api.register_tool('half_registered', 'x', None, lambda args: 'x')\n"
            "    raise RuntimeError('boom')\n",
            encoding="utf-8",
        )
        (plugins / "b_no_register.py").write_text("VALUE = 1\n", encoding="utf-8")
        (plugins / "c_good.py").write_text(
            "def register(api):\n"
            "    api.register_tool('good_tool', 'good', {'type': 'object', 'properties': {}}, lambda args: 'fine')\n",
            encoding="utf-8",
        )
        (plugins / "_ignored.py").write_text("raise RuntimeError('should not load')\n", encoding="utf-8")
        events = EventBus()
        registry = ToolRegistry()
        registry.register_tool("knowledge_search", "existing", None, lambda args: "existing")
        loader = PluginLoader(plugins, registry, events, self.root)
        self.assertEqual(loader.load_all(), ["c_good"])
        self.assertEqual({error["plugin"] for error in loader.errors}, {"a_bad", "b_no_register"})
        self.assertNotIn("half_registered", registry.tool_names())
        self.assertIn("good_tool", registry.tool_names())
        self.assertEqual(registry.call_tool("knowledge_search", {}), "existing")
        self.assertEqual(registry.call_tool("good_tool", {}), "fine")

    def test_plugin_cannot_shadow_core_tool(self) -> None:
        plugins = self.root / "plugins"
        plugins.mkdir()
        (plugins / "collision.py").write_text(
            "def register(api):\n"
            "    api.register_tool('knowledge_search', 'override', None, lambda args: 'bad')\n",
            encoding="utf-8",
        )
        registry = ToolRegistry()
        registry.register_tool("knowledge_search", "core", None, lambda args: "core")
        loader = PluginLoader(plugins, registry, EventBus(), self.root)
        self.assertEqual(loader.load_all(), [])
        self.assertEqual(loader.errors[0]["plugin"], "collision")
        self.assertEqual(registry.call_tool("knowledge_search", {}), "core")


if __name__ == "__main__":
    unittest.main()

