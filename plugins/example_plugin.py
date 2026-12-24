from datetime import datetime


def register(api):
    def current_time(arguments):
        now = datetime.now().astimezone()
        offset = now.strftime("%z")
        display = f"UTC{offset[:3]}:{offset[3:]}" if len(offset) == 5 else offset
        return f"当前时间：{now.strftime('%Y-%m-%d %H:%M:%S')}（{now.tzname() or '本地时间'}，{display}）"

    api.register_tool(
        name="current_time",
        description="获取运行 YC-RAG 的这台电脑上的当前本地日期和时间。",
        parameters={
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        handler=current_time,
    )

    def on_startup(**kwargs):
        api.logger.info("example_plugin 已加载：current_time 工具可用")

    api.on("startup", on_startup)

