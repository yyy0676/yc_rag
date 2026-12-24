import json
import logging
import re
from typing import Any

from .errors import ChatError
from .knowledge import KnowledgeBase
from .llm import LLMError, chat_completion, model_readiness_error
from .models import ModelService
from .plugins_kernel import EventBus, ToolRegistry
from .skills import SkillExecutionError, SkillManager


LOGGER = logging.getLogger("yc_rag.agent")
MAX_MODEL_ROUNDS = 8
MAX_TOOL_ROUNDS = 6
MAX_HISTORY_MESSAGES = 12
AUTO_RETRIEVE_TOP_K = 8
MAX_CONTEXT_CHARS = 16000
MAX_TOOL_RESULT_IN_TRACE = 12000


BASE_SYSTEM_PROMPT = (
    "你是 YC-RAG，一个本地运行的资料问答助手。请始终使用中文回答。\n"
    "回答规则：\n"
    "1. 优先依据系统提供的知识库资料回答。使用资料中的事实时，请用 Markdown 链接标注出处，"
    "格式为 [资料标题或章节名](URL)。\n"
    "2. 如果资料不足、检索不到相关资料，或资料与问题无关，请明确说明资料不足，不要编造。\n"
    "3. 你可以调用 knowledge_search 工具进一步检索知识库，也可以按需使用其他可用工具。"
    "不要假装调用工具，也不要引用工具没有返回的信息。\n"
    "4. 回答要准确、直接、有条理；除非用户要求，不要大段照抄原文。\n"
)


def _split_slash(message: str) -> tuple[str, str] | None:
    stripped = message.lstrip()
    if not stripped.startswith("/"):
        return None
    match = re.match(r"^(\S+)(?:\s+([\s\S]*))?$", stripped)
    if not match:
        return None
    return match.group(1), (match.group(2) or "").strip()


def _model_summary(model: dict | None) -> dict | None:
    if not model:
        return None
    return {
        "id": model.get("id"),
        "display_name": model.get("display_name"),
        "model": model.get("model"),
        "kind": model.get("kind"),
    }


def _snippet(text: str, limit: int = 220) -> str:
    compact = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(compact) <= limit:
        return compact
    return compact[:limit].rstrip() + "…"


def _source_from_result(result: dict) -> dict:
    return {
        "chunk_id": result.get("chunk_id"),
        "index_id": result.get("index_id"),
        "index_title": result.get("index_title") or result.get("title") or "",
        "url": result.get("url") or "",
        "heading": result.get("heading") or "",
        "snippet": _snippet(result.get("text") or result.get("snippet") or ""),
    }


