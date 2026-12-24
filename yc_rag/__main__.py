import argparse
import logging
import os
import runpy
import sys
import threading
import webbrowser
from pathlib import Path

from . import __version__
from .app import Application
from .errors import AppError
from .server import create_server


def default_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def report_startup_failure(message: str) -> None:
    print(f"[YC-RAG] 启动失败：{message}", file=sys.stderr)
    if getattr(sys, "frozen", False):
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, f"YC-RAG 启动失败：{message}", "YC-RAG", 0x10)
        except Exception:
            pass


def run_skill_entry(arguments: list[str]) -> int:
    if len(arguments) != 2:
        print("[YC-RAG] 用法：YC-RAG --run-skill <脚本路径>", file=sys.stderr)
        return 2
    script_path = Path(arguments[1]).resolve()
    if not script_path.is_file():
        print(f"[YC-RAG] 找不到技能脚本：{script_path}", file=sys.stderr)
        return 2
    sys.argv = [str(script_path)]
    try:
        runpy.run_path(str(script_path), run_name="__main__")
    except SystemExit as exc:
        if exc.code is None:
            return 0
        if isinstance(exc.code, int):
            return exc.code
        print(str(exc.code), file=sys.stderr)
        return 1
    return 0


def _port(value: str) -> int:
    try:
        port = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("端口必须是 0–65535 的整数") from exc
    if not 0 <= port <= 65535:
        raise argparse.ArgumentTypeError("端口必须在 0–65535 之间")
    return port


def build_parser() -> argparse.ArgumentParser:
    default_port = os.environ.get("YC_RAG_PORT", "8770")
    try:
        _port(default_port)
    except argparse.ArgumentTypeError:
        default_port = "8770"
    parser = argparse.ArgumentParser(
        prog="python -m yc_rag",
        description="YC-RAG：本地优先的知识库问答助手。",
    )
    parser.add_argument("--host", default=os.environ.get("YC_RAG_HOST", "127.0.0.1"), help="监听地址，默认 127.0.0.1")
    parser.add_argument("--port", type=_port, default=_port(default_port), help="首选端口，默认 8770；被占用时自动尝试下一个端口")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    parser.add_argument("--data-dir", default=None, help="自定义数据目录（默认：项目根目录下 data）")
    parser.add_argument("--version", action="version", version=f"YC-RAG {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments[:1] == ["--run-skill"]:
        return run_skill_entry(arguments)
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("yc_rag.http").setLevel(logging.WARNING)
    root = default_root()
    data_dir = Path(args.data_dir).expanduser().resolve() if args.data_dir else None
    try:
        app = Application(root, data_dir=data_dir)
        server = create_server(app, host=args.host, port=args.port, attempts=50)
    except AppError as exc:
        report_startup_failure(exc.message)
        return 1
    except OSError as exc:
        report_startup_failure(str(exc))
        return 1
    bound_host, bound_port = server.server_address[:2]
    display_host = "127.0.0.1" if bound_host in {"0.0.0.0", "::"} else bound_host
    url = f"http://{display_host}:{bound_port}"
    print("")
    print("  YC-RAG 本地知识助手已启动")
    print(f"  访问地址：{url}")
    if args.port not in {0, bound_port}:
        print(f"  提示：端口 {args.port} 已被占用，自动改用 {bound_port}。")
    print("  按 Ctrl+C 停止服务。")
    print("")
    sys.stdout.flush()
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("\n[YC-RAG] 正在停止…")
    finally:
        server.server_close()
        app.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
