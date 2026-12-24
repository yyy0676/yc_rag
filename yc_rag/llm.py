import json
import math
import socket
import ssl
import urllib.error
import urllib.request
import uuid
from typing import Any

from . import __version__


CHAT_TIMEOUT = 120.0
EMBED_TIMEOUT = 60.0
TEST_TIMEOUT = 30.0
MAX_RESPONSE_BYTES = 32 * 1024 * 1024
USER_AGENT = f"YC-RAG/{__version__}"


class LLMError(Exception):
    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        tool_related: bool = False,
        detail: str = "",
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.tool_related = tool_related
        self.detail = detail

    def __str__(self) -> str:
        return self.message


def model_readiness_error(config: dict | None, kind: str) -> str | None:
    label = "对话模型" if kind == "chat" else "嵌入模型"
    if not isinstance(config, dict) or not config:
        return f"尚未配置{label}。请先打开「模型设置」，添加{label}并设为当前模型。"
    if not str(config.get("base_url") or "").strip() or not str(config.get("model") or "").strip():
        return f"{label}配置不完整，请到「模型设置」检查 Base URL 和模型名称。"
    if not str(config.get("api_key") or "").strip():
        return f"{label}未配置 API Key。请到「模型设置」填写 API Key 后再试。"
    return None


def ensure_model_ready(config: dict | None, kind: str) -> None:
    error = model_readiness_error(config, kind)
    if error:
        raise LLMError(error)


def _redact(text: Any, api_key: str) -> str:
    value = str(text)
    if api_key:
        value = value.replace(api_key, "***")
    return value


def _endpoint(base_url: str, suffix: str) -> str:
    base = str(base_url or "").strip().rstrip("/")
    if base.endswith(suffix):
        return base
    return base + suffix


def _extract_error_detail(raw: bytes) -> str:
    text = raw.decode("utf-8", "replace").strip()
    if not text:
        return "上游没有返回错误详情"
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return text[:500]
    if isinstance(parsed, dict):
        error = parsed.get("error")
        if isinstance(error, dict):
            message = error.get("message") or error.get("detail") or error.get("code")
            if message:
                return str(message)[:500]
        if isinstance(error, str) and error:
            return error[:500]
        for key in ("message", "detail", "msg"):
            if parsed.get(key):
                return str(parsed[key])[:500]
    return text[:500]


def _tool_related_error(status_code: int | None, detail: str) -> bool:
    if status_code not in {400, 404, 422}:
        return False
    lowered = detail.lower()
    markers = ("tool", "function", "工具", "函数", "tool_choice", "additional properties")
    return any(marker in lowered for marker in markers)


def _post_json(url: str, payload: dict, api_key: str, timeout: float) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    status = 0
    raw = b""
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = int(getattr(response, "status", 200) or 200)
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        status_code = exc.code
        try:
            error_raw = exc.read(65536)
        except Exception:
            error_raw = b""
        finally:
            exc.close()
        detail = _redact(_extract_error_detail(error_raw), api_key)
        message = f"模型接口返回错误（HTTP {status_code}）：{detail}"
        raise LLMError(
            message,
            status_code=status_code,
            tool_related=_tool_related_error(status_code, detail),
            detail=detail,
        ) from exc
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, (TimeoutError, socket.timeout)):
            raise LLMError(f"请求模型接口超时（{timeout:g} 秒），请稍后重试。") from exc
        if isinstance(reason, ssl.SSLError):
            raise LLMError(f"模型接口 TLS/SSL 连接失败：{_redact(reason, api_key)}") from exc
        raise LLMError(f"无法连接模型接口：{_redact(reason, api_key)}") from exc
    except (TimeoutError, socket.timeout) as exc:
        raise LLMError(f"请求模型接口超时（{timeout:g} 秒），请稍后重试。") from exc
    except ssl.SSLError as exc:
        raise LLMError(f"模型接口 TLS/SSL 连接失败：{_redact(exc, api_key)}") from exc
    except OSError as exc:
        raise LLMError(f"与模型接口通信失败：{_redact(exc, api_key)}") from exc

    if len(raw) > MAX_RESPONSE_BYTES:
        raise LLMError("模型接口返回内容过大，已停止读取。")
    try:
        parsed = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        preview = _redact(raw[:300].decode("utf-8", "replace").replace("\n", " "), api_key)
        raise LLMError(f"模型接口返回的不是有效 JSON（HTTP {status}）：{preview}") from exc
    if not isinstance(parsed, dict):
        raise LLMError("模型接口返回格式异常：顶层应为 JSON 对象。")
    if parsed.get("error") and "choices" not in parsed and "data" not in parsed:
        detail = _redact(_extract_error_detail(raw), api_key)
        raise LLMError(f"模型接口返回错误：{detail}", status_code=status, detail=detail)
    return parsed