class Agent:
    def __init__(
        self,
        *,
        model_service: ModelService,
        knowledge: KnowledgeBase,
        skills: SkillManager,
        registry: ToolRegistry,
        events: EventBus,
    ) -> None:
        self.model_service = model_service
        self.knowledge = knowledge
        self.skills = skills
        self.registry = registry
        self.events = events

    def _require_chat_model(self) -> dict:
        model = self.model_service.get_active_chat()
        readiness = model_readiness_error(model, "chat")
        if readiness:
            raise ChatError(readiness)
        return model or {}

    @staticmethod
    def _sanitise_history(history: Any) -> list[dict]:
        if history is None:
            return []
        if not isinstance(history, list):
            raise ChatError("history 必须是消息列表。")
        cleaned: list[dict] = []
        for item in history:
            if not isinstance(item, dict):
                continue
            role = item.get("role")
            content = item.get("content")
            if role not in {"user", "assistant"} or not isinstance(content, str) or not content.strip():
                continue
            cleaned.append({"role": role, "content": content[:16000]})
        return cleaned[-MAX_HISTORY_MESSAGES:]

    @staticmethod
    def _sanitise_index_ids(index_ids: Any) -> list[str] | None:
        if index_ids is None:
            return None
        if not isinstance(index_ids, list) or any(not isinstance(item, str) for item in index_ids):
            raise ChatError("index_ids 必须是知识库 id 的字符串列表。")
        seen: list[str] = []
        for item in index_ids:
            if item not in seen:
                seen.append(item)
        return seen

    def handle_chat(self, user_input: Any, history: Any = None, index_ids: Any = None) -> dict:
        if not isinstance(user_input, str) or not user_input.strip():
            raise ChatError("请输入问题内容。")
        message = user_input.strip()
        if len(message) > 20000:
            raise ChatError("单条消息过长（超过 2 万字符），请精简后再发送。")
        self.events.emit("message_received", message=message)
        slash = _split_slash(message)
        if slash is not None:
            return self._handle_slash(slash[0], slash[1])
        model = self._require_chat_model()
        history_messages = self._sanitise_history(history)
        selected = self._sanitise_index_ids(index_ids)
        return self._handle_question(message, history_messages, selected, model)

    def _handle_slash(self, token: str, content: str) -> dict:
        skills, _errors = self.skills.discover()
        matched = next((skill for skill in skills if skill["slash"] == token), None)
        if matched is None:
            enabled = [skill["slash"] for skill in skills if skill["enabled"]]
            if enabled:
                hint = "可用技能：" + "、".join(enabled)
            else:
                hint = "当前没有启用的技能，请到 Skills 页面安装或启用。"
            raise ChatError(f"未找到技能 {token}。{hint}")
        if not matched["enabled"]:
            raise ChatError(f"技能 {token} 已停用，请先到 Skills 页面启用。")
        if not content:
            raise ChatError(f"请在 {token} 后面输入内容，例如：{token} 你的问题或材料。")
        if matched["kind"] == "script":
            try:
                output = self.skills.execute(matched["id"], content)
            except SkillExecutionError as exc:
                self.events.emit(
                    "tool_called",
                    name=matched["tool_name"],
                    arguments={"input": content},
                    result="",
                    error=exc.message,
                    round=1,
                )
                raise ChatError(exc.message) from exc
            self.events.emit(
                "tool_called",
                name=matched["tool_name"],
                arguments={"input": content},
                result=output,
                error=None,
                round=1,
            )
            trace = [
                {
                    "name": matched["tool_name"],
                    "arguments": {"input": content},
                    "result": output[:MAX_TOOL_RESULT_IN_TRACE],
                    "error": None,
                    "round": 1,
                }
            ]
            return {
                "answer": output,
                "sources": [],
                "tool_calls": trace,
                "warnings": [],
                "skill": self._skill_summary(matched),
                "model": None,
            }
        model = self._require_chat_model()
        system_prompt = (
            "你是 YC-RAG 的本地助手。用户正在通过技能点名要求你按下面的技能指令工作。"
            "请严格遵循技能指令，用中文完成用户的请求；如果指令要求的信息不足，请如实说明。\n\n"
            "=== 技能指令开始 ===\n"
            + matched["body"]
            + "\n=== 技能指令结束 ==="
        )
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": content},
        ]
        summary = _model_summary(model)
        self.events.emit("before_model_call", messages=messages, tools=None, model=summary, round=1)
        try:
            response = chat_completion(model, messages, tools=None)
        except LLMError as exc:
            raise ChatError(exc.message) from exc
        self.events.emit("after_model_call", messages=messages, tools=None, model=summary, response=response, round=1)
        answer = (response.get("content") or "").strip() or "模型没有返回内容，请稍后重试。"
        return {
            "answer": answer,
            "sources": [],
            "tool_calls": [],
            "warnings": [],
            "skill": self._skill_summary(matched),
            "model": summary,
        }

    @staticmethod
    def _skill_summary(skill: dict) -> dict:
        return {
            "id": skill["id"],
            "name": skill["name"],
            "slash": skill["slash"],
            "kind": skill["kind"],
            "version": skill["version"],
        }

    def _format_context(self, results: list[dict]) -> str:
        parts: list[str] = []
        used = 0
        for number, result in enumerate(results, start=1):
            title = result.get("index_title") or "知识库资料"
            heading = result.get("heading") or ""
            url = result.get("url") or "（无链接）"
            text = str(result.get("text") or "").strip()
            block = (
                f"[资料 {number}]\n"
                f"标题：{title}\n"
                f"章节：{heading}\n"
                f"链接：{url}\n"
                f"内容：\n{text}\n"
            )
            if used + len(block) > MAX_CONTEXT_CHARS and parts:
                break
            parts.append(block)
            used += len(block)
        return "\n".join(parts)

    def _handle_question(
        self,
        message: str,
        history_messages: list[dict],
        index_ids: list[str] | None,
        model: dict,
    ) -> dict:
        warnings: list[str] = []
        sources: dict[str, dict] = {}
        trace: list[dict] = []
        auto_results: list[dict] = []
        auto_performed = False
        if index_ids is None:
            auto_performed = any(meta.get("enabled") for meta in self.knowledge.list_indexes())
        elif len(index_ids) > 0:
            auto_performed = True
        if auto_performed:
            try:
                retrieval = self.knowledge.search(message, index_ids=index_ids, top_k=AUTO_RETRIEVE_TOP_K)
            except Exception as exc:
                LOGGER.exception("自动检索失败")
                warnings.append(f"自动检索知识库失败，已跳过：{exc}")
            else:
                auto_results = retrieval.get("results", [])
                warnings.extend(retrieval.get("warnings", []))
                for result in auto_results:
                    source = _source_from_result(result)
                    if source["chunk_id"]:
                        sources[source["chunk_id"]] = source

        system_prompt = BASE_SYSTEM_PROMPT
        if auto_results:
            system_prompt += (
                "\n\n以下是系统自动从已启用知识库中检索到的资料（按相关性排序）：\n\n"
                + self._format_context(auto_results)
                + "\n请优先依据以上资料回答，并遵守出处链接要求。若以上资料不足以回答，请明确说明并可按需调用 knowledge_search。"
            )
        else:
            system_prompt += (
                "\n\n本次自动检索没有找到可用的知识库资料。"
                "如果问题需要资料支撑，请明确说明资料不足，也可以先调用 knowledge_search 工具进一步检索。"
            )
        messages: list[dict] = [{"role": "system", "content": system_prompt}, *history_messages, {"role": "user", "content": message}]
        tools = self.registry.openai_tools()
        tools_enabled = bool(tools)
        summary = _model_summary(model)
        final_content = ""
        fallback_used = False

        for round_number in range(1, MAX_MODEL_ROUNDS + 1):
            allow_tools = tools_enabled and round_number <= MAX_TOOL_ROUNDS and bool(tools)
            call_tools = tools if allow_tools else None
            self.events.emit(
                "before_model_call",
                messages=messages,
                tools=call_tools,
                model=summary,
                round=round_number,
            )
            try:
                response = chat_completion(model, messages, tools=call_tools)
            except LLMError as exc:
                if call_tools and (exc.tool_related or exc.status_code in {400, 404, 422}):
                    tools_enabled = False
                    call_tools = None
                    fallback_used = True
                    fallback_message = "当前模型接口不支持工具调用，已自动降级为仅基于上下文的回答。"
                    if fallback_message not in warnings:
                        warnings.append(fallback_message)
                    self.events.emit(
                        "before_model_call",
                        messages=messages,
                        tools=None,
                        model=summary,
                        round=round_number,
                    )
                    try:
                        response = chat_completion(model, messages, tools=None)
                    except LLMError as retry_exc:
                        raise ChatError(retry_exc.message) from retry_exc
                else:
                    raise ChatError(exc.message) from exc
            self.events.emit(
                "after_model_call",
                messages=messages,
                tools=call_tools,
                model=summary,
                response=response,
                round=round_number,
            )
            raw_tool_calls = response.get("tool_calls") or []
            if not raw_tool_calls or call_tools is None:
                final_content = (response.get("content") or "").strip()
                break

            assistant_calls: list[dict] = []
            for position, call in enumerate(raw_tool_calls):
                call_id = call.get("id") or f"call_{round_number}_{position}"
                raw_arguments = call.get("raw_arguments")
                if not isinstance(raw_arguments, str):
                    raw_arguments = json.dumps(call.get("arguments") or {}, ensure_ascii=False)
                assistant_calls.append(
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {"name": call.get("name") or "", "arguments": raw_arguments},
                    }
                )
            messages.append(
                {
                    "role": "assistant",
                    "content": response.get("content") or "",
                    "tool_calls": assistant_calls,
                }
            )
            for call, wire in zip(raw_tool_calls, assistant_calls):
                name = str(call.get("name") or "")
                arguments = call.get("arguments") if isinstance(call.get("arguments"), dict) else {}
                error = call.get("parse_error")
                if error:
                    result = f"工具执行失败：参数解析失败：{error}"
                elif not name:
                    error = "模型返回的工具调用缺少名称"
                    result = "工具执行失败：缺少工具名称"
                else:
                    try:
                        result = self.registry.call_tool(name, arguments)
                    except Exception as exc:
                        error = str(exc) or "工具执行失败"
                        result = "工具执行失败：" + error
                    else:
                        if name == "knowledge_search":
                            try:
                                payload = json.loads(result)
                            except (TypeError, json.JSONDecodeError):
                                payload = None
                            if isinstance(payload, dict):
                                for item in payload.get("results", []):
                                    if isinstance(item, dict):
                                        source = _source_from_result(item)
                                        if source["chunk_id"]:
                                            sources[source["chunk_id"]] = source
                                for warning in payload.get("warnings", []):
                                    if isinstance(warning, str) and warning not in warnings:
                                        warnings.append(warning)
                trace.append(
                    {
                        "name": name or "unknown",
                        "arguments": arguments,
                        "result": result[:MAX_TOOL_RESULT_IN_TRACE],
                        "error": error,
                        "round": round_number,
                    }
                )
                self.events.emit(
                    "tool_called",
                    name=name,
                    arguments=arguments,
                    result=result,
                    error=error,
                    round=round_number,
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": wire["id"],
                        "name": name or "unknown",
                        "content": result,
                    }
                )

        if not final_content:
            final_content = "模型没有返回有效回答，请稍后重试或调整问题。"
        return {
            "answer": final_content,
            "sources": list(sources.values()),
            "tool_calls": trace,
            "warnings": list(dict.fromkeys(warnings)),
            "skill": None,
            "model": summary,
            "fallback_used": fallback_used,
        }
