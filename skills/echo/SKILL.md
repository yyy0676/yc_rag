---
name: echo
description: 回显输入内容，用来验证 YC-RAG 的脚本型技能安装与执行链路。
slash: /echo
version: 1.0.0
entry: main.py
---

# Echo

这是一个可执行脚本型技能示例。脚本从 stdin 读取 JSON `{"input": "..."}`，把输入原样加上 `Echo:` 前缀后输出到 stdout。