def _decode_content(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
            elif isinstance(item, str):
                parts.append(item)
        return "".join(parts)
    return str(value)


def _parse_arguments(raw: Any) -> tuple[dict, str, str | None]:
    if raw is None or raw == "":
        return {}, "{}", None
    if isinstance(raw, dict):
        return raw, json.dumps(raw, ensure_ascii=False), None
    if not isinstance(raw, str):
        return {}, json.dumps(raw, ensure_ascii=False), "工具参数格式不受支持"
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        return {}, raw, f"工具参数不是合法 JSON：{exc.msg}"
    if not isinstance(parsed, dict):
        return {}, raw, "工具参数必须是 JSON 对象"
    return parsed, raw, None


def _normalise_tool_calls(message: dict) -> list[dict]:
    calls: list[dict] = []
    raw_calls = message.get("tool_calls")
    if not isinstance(raw_calls, list):
        raw_calls = []
    for call in raw_calls:
        if not isinstance(call, dict):
            continue
        function = call.get("function") if isinstance(call.get("function"), dict) else {}
        arguments, raw_arguments, parse_error = _parse_arguments(function.get("arguments"))
        calls.append(
            {
                "id": str(call.get("id") or f"call_{uuid.uuid4().hex[:12]}"),
                "name": str(function.get("name") or ""),
                "arguments": arguments,
                "raw_arguments": raw_arguments,
                "parse_error": parse_error,
            }
        )
    legacy = message.get("function_call")
    if not calls and isinstance(legacy, dict):
        arguments, raw_arguments, parse_error = _parse_arguments(legacy.get("arguments"))
        calls.append(
            {
                "id": f"call_{uuid.uuid4().hex[:12]}",
                "name": str(legacy.get("name") or ""),
                "arguments": arguments,
                "raw_arguments": raw_arguments,
                "parse_error": parse_error,
            }
        )
    return calls


def chat_completion(
    config: dict,
    messages: list[dict],
    tools: list[dict] | None = None,
    *,
    timeout: float = CHAT_TIMEOUT,
) -> dict:
    ensure_model_ready(config, "chat")
    endpoint = _endpoint(str(config["base_url"]), "/chat/completions")
    payload: dict[str, Any] = {"model": config["model"], "messages": messages}
    if tools:
        payload["tools"] = tools
    response = _post_json(endpoint, payload, str(config.get("api_key") or ""), timeout)
    choices = response.get("choices")
    if not isinstance(choices, list) or not choices:
        raise LLMError("模型接口返回格式异常：缺少 choices。")
    first = choices[0] if isinstance(choices[0], dict) else {}
    message = first.get("message") if isinstance(first.get("message"), dict) else {}
    content = _decode_content(message.get("content"))
    tool_calls = _normalise_tool_calls(message)
    return {
        "content": content,
        "tool_calls": tool_calls,
        "finish_reason": first.get("finish_reason"),
        "usage": response.get("usage"),
    }


def embeddings(config: dict, texts: list[str], *, timeout: float = EMBED_TIMEOUT) -> list[list[float]]:
    ensure_model_ready(config, "embedding")
    if not isinstance(texts, list) or not texts:
        raise ValueError("嵌入输入不能为空")
    if any(not isinstance(text, str) for text in texts):
        raise ValueError("嵌入输入必须是字符串列表")
    endpoint = _endpoint(str(config["base_url"]), "/embeddings")
    payload = {"model": config["model"], "input": texts}
    response = _post_json(endpoint, payload, str(config.get("api_key") or ""), timeout)
    data = response.get("data")
    if not isinstance(data, list) or not data:
        raise LLMError("嵌入接口返回格式异常：缺少 data。")
    items = [item for item in data if isinstance(item, dict)]
    if len(items) != len(data):
        raise LLMError("嵌入接口返回格式异常：data 中存在无效条目。")
    if all(isinstance(item.get("index"), int) for item in items):
        items.sort(key=lambda item: item["index"])
    if len(items) != len(texts):
        raise LLMError(f"嵌入接口返回数量不匹配：请求 {len(texts)} 条，返回 {len(items)} 条。")
    vectors: list[list[float]] = []
    dimension: int | None = None
    for position, item in enumerate(items):
        vector = item.get("embedding")
        if not isinstance(vector, list) or not vector:
            raise LLMError(f"嵌入接口返回格式异常：第 {position + 1} 条没有有效向量。")
        converted: list[float] = []
        for value in vector:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise LLMError(f"嵌入接口返回格式异常：第 {position + 1} 条向量包含非数字。")
            number = float(value)
            if not math.isfinite(number):
                raise LLMError(f"嵌入接口返回格式异常：第 {position + 1} 条向量包含非有限数值。")
            converted.append(number)
        if dimension is None:
            dimension = len(converted)
        elif len(converted) != dimension:
            raise LLMError("嵌入接口返回格式异常：各条向量维度不一致。")
        vectors.append(converted)
    return vectors


def embed_texts(config: dict, texts: list[str], *, batch_size: int = 16) -> list[list[float]]:
    results: list[list[float]] = []
    for start in range(0, len(texts), batch_size):
        batch = texts[start : start + batch_size]
        try:
            results.extend(embeddings(config, batch))
        except LLMError as exc:
            raise LLMError(
                f"生成向量失败（第 {start // batch_size + 1} 批）：{exc.message}",
                status_code=exc.status_code,
                tool_related=exc.tool_related,
                detail=exc.detail,
            ) from exc
    return results


def test_connection(config: dict) -> dict:
    ensure_model_ready(config, str(config.get("kind") or "chat"))
    kind = str(config.get("kind") or "chat")
    if kind == "chat":
        response = chat_completion(
            config,
            [{"role": "user", "content": "请只回复：OK"}],
            timeout=TEST_TIMEOUT,
        )
        answer = response["content"].strip()
        preview = answer[:80] if answer else "（模型返回了空内容）"
        return {
            "ok": True,
            "kind": kind,
            "message": f"连接成功，模型回复：{preview}",
            "model": config.get("model"),
        }
    vectors = embeddings(config, ["YC-RAG connection test"], timeout=TEST_TIMEOUT)
    return {
        "ok": True,
        "kind": kind,
        "message": f"连接成功，嵌入向量维度为 {len(vectors[0])}。",
        "model": config.get("model"),
        "dimension": len(vectors[0]),
    }
