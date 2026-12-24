import json
import logging
from pathlib import Path

from . import __version__
from .agent import Agent
from .config import ConfigStore
from .errors import AppError, ToolError, ToolExecutionError
from .knowledge import KnowledgeBase
from .mcp_client import MCPManager
from .models import ModelService
from .plugins_kernel import EventBus, PluginLoader, ToolRegistry
from .skills import SkillExecutionError, SkillManager


LOGGER = logging.getLogger("yc_rag.app")


class Application:
    def __init__(self, root: Path | str, data_dir: Path | str | None = None) -> None:
        self.root = Path(root).resolve()
        self.data_dir = Path(data_dir).resolve() if data_dir is not None else self.root / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config_store = ConfigStore(self.data_dir / "config.json")
        self.models = ModelService(self.config_store)
        self.events = EventBus()
        self.registry = ToolRegistry()
        self.knowledge = KnowledgeBase(self.data_dir / "knowledge", self.models.get_active_embedding)
        self.skills = SkillManager(self.root / "skills", self.config_store)
        self.mcp = MCPManager(self.config_store, self.registry, self.root)
        self.agent = Agent(
            model_service=self.models,
            knowledge=self.knowledge,
            skills=self.skills,
            registry=self.registry,
            events=self.events,
        )
        self.plugins = PluginLoader(self.root / "plugins", self.registry, self.events, self.root)
        self.skill_tool_errors: list[str] = []
        self._started = False
        self._knowledge_search_schema = {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "要在知识库中检索的关键词或问题。"},
                "index_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选：只在这些知识库 id 中检索；省略则检索所有已启用的知识库。",
                },
                "top_k": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 12,
                    "description": "返回的相关文本块数量，1–12，默认 6。",
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        }
        self.startup()

    def startup(self) -> None:
        if self._started:
            return
        try:
            self.registry.register_tool(
                "knowledge_search",
                "在 YC-RAG 的本地知识库中检索资料。支持关键词（BM25）与向量语义混合检索；"
                "当需要查证事实、补充资料或系统提供的资料不足时调用。返回相关资料块及其出处链接。",
                self._knowledge_search_schema,
                self._handle_knowledge_search,
                source="core",
            )
        except ToolError as exc:
            LOGGER.error("注册 knowledge_search 失败：%s", exc)
        self.plugins.load_all()
        self.sync_skill_tools()
        self.mcp.sync_all()
        self._started = True
        self.events.emit("startup")

    def shutdown(self) -> None:
        self.mcp.shutdown()

    def _handle_knowledge_search(self, arguments: dict) -> str:
        query = arguments.get("query")
        if not isinstance(query, str) or not query.strip():
            raise ToolExecutionError("knowledge_search 需要非空字符串参数 query。")
        index_ids = arguments.get("index_ids")
        if index_ids is not None:
            if not isinstance(index_ids, list) or any(not isinstance(item, str) for item in index_ids):
                raise ToolExecutionError("knowledge_search 的参数 index_ids 必须是字符串数组。")
        top_k = arguments.get("top_k", 6)
        if isinstance(top_k, bool) or not isinstance(top_k, int) or not 1 <= top_k <= 12:
            raise ToolExecutionError("knowledge_search 的参数 top_k 必须是 1–12 的整数。")
        try:
            result = self.knowledge.search(query, index_ids=index_ids, top_k=top_k)
        except AppError as exc:
            raise ToolExecutionError(exc.message) from exc
        payload = {
            "query": result["query"],
            "results": [
                {
                    "chunk_id": item["chunk_id"],
                    "index_id": item["index_id"],
                    "index_title": item["index_title"],
                    "url": item["url"],
                    "heading": item["heading"],
                    "text": item["text"],
                    "score": item["score"],
                    "matched_by": item["matched_by"],
                }
                for item in result["results"]
            ],
            "warnings": result.get("warnings", []),
            "count": len(result["results"]),
        }
        return json.dumps(payload, ensure_ascii=False)

    def sync_skill_tools(self) -> None:
        self.registry.unregister_by_source("skill")
        self.skill_tool_errors = []
        skills, _errors = self.skills.discover()
        for skill in skills:
            if not skill["enabled"]:
                continue
            skill_id = skill["id"]
            tool_name = skill["tool_name"]
            parameters = {
                "type": "object",
                "properties": {
                    "input": {"type": "string", "description": "传给技能的内容、问题或材料。"}
                },
                "required": ["input"],
                "additionalProperties": False,
            }
            if skill["kind"] == "script":
                def handler(arguments: dict, target: str = skill_id) -> str:
                    input_value = arguments.get("input")
                    if not isinstance(input_value, str) or not input_value.strip():
                        raise ToolExecutionError("技能工具需要非空字符串参数 input。")
                    try:
                        return self.skills.execute(target, input_value)
                    except SkillExecutionError as exc:
                        raise ToolExecutionError(exc.message) from exc

                description = f"[技能 {skill['slash']}] {skill['description']}"
            else:
                body = skill["body"]

                def handler(arguments: dict, instruction: str = body) -> str:
                    input_value = arguments.get("input")
                    if not isinstance(input_value, str) or not input_value.strip():
                        raise ToolExecutionError("技能工具需要非空字符串参数 input。")
                    return instruction

                description = (
                    f"[提示词型技能 {skill['slash']}] {skill['description']} "
                    "调用后返回该技能的完整指令正文，请按正文继续处理。"
                )
            try:
                self.registry.register_tool(
                    tool_name,
                    description,
                    parameters,
                    handler,
                    source="skill",
                )
            except ToolError as exc:
                self.skill_tool_errors.append(f"{skill_id}：{exc}")

    def status(self) -> dict:
        models = self.models.list_public()
        chat = next((item for item in models["models"] if item["id"] == models["active_chat_id"]), None)
        embedding = next((item for item in models["models"] if item["id"] == models["active_embedding_id"]), None)
        knowledge = self.knowledge.list_indexes()
        skills = self.skills.list_public()
        return {
            "version": __version__,
            "active_chat_model": chat,
            "active_embedding_model": embedding,
            "knowledge": {
                "total": len(knowledge),
                "enabled": sum(1 for item in knowledge if item.get("enabled")),
            },
            "skills": {
                "total": len(skills["skills"]),
                "enabled": sum(1 for item in skills["skills"] if item.get("enabled")),
                "errors": skills["errors"],
            },
            "plugin_errors": list(self.plugins.errors),
            "skill_tool_errors": list(self.skill_tool_errors),
            "tools": self.registry.list_tools(),
        }
