import copy
import json
import logging
import os
import re
import subprocess
import threading
from collections import deque
from pathlib import Path

from .config import ConfigStore
from .errors import ConflictError, NotFoundError, ToolError, ToolExecutionError, ValidationError
from .plugins_kernel import ToolRegistry, normalize_schema
from .tools import mcp_tool_name


LOGGER = logging.getLogger("yc_rag.mcp")
PROTOCOL_VERSION = "2024-11-05"
CLIENT_INFO = {"name": "yc-rag", "version": "1.0.0"}
SERVER_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$")
INIT_TIMEOUT = 10.0
TOOL_TIMEOUT = 60.0


class MCPError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class _Pending:
    def __init__(self) -> None:
        self.event = threading.Event()
        self.result = None
        self.error: MCPError | None = None


class MCPClient:
    def __init__(
        self,
        name: str,
        command: str,
        args: list[str] | None = None,
        env: dict[str, str] | None = None,
        *,
        cwd: Path | None = None,
        init_timeout: float = INIT_TIMEOUT,
        call_timeout: float = TOOL_TIMEOUT,
    ) -> None:
        self.name = name
        self.command = command
        self.args = list(args or [])
        self.env = dict(env or {})
        self.cwd = Path(cwd) if cwd is not None else None
        self.init_timeout = init_timeout
        self.call_timeout = call_timeout
        self._process: subprocess.Popen | None = None
        self._pending: dict[int, _Pending] = {}
        self._pending_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._next_id = 0
        self._closed = False
        self._eof = False
        self._stderr_lines: deque[str] = deque(maxlen=40)
        self._protocol_errors: deque[str] = deque(maxlen=10)
        self._stderr_lock = threading.Lock()
        self._stdout_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._tools: list[dict] = []
        self.server_info: dict = {}
        self.protocol_version = PROTOCOL_VERSION

    def _stderr_tail(self) -> str:
        with self._stderr_lock:
            text = "\n".join(list(self._stderr_lines)[-8:]).strip()
        return text[-800:]

    def _protocol_tail(self) -> str:
        with self._stderr_lock:
            return "；".join(list(self._protocol_errors)[-3:])

    def _exit_message(self) -> str:
        parts = [f"MCP 服务「{self.name}」进程已退出或尚未启动"]
        tail = self._stderr_tail()
        if tail:
            parts.append("stderr：" + tail)
        protocol_tail = self._protocol_tail()
        if protocol_tail:
            parts.append("协议输出异常：" + protocol_tail)
        return "；".join(parts)

    @property
    def is_alive(self) -> bool:
        return (
            self._process is not None
            and not self._closed
            and not self._eof
            and self._process.poll() is None
        )

    def list_tools(self) -> list[dict]:
        return copy.deepcopy(self._tools)

    def connect(self) -> "MCPClient":
        self.close()
        self._closed = False
        self._eof = False
        self._tools = []
        self.server_info = {}
        self._stderr_lines.clear()
        self._protocol_errors.clear()
        environment = os.environ.copy()
        environment.update({str(key): str(value) for key, value in self.env.items()})
        environment.setdefault("PYTHONIOENCODING", "utf-8")
        environment.setdefault("PYTHONUTF8", "1")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            process = subprocess.Popen(
                [self.command, *self.args],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=str(self.cwd) if self.cwd else None,
                env=environment,
                creationflags=flags,
            )
        except OSError as exc:
            raise MCPError(f"MCP 服务「{self.name}」启动失败：{exc}") from exc
        self._process = process
        self._stdout_thread = threading.Thread(
            target=self._read_stdout, args=(process,), name=f"mcp-stdout-{self.name}", daemon=True
        )
        self._stderr_thread = threading.Thread(
            target=self._read_stderr, args=(process,), name=f"mcp-stderr-{self.name}", daemon=True
        )
        self._stdout_thread.start()
        self._stderr_thread.start()
        try:
            result = self._request(
                "initialize",
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": CLIENT_INFO,
                },
                timeout=self.init_timeout,
            )
            if not isinstance(result, dict):
                raise MCPError(f"MCP 服务「{self.name}」的 initialize 返回格式异常。")
            self.server_info = result.get("serverInfo") if isinstance(result.get("serverInfo"), dict) else {}
            self.protocol_version = str(result.get("protocolVersion") or PROTOCOL_VERSION)
            self._notify("notifications/initialized", {})
            self._tools = self._fetch_tools()
        except Exception:
            self.close()
            raise
        return self

    def _fetch_tools(self) -> list[dict]:
        tools: list[dict] = []
        cursor: str | None = None
        seen_cursors: set[str] = set()
        for _page in range(50):
            params = {"cursor": cursor} if cursor else {}
            result = self._request("tools/list", params, timeout=self.init_timeout)
            if not isinstance(result, dict) or not isinstance(result.get("tools", []), list):
                raise MCPError(f"MCP 服务「{self.name}」的 tools/list 返回格式异常。")
            for item in result.get("tools", []):
                if isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"].strip():
                    tools.append(copy.deepcopy(item))
            next_cursor = result.get("nextCursor")
            if not isinstance(next_cursor, str) or not next_cursor:
                break
            if next_cursor in seen_cursors:
                raise MCPError(f"MCP 服务「{self.name}」分页游标重复，已停止读取工具列表。")
            seen_cursors.add(next_cursor)
            cursor = next_cursor
        return tools

    def _read_stdout(self, process: subprocess.Popen) -> None:
        stream = process.stdout
        if stream is None:
            return
        try:
            while True:
                raw_line = stream.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", "replace").lstrip("\ufeff").strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except json.JSONDecodeError as exc:
                    with self._stderr_lock:
                        self._protocol_errors.append(f"忽略非 JSON 输出：{line[:160]}")
                    LOGGER.debug("MCP %s 输出非 JSON：%s", self.name, exc)
                    continue
                messages = message if isinstance(message, list) else [message]
                for item in messages:
                    self._handle_message(item)
        except (OSError, ValueError):
            pass
        finally:
            self._eof = True
            error = MCPError(self._exit_message())
            with self._pending_lock:
                pending = list(self._pending.values())
                self._pending.clear()
            for item in pending:
                item.error = error
                item.event.set()

    def _read_stderr(self, process: subprocess.Popen) -> None:
        stream = process.stderr
        if stream is None:
            return
        try:
            while True:
                raw_line = stream.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", "replace").rstrip()
                if line:
                    with self._stderr_lock:
                        self._stderr_lines.append(line)
        except (OSError, ValueError):
            pass

    @staticmethod
    def _pending_key(identifier: object) -> int | None:
        if isinstance(identifier, bool):
            return None
        if isinstance(identifier, int):
            return identifier
        if isinstance(identifier, str) and identifier.isdigit():
            return int(identifier)
        return None

    def _handle_message(self, message: object) -> None:
        if not isinstance(message, dict):
            return
        if "id" in message and ("result" in message or "error" in message):
            key = self._pending_key(message.get("id"))
            if key is None:
                return
            with self._pending_lock:
                pending = self._pending.pop(key, None)
            if pending is None:
                return
            if "error" in message:
                error = message.get("error")
                if isinstance(error, dict):
                    code = error.get("code")
                    detail = error.get("message") or error.get("data") or "未知错误"
                    pending.error = MCPError(
                        f"MCP 服务「{self.name}」返回 JSON-RPC 错误（{code}）：{detail}"
                    )
                else:
                    pending.error = MCPError(f"MCP 服务「{self.name}」返回错误：{error}")
            else:
                pending.result = message.get("result")
            pending.event.set()
            return
        if "id" in message and "method" in message:
            self._send_quietly(
                {
                    "jsonrpc": "2.0",
                    "id": message.get("id"),
                    "error": {"code": -32601, "message": "Method not supported by YC-RAG client"},
                }
            )

    def _send_quietly(self, payload: dict) -> None:
        try:
            self._send(payload)
        except MCPError:
            pass

    def _send(self, payload: dict) -> None:
        process = self._process
        if process is None or self._closed or self._eof or process.poll() is not None or process.stdin is None:
            raise MCPError(self._exit_message())
        data = (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        try:
            with self._write_lock:
                process.stdin.write(data)
                process.stdin.flush()
        except (BrokenPipeError, OSError, ValueError) as exc:
            raise MCPError(self._exit_message()) from exc

    def _notify(self, method: str, params: dict | None = None) -> None:
        payload: dict = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        self._send(payload)

    def _request(self, method: str, params: dict, *, timeout: float) -> object:
        pending = _Pending()
        with self._pending_lock:
            if self._closed or self._eof or self._process is None or self._process.poll() is not None:
                raise MCPError(self._exit_message())
            self._next_id += 1
            request_id = self._next_id
            self._pending[request_id] = pending
        try:
            self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        except Exception:
            with self._pending_lock:
                self._pending.pop(request_id, None)
            raise
        if not pending.event.wait(timeout):
            with self._pending_lock:
                self._pending.pop(request_id, None)
            parts = [f"MCP 服务「{self.name}」响应超时（{timeout:g} 秒）：{method}"]
            tail = self._stderr_tail()
            if tail:
                parts.append("stderr：" + tail)
            protocol_tail = self._protocol_tail()
            if protocol_tail:
                parts.append("协议输出异常：" + protocol_tail)
            raise MCPError("；".join(parts))
        if pending.error is not None:
            raise pending.error
        return pending.result

    @staticmethod
    def _tool_text(result: dict) -> str:
        parts: list[str] = []
        content = result.get("content")
        if isinstance(content, list):
            for item in content:
                if not isinstance(item, dict):
                    continue
                item_type = item.get("type")
                if item_type == "text" and isinstance(item.get("text"), str):
                    parts.append(item["text"])
                elif item_type == "image":
                    parts.append("[图片内容]")
                elif item_type == "resource":
                    resource = item.get("resource")
                    if isinstance(resource, dict) and isinstance(resource.get("text"), str):
                        parts.append(resource["text"])
                    else:
                        parts.append(json.dumps(resource, ensure_ascii=False))
                elif item_type == "resource_link":
                    parts.append(str(item.get("uri") or item.get("name") or "[资源链接]"))
                elif "text" in item:
                    parts.append(str(item["text"]))
        if not parts and result.get("structuredContent") is not None:
            structured = result["structuredContent"]
            parts.append(structured if isinstance(structured, str) else json.dumps(structured, ensure_ascii=False))
        return "\n".join(part for part in parts if part).strip()

    def call_tool(self, tool_name: str, arguments: dict | None = None, *, timeout: float | None = None) -> str:
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise MCPError("MCP 工具参数必须是 JSON 对象。")
        result = self._request(
            "tools/call",
            {"name": tool_name, "arguments": arguments},
            timeout=self.call_timeout if timeout is None else timeout,
        )
        if not isinstance(result, dict):
            raise MCPError(f"MCP 服务「{self.name}」的 tools/call 返回格式异常。")
        text = self._tool_text(result)
        if result.get("isError"):
            raise MCPError(f"MCP 工具 {self.name}/{tool_name} 报告错误：{text or '服务未提供错误详情'}")
        return text or "（MCP 工具没有返回文本内容）"

    def close(self) -> None:
        process = self._process
        self._closed = True
        with self._pending_lock:
            pending = list(self._pending.values())
            self._pending.clear()
        for item in pending:
            item.error = MCPError(f"MCP 服务「{self.name}」连接已关闭。")
            item.event.set()
        self._process = None
        if process is None:
            return
        try:
            if process.stdin is not None and not process.stdin.closed:
                try:
                    process.stdin.close()
                except OSError:
                    pass
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
            for stream in (process.stdout, process.stderr):
                try:
                    if stream is not None and not stream.closed:
                        stream.close()
                except OSError:
                    pass
        finally:
            for thread in (self._stdout_thread, self._stderr_thread):
                if thread is not None and thread is not threading.current_thread():
                    thread.join(timeout=1)
            self._stdout_thread = None
            self._stderr_thread = None


class MCPManager:
    def __init__(self, config_store: ConfigStore, registry: ToolRegistry, root: Path) -> None:
        self.config_store = config_store
        self.registry = registry
        self.root = Path(root)
        self._clients: dict[str, MCPClient] = {}
        self._runtime: dict[str, dict] = {}
        self._tool_errors: list[str] = []
        self._lock = threading.RLock()

    @staticmethod
    def _normalise_server(item: dict) -> dict | None:
        if not isinstance(item, dict):
            return None
        name = str(item.get("name") or "").strip()
        if not SERVER_NAME_PATTERN.match(name):
            return None
        command = str(item.get("command") or "").strip()
        if not command:
            return None
        args = item.get("args") if isinstance(item.get("args"), list) else []
        env = item.get("env") if isinstance(item.get("env"), dict) else {}
        return {
            "name": name,
            "command": command,
            "args": [str(value) for value in args],
            "env": {str(key): str(value) for key, value in env.items()},
            "enabled": bool(item.get("enabled", True)),
        }

    def _servers(self) -> list[dict]:
        servers: list[dict] = []
        seen: set[str] = set()
        for item in self.config_store.read().get("mcp_servers", []):
            server = self._normalise_server(item)
            if server and server["name"] not in seen:
                seen.add(server["name"])
                servers.append(server)
        return servers

    def _get_server(self, name: str) -> dict:
        for server in self._servers():
            if server["name"] == name:
                return server
        raise NotFoundError("MCP 服务不存在。")

    @staticmethod
    def _validate_payload(payload: dict, existing: dict | None = None) -> dict:
        if not isinstance(payload, dict):
            raise ValidationError("请求格式不正确，应为 JSON 对象。")
        merged = copy.deepcopy(existing) if existing else {"enabled": True, "args": [], "env": {}}
        for field in ("name", "command", "args", "env", "enabled"):
            if field in payload:
                merged[field] = payload[field]
        name = str(merged.get("name") or "").strip()
        if not SERVER_NAME_PATTERN.match(name):
            raise ValidationError("服务名称只能包含字母、数字、点、下划线和连字符，长度 1–40，且以字母或数字开头。")
        command = str(merged.get("command") or "").strip()
        if not command:
            raise ValidationError("请填写 MCP 服务的启动命令。")
        args = merged.get("args")
        if args is None:
            args = []
        if not isinstance(args, list) or any(not isinstance(value, str) for value in args):
            raise ValidationError("args 必须是字符串列表。")
        env = merged.get("env")
        if env is None:
            env = {}
        if not isinstance(env, dict) or any(not isinstance(key, str) or not isinstance(value, str) for key, value in env.items()):
            raise ValidationError("env 必须是字符串键值对象。")
        enabled = merged.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ValidationError("enabled 必须是布尔值。")
        return {
            "name": name,
            "command": command,
            "args": list(args),
            "env": {str(key): str(value) for key, value in env.items()},
            "enabled": enabled,
        }

    def _rebuild_tools(self) -> None:
        self.registry.unregister_by_source("mcp")
        self._tool_errors = []
        for server_name, client in self._clients.items():
            if not client.is_alive:
                continue
            for tool in client.list_tools():
                remote_name = tool.get("name")
                if not isinstance(remote_name, str) or not remote_name.strip():
                    continue
                registered = mcp_tool_name(server_name, remote_name)
                description = str(tool.get("description") or f"MCP 服务 {server_name} 的工具 {remote_name}")
                schema = normalize_schema(tool.get("inputSchema"))

                def handler(arguments: dict, active_client: MCPClient = client, remote: str = remote_name) -> str:
                    try:
                        return active_client.call_tool(remote, arguments)
                    except MCPError as exc:
                        raise ToolExecutionError(exc.message) from exc

                try:
                    self.registry.register_tool(
                        registered, description, schema, handler, source="mcp"
                    )
                except ToolError as exc:
                    self._tool_errors.append(f"{server_name}/{remote_name}：{exc}")

    def _connect_locked(self, server: dict) -> None:
        name = server["name"]
        previous = self._clients.pop(name, None)
        if previous is not None:
            previous.close()
        client = MCPClient(
            name,
            server["command"],
            server["args"],
            server["env"],
            cwd=self.root,
        )
        try:
            client.connect()
        except MCPError as exc:
            client.close()
            self._runtime[name] = {"status": "error", "error": exc.message}
            LOGGER.warning("MCP 服务 %s 连接失败：%s", name, exc.message)
        else:
            self._clients[name] = client
            self._runtime[name] = {"status": "connected", "error": ""}
        self._rebuild_tools()

    def _disconnect_locked(self, name: str) -> None:
        client = self._clients.pop(name, None)
        if client is not None:
            client.close()
        self._runtime.pop(name, None)

    def _check_live_locked(self) -> None:
        changed = False
        for name, client in list(self._clients.items()):
            if not client.is_alive:
                self._clients.pop(name, None)
                self._runtime[name] = {"status": "error", "error": client._exit_message()}
                client.close()
                changed = True
        if changed:
            self._rebuild_tools()

    def sync_all(self) -> None:
        with self._lock:
            servers = self._servers()
            names = {server["name"] for server in servers}
            for existing in list(self._clients):
                if existing not in names:
                    self._disconnect_locked(existing)
            for server in servers:
                name = server["name"]
                if not server["enabled"]:
                    self._disconnect_locked(name)
                    self._runtime[name] = {"status": "disabled", "error": ""}
                    continue
                if name in self._clients and self._clients[name].is_alive:
                    continue
                self._connect_locked(server)
            self._rebuild_tools()

    def list_status(self) -> list[dict]:
        with self._lock:
            self._check_live_locked()
            servers = self._servers()
            names = {server["name"] for server in servers}
            for stale in list(self._runtime):
                if stale not in names:
                    self._runtime.pop(stale, None)
            result: list[dict] = []
            for server in servers:
                name = server["name"]
                if not server["enabled"]:
                    runtime = {"status": "disabled", "error": ""}
                else:
                    runtime = self._runtime.get(
                        name,
                        {"status": "error", "error": "尚未连接，请点击「重新连接」。"},
                    )
                tools: list[dict] = []
                if runtime["status"] == "connected" and name in self._clients:
                    for tool in self._clients[name].list_tools():
                        remote_name = str(tool.get("name") or "")
                        tools.append(
                            {
                                "name": remote_name,
                                "registered_name": mcp_tool_name(name, remote_name),
                                "description": str(tool.get("description") or ""),
                                "input_schema": normalize_schema(tool.get("inputSchema")),
                            }
                        )
                result.append(
                    {
                        "name": name,
                        "command": server["command"],
                        "args": list(server["args"]),
                        "env": {key: "****" for key in server["env"]},
                        "env_count": len(server["env"]),
                        "enabled": server["enabled"],
                        "status": runtime["status"],
                        "error": runtime.get("error") or "",
                        "tools": tools,
                        "registration_errors": list(self._tool_errors),
                    }
                )
            return result

    def upsert_server(self, payload: dict) -> dict:
        with self._lock:
            existing = next((server for server in self._servers() if server["name"] == str(payload.get("name") or "").strip()), None)
            server = self._validate_payload(payload, existing)

            def apply(data: dict) -> None:
                servers = [
                    item for item in data.get("mcp_servers", [])
                    if isinstance(item, dict) and item.get("name") != server["name"]
                ]
                servers.append(server)
                data["mcp_servers"] = servers

            self.config_store.mutate(apply)
            self._runtime.pop(server["name"], None)
            if server["enabled"]:
                self._connect_locked(server)
            else:
                self._disconnect_locked(server["name"])
                self._runtime[server["name"]] = {"status": "disabled", "error": ""}
                self._rebuild_tools()
            return self._status_for(server["name"])

    def _status_for(self, name: str) -> dict:
        for server in self.list_status():
            if server["name"] == name:
                return server
        raise NotFoundError("MCP 服务不存在。")

    def set_enabled(self, name: str, enabled: bool) -> dict:
        if not isinstance(enabled, bool):
            raise ValidationError("enabled 必须是布尔值。")
        with self._lock:
            server = self._get_server(name)

            def apply(data: dict) -> None:
                for item in data.get("mcp_servers", []):
                    if isinstance(item, dict) and item.get("name") == name:
                        item["enabled"] = enabled

            self.config_store.mutate(apply)
            server["enabled"] = enabled
            if enabled:
                self._connect_locked(server)
            else:
                self._disconnect_locked(name)
                self._runtime[name] = {"status": "disabled", "error": ""}
                self._rebuild_tools()
            return self._status_for(name)

    def reconnect(self, name: str) -> dict:
        with self._lock:
            server = self._get_server(name)
            if not server["enabled"]:
                raise ConflictError("该 MCP 服务已停用，请先启用后再重新连接。")
            self._connect_locked(server)
            return self._status_for(name)

    def delete_server(self, name: str) -> None:
        with self._lock:
            self._get_server(name)

            def apply(data: dict) -> None:
                normalized = []
                for item in data.get("mcp_servers", []):
                    server = self._normalise_server(item)
                    if server and server["name"] != name:
                        normalized.append(server)
                data["mcp_servers"] = normalized

            self.config_store.mutate(apply)
            self._disconnect_locked(name)
            self._runtime.pop(name, None)
            self._rebuild_tools()

    def shutdown(self) -> None:
        with self._lock:
            for name in list(self._clients):
                self._disconnect_locked(name)
            self.registry.unregister_by_source("mcp")
            self._runtime.clear()
