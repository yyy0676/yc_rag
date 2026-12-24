import json
import sys


def main() -> None:
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw or "{}")
    except json.JSONDecodeError as exc:
        print(f"输入不是有效的 JSON：{exc.msg}", file=sys.stderr)
        raise SystemExit(2) from exc
    text = payload.get("input", "") if isinstance(payload, dict) else ""
    print("Echo: " + str(text))


if __name__ == "__main__":
    main()

