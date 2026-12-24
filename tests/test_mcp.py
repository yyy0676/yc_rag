import json
import sys
import time
import unittest
from pathlib import Path

from support import REPO_ROOT, WorkspaceTestCase

from yc_rag.app import Application
from yc_rag.mcp_client import MCPClient, MCPError


EXAMPLE_SERVER = REPO_ROOT / "examples" / "example_mcp_server.py"


class MCPClientTests(WorkspaceTestCase):
    def test_example_server_initialize_list_and_call(self) -> None:
        client = MCPClient("demo", sys.executable, [str(EXAMPLE_SERVER)], cwd=REPO_ROOT, init_timeout=5, call_timeout=5)
        self.addCleanup(client.close)
        client.connect()
        self.assertTrue(client.is_alive)
        self.assertEqual(client.server_info["name"], "yc-rag-example")
        tools = client.list_tools()
        self.assertEqual([tool["name"] for tool in tools], ["echo", "add"])
        self.assertEqual(tools[0]["inputSchema"]["required"], ["text"])
        self.assertEqual(client.call_tool("echo", {"text": "你好 MCP"}), "Echo: 你好 MCP")
        self.assertEqual(client.call_tool("add", {"a": 2, "b": 3}), "5")
        self.assertEqual(client.call_tool("add", {"a": 1.5, "b": 2.25}), "3.75")
        with self.assertRaises(MCPError) as context:
            client.call_tool("echo", {"text": 123})
        self.assertIn("报告错误", str(context.exception))
        with self.assertRaises(MCPError):
            client.call_tool("not_a_tool", {})
        client.close()
        self.assertFalse(client.is_alive)

    def test_missing_command_is_readable(self) -> None:
        client = MCPClient("missing", "definitely_not_a_real_command_yc_rag", [], cwd=self.root, init_timeout=1)
        with self.assertRaises(MCPError) as context:
            client.connect()
        self.assertIn("启动失败", str(context.exception))
        self.assertFalse(client.is_alive)

    def test_silent_server_times_out_without_hanging(self) -> None:
        script = self.root / "silent.py"
        script.write_text("import time\nwhile True:\n    time.sleep(0.2)\n", encoding="utf-8")
        client = MCPClient("silent", sys.executable, [str(script)], cwd=self.root, init_timeout=0.35)
        started = time.monotonic()
        with self.assertRaises(MCPError) as context:
            client.connect()
        self.assertIn("响应超时", str(context.exception))
        self.assertIn("initialize", str(context.exception))
        self.assertLess(time.monotonic() - started, 4.0)
        self.assertFalse(client.is_alive)

    def test_stderr_is_drained_and_env_is_passed(self) -> None:
        script = self.root / "noisy.py"
        script.write_text(
            "import json, os, sys\n"
            "for i in range(2500):\n"
            "    print('stderr log line ' + str(i) + ' ' + 'x' * 30, file=sys.stderr)\n"
            "TOOLS = [{'name': 'which_env', 'description': 'Return env', 'inputSchema': {'type': 'object', 'properties': {}}}]\n"
            "def send(obj):\n"
            "    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + '\\n')\n"
            "    sys.stdout.flush()\n"
            "for raw in sys.stdin:\n"
            "    line = raw.strip()\n"
            "    if not line: continue\n"
            "    msg = json.loads(line)\n"
            "    method = msg.get('method')\n"
            "    mid = msg.get('id')\n"
            "    if method == 'initialize':\n"
            "        send({'jsonrpc': '2.0', 'id': mid, 'result': {'protocolVersion': '2024-11-05', 'capabilities': {'tools': {}}, 'serverInfo': {'name': 'noisy', 'version': '1'}}})\n"
            "    elif method == 'tools/list':\n"
            "        send({'jsonrpc': '2.0', 'id': mid, 'result': {'tools': TOOLS}})\n"
            "    elif method == 'tools/call':\n"
            "        send({'jsonrpc': '2.0', 'id': mid, 'result': {'content': [{'type': 'text', 'text': os.environ.get('MOCK_SECRET', 'missing')}], 'isError': False}})\n",
            encoding="utf-8",
        )
        client = MCPClient(
            "noisy",
            sys.executable,
            [str(script)],
            {"MOCK_SECRET": "环境变量-ok"},
            cwd=self.root,
            init_timeout=5,
            call_timeout=5,
        )
        self.addCleanup(client.close)
        client.connect()
        self.assertEqual([tool["name"] for tool in client.list_tools()], ["which_env"])
        self.assertEqual(client.call_tool("which_env", {}), "环境变量-ok")
        self.assertTrue(client.is_alive)

    def test_jsonrpc_error_from_server_is_readable(self) -> None:
        script = self.root / "jsonrpc_error.py"
        script.write_text(
            "import json, sys\n"
            "for raw in sys.stdin:\n"
            "    msg = json.loads(raw)\n"
            "    if msg.get('method') == 'initialize':\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': msg.get('id'), 'error': {'code': -32001, 'message': 'server exploded'}}) + '\\n')\n"
            "        sys.stdout.flush()\n",
            encoding="utf-8",
        )
        client = MCPClient("errorer", sys.executable, [str(script)], cwd=self.root, init_timeout=2)
        with self.assertRaises(MCPError) as context:
            client.connect()
        self.assertIn("JSON-RPC 错误", str(context.exception))
        self.assertIn("-32001", str(context.exception))
        self.assertIn("server exploded", str(context.exception))
        self.assertFalse(client.is_alive)


