import copy
import importlib.util
import json
import logging
import re
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .errors import ToolError, ToolExecutionError, ToolNotFoundError
from .tools import TOOL_NAME_PATTERN


LOGGER = logging.getLogger("yc_rag.kernel")


def normalize_schema(schema: Any) -> dict:
    if not isinstance(schema, dict) or schema.get("type") != "object":
        return {"type": "object", "properties": {}}
    normalized = copy.deepcopy(schema)
    properties = normalized.get("properties")
    normalized["properties"] = properties if isinstance(properties, dict) else {}
    required = normalized.get("required")
    if isinstance(required, list):
        normalized["required"] = [item for item in required if isinstance(item, str) and item in normalized["properties"]]
    elif "required" in normalized:
        normalized.pop("required", None)
    return normalized


def normalize_tool_result(result: Any) -> str:
    if result is None:
        return ""
    if isinstance(result, str):
        return result
    if isinstance(result, bytes):
        return result.decode("utf-8", "replace")
    if isinstance(result, (dict, list)):
        return json.dumps(result, ensure_ascii=False)
    return str(result)


class EventBus:
    def __init__(self) -> None:
        self._handlers: dict[str, list[Callable[..., Any]]] = {}
        self._lock = threading.RLock()

    def on(self, event: str, callback: Callable[..., Any]) -> Callable[..., Any]:
        if not isinstance(event, str) or not event.strip():
            raise ValueError("事件名不能为空")
        if not callable(callback):
            raise ValueError("事件回调必须可调用")
        with self._lock:
            self._handlers.setdefault(event, []).append(callback)
        return callback

    def off(self, event: str, callback: Callable[..., Any]) -> bool:
        with self._lock:
            handlers = self._handlers.get(event, [])
            if callback not in handlers:
                return False
            handlers.remove(callback)
            if not handlers:
                self._handlers.pop(event, None)
            return True

    def emit(self, event: str, **payload: Any) -> list[Any]:
        with self._lock:
            handlers = list(self._handlers.get(event, []))
        results: list[Any] = []
        for callback in handlers:
            try:
                results.append(callback(**payload))
            except Exception:
                LOGGER.exception("事件回调执行失败：%s", event)
        return results

    def listener_count(self, event: str) -> int:
        with self._lock:
            return len(self._handlers.get(event, []))


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict
    handler: Callable[[dict], Any]
    source: str

    def definition(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    def public(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
            "source": self.source,
        }


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}
        self._lock = threading.RLock()

    def register_tool(
        self,
        name: str,
        description: str,
        parameters: dict | None,
        handler: Callable[[dict], Any],
        *,
        source: str = "core",
    ) -> str:
        if not isinstance(name, str) or not TOOL_NAME_PATTERN.match(name):
            raise ToolError("工具名只能包含字母、数字、下划线，且长度不超过 64 个字符")
        if not callable(handler):
            raise ToolError("工具处理函数必须可调用")
        spec = ToolSpec(
            name=name,
            description=str(description or "").strip(),
            parameters=normalize_schema(parameters),
            handler=handler,
            source=str(source or "core"),
        )
        with self._lock:
            if name in self._tools:
                raise ToolError(f"工具已存在：{name}")
            self._tools[name] = spec
        return name

    def unregister_by_source(self, source: str) -> int:
        with self._lock:
            names = [name for name, spec in self._tools.items() if spec.source == source]
            for name in names:
                del self._tools[name]
        return len(names)

    def unregister(self, name: str) -> bool:
        with self._lock:
            return self._tools.pop(name, None) is not None

    def get_tool(self, name: str) -> ToolSpec | None:
        with self._lock:
            return self._tools.get(name)

    def list_tools(self) -> list[dict]:
        with self._lock:
            return [spec.public() for spec in self._tools.values()]

    def tool_names(self) -> list[str]:
        with self._lock:
            return list(self._tools)

    def openai_tools(self) -> list[dict]:
        with self._lock:
            return [spec.definition() for spec in self._tools.values()]

    def call_tool(self, name: str, arguments: dict | None = None) -> str:
        with self._lock:
            spec = self._tools.get(name)
        if spec is None:
            raise ToolNotFoundError(f"未找到工具：{name}")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise ToolExecutionError(f"工具 {name} 的参数必须是 JSON 对象")
        try:
            result = spec.handler(copy.deepcopy(arguments))
        except ToolError:
            raise
        except Exception as exc:
            raise ToolExecutionError(f"工具 {name} 执行失败：{exc}") from exc
        return normalize_tool_result(result)


class PluginAPI:
    def __init__(
        self,
        plugin_name: str,
        registry: ToolRegistry,
        events: EventBus,
        logger: logging.Logger,
        root: Path,
    ) -> None:
        self.plugin_name = plugin_name
        self._registry = registry
        self._events = events
        self.logger = logger
        self.root = Path(root)
        self.source = f"plugin:{plugin_name}"

    def register_tool(
        self,
        name: str,
        description: str,
        parameters: dict | None,
        handler: Callable[[dict], Any],
    ) -> str:
        return self._registry.register_tool(name, description, parameters, handler, source=self.source)

    def on(self, event: str, callback: Callable[..., Any]) -> Callable[..., Any]:
        return self._events.on(event, callback)


class PluginLoader:
    def __init__(self, plugins_dir: Path, registry: ToolRegistry, events: EventBus, root: Path) -> None:
        self.plugins_dir = Path(plugins_dir)
        self.registry = registry
        self.events = events
        self.root = Path(root)
        self.loaded: list[str] = []
        self.errors: list[dict] = []

    def load_all(self) -> list[str]:
        if not self.plugins_dir.is_dir():
            return []
        for path in sorted(self.plugins_dir.glob("*.py")):
            if path.name.startswith("_"):
                continue
            self._load_plugin(path)
        return list(self.loaded)

    def _load_plugin(self, path: Path) -> None:
        plugin_name = path.stem
        module_name = "yc_rag_plugin_" + re.sub(r"[^A-Za-z0-9_]", "_", plugin_name) + "_" + uuid.uuid4().hex[:8]
        source = f"plugin:{plugin_name}"
        try:
            spec = importlib.util.spec_from_file_location(module_name, path)
            if spec is None or spec.loader is None:
                raise ImportError("无法创建模块加载器")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            register = getattr(module, "register", None)
            if not callable(register):
                raise AttributeError("插件必须提供 register(api) 函数")
            plugin_logger = logging.getLogger(f"yc_rag.plugin.{plugin_name}")
            api = PluginAPI(plugin_name, self.registry, self.events, plugin_logger, self.root)
            register(api)
            self.loaded.append(plugin_name)
        except Exception as exc:
            self.registry.unregister_by_source(source)
            self.errors.append({"plugin": plugin_name, "error": str(exc)})
            LOGGER.exception("插件加载失败：%s", plugin_name)
