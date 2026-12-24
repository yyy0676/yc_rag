import json
import sys


TOOLS = [
    {
        "name": "echo",
        "description": "回显输入文本，用于验证 MCP 工具调用链路。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "要回显的文本。"}
            },
            "required": ["text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "add",
        "description": "计算两个数字的和。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "a": {"type": "number", "description": "第一个数字。"},
                "b": {"type": "number", "description": "第二个数字。"},
            },
            "required": ["a", "b"],
            "additionalProperties": False,
        },
    },
]


def send(message: dict) -> None:
    sys.stdout.buffer.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()


def send_result(request_id: object, result: dict) -> None:
    send({"jsonrpc": "2.0", "id": request_id, "result": result})


def send_error(request_id: object, code: int, message: str) -> None:
    send({"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}})


def tool_result(text: str, is_error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def execute_tool(name: str, arguments: dict) -> dict:
    if name == "echo":
        text = arguments.get("text")
        if not isinstance(text, str):
            return tool_result("参数 text 必须是字符串。", is_error=True)
        return tool_result("Echo: " + text)
    if name == "add":
        first = arguments.get("a")
        second = arguments.get("b")
        if isinstance(first, bool) or isinstance(second, bool) or not isinstance(first, (int, float)) or not isinstance(second, (int, float)):
            return tool_result("参数 a 和 b 必须是数字。", is_error=True)
        total = first + second
        return tool_result(str(int(total)) if isinstance(total, float) and total.is_integer() else str(total))
    return tool_result(f"未知工具：{name}", is_error=True)


def handle_request(message: dict) -> None:
    request_id = message.get("id")
    method = message.get("method")
    if method == "initialize":
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        send_result(
            request_id,
            {
                "protocolVersion": params.get("protocolVersion") or "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "yc-rag-example", "version": "1.0.0"},
            },
        )
        return
    if method == "notifications/initialized":
        return
    if method == "ping":
        send_result(request_id, {})
        return
    if method == "tools/list":
        send_result(request_id, {"tools": TOOLS})
        return
    if method == "tools/call":
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        name = params.get("name")
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        if not isinstance(name, str):
            send_error(request_id, -32602, "tools/call 缺少工具名称")
            return
        send_result(request_id, execute_tool(name, arguments))
        return
    if request_id is not None:
        send_error(request_id, -32601, f"不支持的方法：{method}")


def main() -> None:
    for raw_line in sys.stdin.buffer:
        line = raw_line.decode("utf-8-sig", "replace").strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            send_error(None, -32700, "无法解析 JSON")
            continue
        if isinstance(message, dict):
            handle_request(message)


if __name__ == "__main__":
    main()