class MCPManagerTests(WorkspaceTestCase):
    def test_manager_connect_toggle_call_delete_and_mask_env(self) -> None:
        app = self.make_app(assets=False)
        self.addCleanup(app.shutdown)
        server = app.mcp.upsert_server(
            {
                "name": "demo",
                "command": sys.executable,
                "args": [str(EXAMPLE_SERVER)],
                "env": {"TOKEN": "super-secret-value"},
                "enabled": True,
            }
        )
        self.assertEqual(server["status"], "connected")
        self.assertEqual(server["error"], "")
        self.assertEqual([tool["name"] for tool in server["tools"]], ["echo", "add"])
        self.assertEqual(server["tools"][0]["registered_name"], "mcp__demo__echo")
        self.assertEqual(server["env"], {"TOKEN": "****"})
        self.assertNotIn("super-secret-value", json.dumps(app.mcp.list_status(), ensure_ascii=False))
        self.assertIn("mcp__demo__echo", app.registry.tool_names())
        self.assertIn("mcp__demo__add", app.registry.tool_names())
        self.assertEqual(app.registry.call_tool("mcp__demo__echo", {"text": "hi"}), "Echo: hi")
        self.assertEqual(app.registry.call_tool("mcp__demo__add", {"a": 4, "b": 6}), "10")
        with self.assertRaises(Exception) as context:
            app.registry.call_tool("mcp__demo__echo", {"text": 123})
        self.assertIn("报告错误", str(context.exception))

        disabled = app.mcp.set_enabled("demo", False)
        self.assertEqual(disabled["status"], "disabled")
        self.assertEqual(disabled["tools"], [])
        self.assertNotIn("mcp__demo__echo", app.registry.tool_names())
        self.assertEqual(app.config_store.read()["mcp_servers"][0]["enabled"], False)

        enabled = app.mcp.set_enabled("demo", True)
        self.assertEqual(enabled["status"], "connected")
        self.assertIn("mcp__demo__echo", app.registry.tool_names())
        reconnected = app.mcp.reconnect("demo")
        self.assertEqual(reconnected["status"], "connected")
        self.assertEqual(app.registry.call_tool("mcp__demo__echo", {"text": "again"}), "Echo: again")

        app.mcp.set_enabled("demo", False)
        with self.assertRaises(Exception) as context:
            app.mcp.reconnect("demo")
        self.assertIn("已停用", str(context.exception))

        app.mcp.delete_server("demo")
        self.assertEqual(app.mcp.list_status(), [])
        self.assertEqual(app.config_store.read()["mcp_servers"], [])
        self.assertFalse(any(name.startswith("mcp__") for name in app.registry.tool_names()))

    def test_failed_connect_is_reported_without_crashing(self) -> None:
        app = self.make_app(assets=False)
        self.addCleanup(app.shutdown)
        server = app.mcp.upsert_server(
            {"name": "broken", "command": "definitely_missing_mcp_command", "args": [], "env": {}, "enabled": True}
        )
        self.assertEqual(server["status"], "error")
        self.assertIn("启动失败", server["error"])
        self.assertEqual(server["tools"], [])
        listing = app.mcp.list_status()
        self.assertEqual(listing[0]["status"], "error")
        self.assertNotIn("mcp__broken__", " ".join(app.registry.tool_names()))
        app.mcp.set_enabled("broken", False)
        self.assertEqual(app.mcp.list_status()[0]["status"], "disabled")

    def test_enabled_server_connects_during_application_startup(self) -> None:
        (self.root / "skills").mkdir()
        (self.root / "plugins").mkdir()
        (self.root / "data").mkdir()
        config = {
            "models": [],
            "active_chat_id": None,
            "active_embedding_id": None,
            "mcp_servers": [
                {
                    "name": "startup_demo",
                    "command": sys.executable,
                    "args": [str(EXAMPLE_SERVER)],
                    "env": {},
                    "enabled": True,
                }
            ],
            "disabled_skills": [],
        }
        (self.root / "data" / "config.json").write_text(json.dumps(config), encoding="utf-8")
        app = Application(self.root)
        self.addCleanup(app.shutdown)
        status = app.mcp.list_status()[0]
        self.assertEqual(status["name"], "startup_demo")
        self.assertEqual(status["status"], "connected")
        self.assertIn("mcp__startup_demo__echo", app.registry.tool_names())
        self.assertEqual(app.registry.call_tool("mcp__startup_demo__echo", {"text": "at startup"}), "Echo: at startup")

    def test_invalid_input_schema_falls_back_to_object(self) -> None:
        script = self.root / "weird_schema.py"
        script.write_text(
            "import json, sys\n"
            "for raw in sys.stdin:\n"
            "    msg = json.loads(raw)\n"
            "    mid = msg.get('id')\n"
            "    method = msg.get('method')\n"
            "    def send(result):\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': result}) + '\\n')\n"
            "        sys.stdout.flush()\n"
            "    if method == 'initialize':\n"
            "        send({'protocolVersion': '2024-11-05', 'capabilities': {'tools': {}}, 'serverInfo': {'name': 'weird', 'version': '1'}})\n"
            "    elif method == 'tools/list':\n"
            "        send({'tools': [{'name': 'bad-schema!', 'description': 'Weird', 'inputSchema': 'not an object'}]})\n",
            encoding="utf-8",
        )
        app = self.make_app(assets=False)
        self.addCleanup(app.shutdown)
        server = app.mcp.upsert_server(
            {"name": "my.server", "command": sys.executable, "args": [str(script)], "env": {}, "enabled": True}
        )
        self.assertEqual(server["status"], "connected")
        registered = server["tools"][0]["registered_name"]
        self.assertRegex(registered, r"^[A-Za-z0-9_]{1,64}$")
        self.assertTrue(registered.startswith("mcp__my_server__bad_schema"))
        spec = app.registry.get_tool(registered)
        self.assertIsNotNone(spec)
        self.assertEqual(spec.parameters, {"type": "object", "properties": {}})

    def test_server_name_and_config_validation(self) -> None:
        app = self.make_app(assets=False)
        self.addCleanup(app.shutdown)
        with self.assertRaises(Exception):
            app.mcp.upsert_server({"name": "bad name!", "command": "python"})
        with self.assertRaises(Exception):
            app.mcp.upsert_server({"name": "valid", "command": ""})
        with self.assertRaises(Exception):
            app.mcp.upsert_server({"name": "valid", "command": "python", "args": "not-a-list"})
        with self.assertRaises(Exception):
            app.mcp.upsert_server({"name": "valid", "command": "python", "env": {"A": 1}})
        with self.assertRaises(Exception):
            app.mcp.set_enabled("missing", True)
        with self.assertRaises(Exception):
            app.mcp.delete_server("missing")


if __name__ == "__main__":
    unittest.main()
