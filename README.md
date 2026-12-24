# YC-RAG · 本地知识助手 V1

把散落在 wiki、文档和网页里的资料，变成一个能对话、能引用出处、能随时扩展技能的本地工作台。

YC-RAG 是一个 **Windows 本地运行、纯 Python 标准库、无 CDN 依赖** 的 RAG 桌面式 Web 应用：浏览器里是中文可视化界面，后端是 `python -m yc_rag` 启动的本地 HTTP 服务。对话、知识库、Skills、MCP、插件各有独立页面；每份知识单独建索引，整个目录拷走即可迁移。

> 截图来自本地 mock 模型 + 演示数据，仅用于展示界面；不是真实公司资料。

| 对话 | 知识库 |
| --- | --- |
| ![对话页](docs/screenshots/chat.png) | ![知识库页](docs/screenshots/knowledge.png) |
| **Skills** | **模型设置** |
| ![Skills 页](docs/screenshots/skills.png) | ![模型设置页](docs/screenshots/models.png) |

另有 MCP 页面截图：[docs/screenshots/mcp.png](docs/screenshots/mcp.png)。

## 1. 快速开始

### 环境

- Windows 10 / 11（开发与实测环境：Windows，Python **3.14.8**；建议 Python 3.10 及以上）。
- **不需要 `pip install` 任何运行依赖**。`requirements.txt` 只写了说明，后端全部基于标准库；SQLite 使用 Python 自带的 `sqlite3`，需要其编译启用 FTS5（本机 SQLite 3.53.4 已启用，`tests/` 会验证）。
- 运行时需要能访问外网的情况只有两种：抓取你填写的网页 URL，以及调用你配置的 OpenAI 兼容模型服务。其余流程（关键词入库、关键词检索、Skills、MCP 管理、界面）都可离线使用。

### 启动

最简单：双击项目根目录的 **`YC-RAG.exe`**——已用 PyInstaller 打包好的单文件启动器（约 11 MB，内置 Python 运行时与界面资源；放在这个项目目录里运行，旁边就是 `skills/`、`plugins/` 和 `data/`，不依赖系统 Python）。首次启动需要解压几秒钟，随后自动打开浏览器界面；终端窗口保持开着，按 `Ctrl+C` 或关掉终端即可停止服务。它由本机构建、没有提交进 Git（`.gitignore` 已忽略），换台机器请按下文重新打包或直接用 `run_yc_rag.bat`。

没有 exe 或想从源码跑：双击项目根目录的 **`run_yc_rag.bat`**（或中文别名 **`启动YC_RAG.bat`**）。

- 批处理会自动找可用的 Python 3.10+，然后执行 `python -m yc_rag`。
- 找不到 Python 时会在窗口里提示安装并停住，不会一闪而过。
- 启动后自动用默认浏览器打开界面；终端按 `Ctrl+C` 停止。
- 若 `run_yc_rag.bat` 找不到 Python 但你确定装了，可在 PowerShell / CMD 里直接运行下面的命令。

手动启动：

```powershell
cd C:\Users\y\Desktop\yc_rag
python -m yc_rag
```

等价参数：

```powershell
python -m yc_rag --host 127.0.0.1 --port 8770 --no-browser
python -m yc_rag --port 9000 --data-dir D:\yc-rag-data
```

| 参数 / 环境变量 | 说明 |
| --- | --- |
| `--host` / `YC_RAG_HOST` | 监听地址，默认 `127.0.0.1` |
| `--port` / `YC_RAG_PORT` | 首选端口，默认 `8770`；**被占用时会自动尝试后面的端口**，最多连续尝试 50 个，并在终端与实际 URL 中显示最终端口 |
| `--no-browser` | 启动后不自动打开浏览器（测试 / 服务器场景） |
| `--data-dir` | 自定义数据目录；不填时是项目根目录下的 `data/` |
| `--version` | 打印版本号 |

界面地址默认是 `http://127.0.0.1:8770`。终端也会打印实际访问地址。

### 第一次使用的推荐路径

1. 打开 **模型设置**，添加一个对话模型（OpenAI 兼容：Base URL + API Key + model）并设为当前；如果暂时没有 Key，也可以先跳过。
2. 打开 **知识库** → **添加知识**，填入一个网页 URL（例如 MDN 的 Fetch API 页面）、粘贴文本，或上传 `.txt` / `.md` 文件。
3. 回到 **对话** 提问；有对话模型时会自动检索并注入参考来源，没有 API Key 时也能在知识库页面用“检索测试”验证关键词检索。
4. 需要点名能力时输入 `/`：例如 `/echo 你好`；菜单会列出已启用的 Skill。

## 2. 界面一览

全站原生 HTML / CSS / JS，不依赖 CDN、外部字体或第三方前端库，断网也能打开。侧边栏有 **对话 / 知识库 / Skills / MCP / 模型设置** 五个入口。

### 2.1 对话

- 消息气泡区分用户与助手；支持 Markdown 渲染（标题、列表、代码块、行内代码、粗体、`[文字](https://…)` 链接）。
- **Enter 发送，Shift+Enter 换行**；输入法组合输入时不会误触发送。
- 输入以 `/` 开头时，会弹出当前已启用 Skill 的补全列表：继续输入可过滤，`↑/↓` 选择，`Tab` 或 `Enter` 补全；发送未知 `/xxx` 会收到可用技能提示。
- 顶部显示当前对话模型、嵌入模型状态，以及 **知识范围** 下拉：默认检索全部启用的知识库，也可只看某一个。
- 助手回答下方显示：
  - **可点击的来源卡片**：知识库标题、章节、摘要、原文链接（带标题锚点），新窗口打开。
  - **可折叠的工具调用过程**：`<details>` 折叠，展开可看每一步的工具名、参数、返回结果与错误。
  - 警告条（例如“模型不支持工具调用，已降级”、向量模型不匹配提示）。
  - 技能徽标（例如“来自技能 /echo”）。
- 发送中显示“正在检索资料并思考…”与发送按钮忙碌状态，防止重复发送。
- **清空对话** 有确认弹窗；只清空当前浏览器的聊天记录，不删除知识库、技能或模型配置。
- 对话历史存 `localStorage`（`yc_rag_chat_v1`，最多保留最近 80 条），刷新不丢；每次请求携带最近 12 条非错误历史作为上下文。历史完全在浏览器本地，不写服务端数据库。

### 2.2 知识库

- 卡片显示标题、来源类型、启用状态、向量状态、块数、字符数、创建时间。
- **添加知识**：网页 URL、粘贴文本、上传 `.txt` / `.md` / `.markdown`。上传由浏览器本地读为文本后以 JSON 提交；V1 不内置 PDF / Word / Excel 解析。
- **检索测试**：不必配置模型，直接输入关键词或自然语言问题测试 FTS5 关键词 / 混合检索，并显示命中方式（关键词 / 语义）。
- **查看分块**：弹窗展示元数据（哈希、嵌入模型与维度、原链接等）与前 12 个文本块预览及原文锚点链接。
- **启用 / 停用**：写入该索引的 `meta.json`；停用后自动检索、知识范围下拉和 `knowledge_search` 默认范围都会跳过它。
- **导出 ZIP**：下载自包含索引包；**导入 ZIP** 支持由本应用导出的索引包，也支持只有一个顶层目录的导出包。
- **删除** 有确认弹窗；只删除 `data/knowledge/<id>/` 这一个索引目录，不会动 `data/config.json` 或其他目录。

### 2.3 Skills

- 列出每个技能的 `name / 斜杠 / 描述 / 版本 / 类型 / entry / 注册给模型的工具名`；有解析错误的目录会单独列出（可删除），不会拖垮其他技能。
- 开关可即时启用 / 停用；启用 / 停用会同步重新注册模型工具，不必重启服务。
- **查看 SKILL.md**：弹窗看正文与完整 frontmatter；**安装 ZIP**：选择 ZIP 上传；**删除**：确认后只删对应技能目录。
- 内页有可展开的“如何编写自己的 Skill？”速查说明。

### 2.4 MCP

- 显示每个服务的连接状态（已连接 / 连接失败 / 已停用）、命令与参数、已连接服务声明出的工具（远端名、注册给模型的 `mcp__…` 名、描述、参数结构）。
- 支持添加（或按同名更新）、启用 / 停用、重新连接、删除；连接失败显示可读错误并保持页面可操作，不影响应用启动。
- 空状态可“载入示例配置”；内置示例 [examples/example_mcp_server.py](examples/example_mcp_server.py) **不会默认启用**，需要你手动添加并启用。
- 页面上的环境变量只显示 `****` 和数量；真实值保存在本机 `data/config.json`。

### 2.5 模型设置

- 分“对话模型”“嵌入模型”两区，各自可添加多个，并各自设置当前模型。
- 每条显示 Base URL、打码后的 API Key（只露末 4 位）、模型名和“当前使用”标记。
- 支持 **测试连接**（卡片上或弹窗内，分别验证一次对话补全 / 一次嵌入并返回向量维度）、编辑、设为当前、删除。
- 编辑时 API Key 留空表示保持原 Key；返回给页面的 Key 永远是打码后的值。
- 还没有任何当前模型时，新保存的该类型模型会自动成为当前模型（之后不会自动改你的选择）。

## 3. 模型设置与 OpenAI 兼容协议

数据结构（`data/config.json`）：

```json
{
  "models": [
    {
      "id": "mdl_xxxxxxxxxx",
      "display_name": "DeepSeek 对话",
      "kind": "chat",
      "base_url": "https://api.deepseek.com/v1",
      "api_key": "sk-...",
      "model": "deepseek-chat",
      "created_at": "...",
      "updated_at": "..."
    }
  ],
  "active_chat_id": "mdl_xxxxxxxxxx",
  "active_embedding_id": null,
  "mcp_servers": [],
  "disabled_skills": []
}
```

- `kind` 只能是 `chat` 或 `embedding`。
- 对话：`POST {base_url}/chat/completions`，请求 `model / messages / tools`，非流式；兼容 `tool_calls`，也兼容旧的 `function_call`。工具参数若不是合法 JSON 不会崩溃，会作为工具错误回给模型并在过程里显示。
- 嵌入：`POST {base_url}/embeddings`，`input` 为字符串数组；分块 / 查询批量调用，默认每批 **16** 条。
- `base_url` 建议填写到 `/v1` 一级，例如 `https://api.deepseek.com/v1`、`https://api.openai.com/v1`；不要带查询参数或 `#`。若已经写到 `/chat/completions`，不会再重复拼接。
- 连接测试示例：对话模型会发送“请只回复：OK”；嵌入模型会嵌入一句连接测试文本并返回维度。
- **API Key 安全**：`GET /api/models`、`/api/status` 等响应中 `api_key` 只返回 `****` + 末 4 位（长度 ≤4 时只返回 `****`），并附带 `has_api_key`；原始 Key 仅落盘到本机 `data/config.json`。HTTP 错误信息中会主动把 Key 替换为 `***`。
- **没有配置对话模型 / 缺少 Key**：普通提问返回明确的 400 中文提示（HTTP 正文 `error` 字段），不会偷偷换模型；`/echo` 这类脚本型 Skill 不依赖模型仍可运行；关键词检索、知识入库照常。
- **没有可用的嵌入模型**：入库只建关键词索引，`embedding_status` 为 `none`；有嵌入配置但缺 Key、接口失败或返回非法向量时，仍会建立关键词索引并标记 `embedding_status: failed`，同时返回中文 warning，不阻塞入库。
- **工具调用失败自动降级**：当带 `tools` 的首次/后续模型调用返回工具相关错误（或 400 / 404 / 422），Agent 会去掉 `tools` 重试一次；成功则在结果中加入 warning 和 `fallback_used: true`，界面显示黄色提示。401 / 403 / 429 / 5xx / 超时不会盲目重试。
- 超时：对话 120 秒、嵌入 60 秒、连接测试 30 秒（不暴露到界面配置）。HTTP 错误、超时、TLS 失败、非 JSON 响应都会转成中文 `LLMError`，不会让服务崩溃。
- 兼容性说明：V1 走标准非流式 JSON，不依赖推理模型的 `reasoning_content` 字段；只返回思考过程而 `content` 为空的兼容端点可能表现为空回答，此时会提示“模型没有返回有效回答”。不支持 `tools` 的兼容服务会自动降级。
- 本机没有真实外部 API Key，所以 **没有声称对 DeepSeek / OpenAI 线上接口做过真实扣费调用**；协议实现与降级路径用本地 mock OpenAI HTTP 服务真实走 HTTP 测试（见“测试与验收”）。

## 4. 知识库与 RAG 核心

### 4.1 自包含索引目录

`data/knowledge/<id>/`：

| 文件 | 内容 |
| --- | --- |
| `meta.json` | 索引元数据 |
| `content.txt` | 清洗后的正文（URL 页面带 Markdown 式标题层级） |
| `chunks.jsonl` | 每行一个块：`heading`、`url`、`seq`、`text`（`seq` 从 0 连续编号） |
| `index.sqlite` | SQLite 文件；FTS5 虚表 `chunks_fts`（列 `tokens`、`heading_tokens`，`tokenize='unicode61 remove_diacritics 2'`），`rowid = seq + 1`；另有 `chunks_content` 辅助表用于 LIKE 兜底 |
| `vectors.jsonl` | 仅生成向量时存在：每行 `{"seq": n, "vector": [...]}`，向量已 L2 归一化 |

`meta.json` 示例：

```json
{
  "id": "kb-20261225-030606-54d49e",
  "format_version": 1,
  "title": "Fetch API",
  "source_type": "url",
  "url": "https://developer.mozilla.org/en-US/docs/Web/API/Fetch_API",
  "created_at": "2026-12-24T19:06:06+00:00",
  "enabled": true,
  "chunk_count": 8,
  "char_count": 2668,
  "content_hash": "sha256…",
  "embedding_model_id": null,
  "embedding_model_name": null,
  "embedding_dim": 0,
  "embedding_status": "none",
  "embedding_error": "",
  "retrieval": "keyword"
}
```

`embedding_model_id` 是模型配置的 `id`，`embedding_model_name` 是实际 `model` 字段（例如 `text-embedding-3-small`）；`embedding_dim` 是当时向量的维度。`embedding_status` 为 `none` / `ready` / `failed`。

- **总目录不依赖全局数据库**：`GET /api/knowledge` 每次请求直接扫描 `data/knowledge/*/meta.json`（忽略隐藏目录与无 `meta.json` 的目录），所以手动拷入一个完整索引目录也能出现在列表里。
- 索引 ID 形如 `kb-YYYYMMDD-HHMMSS-<6位hex>`。列表按创建时间倒序。
- 删除目标会用 `INDEX_ID_PATTERN` 与 `resolve().parent == data/knowledge` 双重校验，拒绝 `..`、路径分隔符、符号链接与解析到根外的路径。
- 开关只原子写对应目录的 `meta.json`，不改全局配置。

### 4.2 入库入口

**URL 抓取（标准库 `urllib`）**

- 仅允许 `http://` / `https://`；校验最终 URL scheme；带浏览器风格 User-Agent、`Accept-Encoding: gzip, deflate`、30 秒超时，跟随标准重定向。
- 压缩支持：`gzip`、`x-gzip`、`deflate`（含 raw deflate）；限制压缩后 12 MB、解压后 10 MB，防压缩炸弹；不支持的编码返回可读错误。
- Content-Type 仅处理 HTML / XHTML / `text/plain` / `text/markdown` 等文本页；PDF、Word 等直接拒绝并提示通过后续 Skill 处理。
- 编码：BOM → UTF-8 优先 → meta charset / HTTP charset → gb18030 → windows-1252 回退，兼容 GBK 与 Latin-1 页面。
- HTML 正文抽取（`html.parser` 构造轻量 DOM）：
  - 根节点优先级：**`article` → `main` → `body`**；同标签有多个时选正文文本量最大的一个（MDN 当前页面用 `main`）。
  - 跳过 `script / style / nav / header / footer / aside / noscript / svg / canvas / form / button / template / iframe / dialog` 等标签，以及 `hidden`、`aria-hidden=true`、噪声类名（`article-footer`、`prev-next`、`breadcrumbs`、`sidebar`、`toc`、`feedback`、`baseline-indicator` 等）。
  - 保留 `h1`–`h6` 层级、段落、有序 / 无序列表（嵌套缩进）、`pre` 代码（保留缩进和换行）、表格行（单元格以 ` | ` 连接）、`dl/dt/dd` 文本；实体自动反转义。
  - 标题的 `id` 会记录为 chunk 锚点；MDN 形如 `<h2 id="concepts_and_usage">` 的标题会产出 `…#concepts_and_usage` 的出处 URL。父标题无 id 时继承最近的带 id 祖先锚点。
  - 标题中的锚点链接文本照常保留（MDN 把标题文字放在 `<a class="heading-anchor">` 里）。
- 正文为空（登录墙、纯 JS 渲染等）给出可读错误，不入库空索引。

**粘贴文本 / txt·md 文件**

- 文件限制 `.txt / .md / .markdown`；后端也做扩展名校验（绕过前端上传 `.pdf` 会被拒绝）。
- 识别 Markdown 的 `#`–`######` 标题（生成 heading 路径）、围栏代码块、列表行、段落；没有标题的纯文本按段落切分，并把文档标题作为根 heading。
- `content.txt` 保留规范化后的原文（统一 LF、去 NUL、去首尾空行并补一个换行）；`char_count` 与 `content_hash`（SHA-256）均基于这份文本。

### 4.3 分块

- 按标题层级建 section：heading 栈在进入同级/更高级标题时弹出，chunk 的 `heading` 形如 `Fetch API > Concepts and usage > Deferred Fetch`。
- 块长参数（[yc_rag/chunker.py](yc_rag/chunker.py)）：`MAX_CHUNK_CHARS=900`、单个语义单元上限 `360`、重叠上限 `140`。
- 长段落优先在句末（`。！？；.!?;` 后）切分；句子过长时优先在空白 / 中文逗号顿号等处断，不拦腰截断常见英文单词与中文句子；代码 / 表格优先按行切分。
- 打包规则：同一 section 的单元贪心装到不超过 900 字符；开始新块时带入上一块末尾至多 140 字符的重叠（优先落在句子 / 空白边界）。**不会跨 section 重叠**；只有标题没有正文的 section 不产生 chunk。
- 长 section 的中间块通常约 700–900 字符，首尾块与短 section 可以更短；不会为了凑长度跨章节拼凑。
- 纯文本无标题时，`prepare_blocks` 会把标题补成根 heading，使所有 chunk 至少有一个可读 `heading`。

### 4.4 中文 / 英文检索

- 自研 tokenizer（[yc_rag/tokenizer.py](yc_rag/tokenizer.py)）：
  - 先 NFKC 规范化 + casefold；
  - 建索引时，每个连续 CJK 段生成 **全部 unigram + 相邻 bigram**（例如“缓存” → 缓、存、缓存；“怎么用” → 怎、么、用、怎么、么用）；
  - 拉丁 / 数字 / 下划线连续串按词小写，并做轻量复数词干化（`times → time`、`properties → property`、`browsers → browser`）；标点全部当分隔符。
- 建索引时把 token 用空格连接写入 FTS5（unicode61 只负责按空格识别 token），因此中文 unigram/bigram 与英文单词都能被 FTS5 正常匹配。
- 查询用独立的 `query_tokens` 生成内容词项：去掉英文疑问词 / 虚词（`what / does / the / of / is …`）和中文常用虚词 / 问法 bigram（`的 / 怎么 / 哪些 / 如何 / 请问 …`），英文同样词干化，CJK 取内容 bigram（单字查询保留单字），去重保序后构造带引号的 `"token" OR "token" …` MATCH 表达式；`bm25(chunks_fts, 3.0, 2.0)` 取候选（文本 token 权重 3.0，heading token 权重 2.0）。若过滤后没有词项（例如整句都是虚词），回退到原始分词结果。
- **LIKE 兜底**：当某个索引的 FTS 查询无结果时，使用 `chunks_content` 上的 `LIKE '%term%' ESCAPE '\'` 逐词匹配（中文查询词走 bigram；`% _ \` 转义），按命中次数排序。
- **轻量相关性重排**（在 BM25 候选上追加启发式加分，不替代 BM25）：
  - 先按索引内最大 BM25 把原始分归一到 0–1（×6），消除不同索引文档数、词频差异导致的分数不可比，以及“查询词在每块都出现时 FTS5 idf 接近 0”导致的排序失准；
  - 再加上**正文覆盖率**（只看 chunk 正文、不含标题，+8×覆盖率）和词频项 `min(2.5, ln(1+Σmin(10, 词频)))`；
  - 只有正文确实命中的块才参与索引标题加分：标题精度（查询内容词覆盖标题词的比例，+8×精度）、完整标题短语命中（+4，标题与查询完全同名再 +8）、否则标题词覆盖（+1×覆盖率）；查询短语原样出现在正文再加 1.5。
  - 这样“What does the Fetch API provide?”会先命中 Fetch API 首页正文，而不会因为长文档里 BM25 数值更大就把 Using Fetch 的次要段落排到第一；列表也不会被同一个索引里的无关章节刷屏。
- **向量检索**：有可用当前嵌入模型时，查询向量归一化后与该索引中所有 chunk 向量算余弦相似度（纯 Python），取候选；索引的 `embedding_model_id`、`embedding_model_name` 与当前嵌入配置不一致，或查询维度与 `embedding_dim` 不一致时，**该索引跳过余弦、只走关键词**，并在结果 `warnings` 里说明原因（不会拿不同维度或不同模型的向量硬算）。
- 未激活嵌入模型但存在带向量的索引时，同样只走关键词并提示；全是没有向量的索引时不产生多余警告。
- **混合融合**：每个启用的 / 选中的索引先各自得到 BM25 候选列表与余弦候选列表；关键词按重排后的分数、语义按余弦分数各自统一排序成 **全局关键词榜** 与 **全局语义榜**，再用 RRF（`k=60`，`1/(60+rank)` 累加）融合，取 `top_k`。同一个 chunk 同时在两榜时 `matched_by` 为 `["keyword","semantic"]`，否则为对应单一项。相同分数用全局榜里的最佳名次、索引顺序、seq 稳定排序。
- 返回字段：`chunk_id`（`<index_id>:<seq>`）、`index_id`、`index_title`、`url`、`heading`、`text`、`score`（RRF 分数）、`matched_by`。额外带 `seq`、`warnings`、`semantic_used`、`candidate_indexes`。
- 范围语义：`index_ids` 省略（`null`）= 全部启用索引；显式列表 = 只在其中且启用的索引里查；空列表 = 不检索。指定了不存在 / 已停用的 id 时会出现在 `warnings`。
- `top_k` API 限制 1–20；Agent 工具 `knowledge_search` 限制 1–12（默认 6），自动检索取 8。
- 单索引候选上限为 `max(20, min(60, top_k*4))`；索引间 `embedding_status=failed` 的索引仍正常参与关键词检索。

### 4.5 Agent：自动检索、工具循环与出处

- **普通提问**：
  1. 校验当前对话模型（未配置 / 缺 Key 抛中文 `ChatError`，HTTP 400）。
  2. 如果存在启用索引且选了范围，先用用户原问题做一次混合检索（top 8），把结果格式化为资料块注入 system prompt（含标题、章节、带锚点链接、正文、资料编号）。
  3. 把工具注册表中全部工具交给模型：`knowledge_search`、`current_time`（插件）、`skill_*`、`mcp__*`。
  4. 非流式多轮循环：最多 6 轮工具调用 + 最多 2 轮无工具收尾（总计最多 8 次模型调用）；每轮可并行返回多个工具调用，按顺序执行，结果以 OpenAI `tool` 消息回填，未知工具、参数错误、超时和异常都包装为可读文本回给模型，不崩请求。
  5. 工具调用失败（工具相关错误或 400/404/422）时，下一轮自动移除 `tools` 重试并记录 warning；仍失败则返回 400 中文错误。
  6. 返回 `answer / sources / tool_calls / warnings / skill / model / fallback_used`。
- System prompt 明确要求：用中文回答、优先依据资料、使用资料时以 Markdown 链接标出处、资料不足就直说、不编造；没有自动搜索结果时也会告知模型“资料不足可以先用 knowledge_search 再查”。
- **sources 去重**：自动检索结果与模型调用 `knowledge_search` 拿到的结果都进入前端 sources；按 `chunk_id` 去重，每项含 `chunk_id / index_id / index_title / url / heading / snippet`（摘要取正文前 220 字符）。即使模型未在答案里引用，检索到的高相关来源仍会列出；答案中的链接由模型按系统规则生成。
- 请求里的 `history` 仅接受 `role=user|assistant` 的非空文本，忽略其他角色与非字符串内容，取最后 12 条；单条消息最长 20,000 字符；`history` 不是列表会返回 400。
- **`/技能名 输入`**：
  - 以空白切出第一个 token 作为技能 slash，其余为输入；只匹配已启用技能。未知 slash 返回可用技能列表；缺少输入 / 已停用均有中文提示。
  - 脚本型直接以子进程执行，结果直接作为助手回答并带 `skill` 元信息与一条工具过程；不调用模型（没有模型也能用）。
  - 提示词型要求当前对话模型可用，把 SKILL.md 正文放进 system 指令、用户输入作为 user 消息，不带知识库自动检索、不带 tools；输出为助手回答并带技能徽标。
- 模型自主调用 Skill 时，脚本型工具执行逻辑同 `/slash`（返回 stdout）；提示词型工具返回 SKILL.md 正文作为工具结果，由模型继续处理（见 `test_model_can_call_entry_skill_prompt_skill_and_plugin_tools`）。
- 自动检索调用本身若抛异常，会记录 warning 并继续无上下文回答，不会让整个对话失败；单个索引损坏时跳过该索引并带 warning。

## 5. 真实 MDN 实测（2026-12-25）

**环境**：Windows，Python 3.14.8，SQLite 3.53.4，真实外网；没有配置任何模型 / API Key（`embedding_status=none`，纯关键词路径）。

**方式**：真实运行 `python -m yc_rag --no-browser --port <临时端口> --data-dir .test-tmp/acceptance-final`，通过 HTTP API 依次 `POST /api/knowledge` 抓取以下 MDN 英文页面，再 `POST /api/search`。实测日志见下方数据；每次抓取加建索引约 0.3–0.4 秒（网络波动会有差异）。

| URL | 解析标题 | `char_count` | `chunk_count` | 嵌入状态 |
| --- | --- | ---: | ---: | --- |
| `https://developer.mozilla.org/en-US/docs/Web/API/Fetch_API` | Fetch API | 2,668 | 8 | none（仅关键词） |
| `https://developer.mozilla.org/en-US/docs/Web/API/Request/cache` | Request: cache property | 5,301 | 10 | none（仅关键词） |
| `https://developer.mozilla.org/en-US/docs/Web/API/Fetch_API/Using_Fetch` | Using the Fetch API | 26,216 | 43 | none（仅关键词） |

合计 3 个独立索引、61 个块。Fetch API 的 `content.txt` 开头为：

```text
# Fetch API

The Fetch API provides an interface for fetching resources (including across the network). It is a more powerful and flexible replacement for XMLHttpRequest.

## Concepts and usage
...
```

已检查 `Skip to main content`、`In this article`、`Help improve MDN`、`Report a problem`、导航与页脚噪声均未进入正文；抓取 `Request: cache property` 时 MDN 的 Baseline 状态横幅也被过滤。

检索实测（`POST /api/search`，`top_k=5`，全部 `matched_by=["keyword"]`，`warnings=[]`，`semantic_used=false`）：

| 查询 | 前三名（索引 → 章节） |
| --- | --- |
| `Fetch API` | Fetch API → `Fetch API > Concepts and usage`（两块）；Fetch API → `Fetch API` |
| `cache` | Request: cache property → `… > Value`；Request: cache property → `… > Examples`；Request: cache property → `… > Value` |
| `browser cache` | Request: cache property → `… > Value`（前三均为该章节的不同块） |
| `cache busting` | Request: cache property → `… > Examples`；Using the Fetch API → `… > Locked and disturbed streams`；Using the Fetch API → 同上 |
| `streaming response` | Using the Fetch API → `… > Streaming the response body`；Using the Fetch API → `… > Streaming the request body`；Using the Fetch API → `… > Setting a body` |

结果 URL 均带对应标题锚点，例如 `…/Request/cache#value`、`…/Using_Fetch#streaming_the_response_body`。同一套实测也由联网测试 [tests/test_live_mdn.py](tests/test_live_mdn.py) 覆盖（默认跳过，设置 `YC_RAG_LIVE_TESTS=1` 后实际运行并通过；该测试抓 Fetch API 与 Request/cache 两页）。

**嵌入路径的真实性**：本机没有可用 API Key，因此没有对真实外部嵌入服务发起调用。混合检索、16 条分批、向量归一化、余弦排序、索引模型 / 维度不匹配时回退关键词以及导出导入保留向量，均在测试里通过本地 mock OpenAI HTTP 服务真实走 `/embeddings` HTTP 路径验证；请把它当作“协议与逻辑已验证”，而不是“某厂商线上模型已验证”。

## 6. Skills 框架

### 6.1 目录与 frontmatter

```
skills/
  <目录名>/
    SKILL.md
    main.py            # 可选，entry 指向的 .py
```

`SKILL.md` 以 `---` 开头和结束的 YAML-ish frontmatter，支持单行 `key: value`、单双引号（双引号支持 JSON 字符串转义）：

```markdown
---
name: echo
description: 回显输入内容，用来验证 YC-RAG 的脚本型技能安装与执行链路。
slash: /echo
version: 1.0.0
entry: main.py
---

# Echo
这里写脚本说明，或提示词型技能的完整指令正文。
```

- 必填：`name`、`description`；`version` 默认 `1.0.0`；`slash` 默认 `/<目录名>`（自动补前导 `/`，不得含空白）；`entry` 可选。
- `entry` 必须是技能目录内的相对路径、`.py` 后缀、实际存在；拒绝绝对路径、`..` 与解析后跑出目录的路径。
- 无 `entry` 时为 **提示词型**，`SKILL.md` 正文必须非空；有 `entry` 时为 **脚本型**。
- 仓库内置：
  - [skills/echo/SKILL.md](skills/echo/SKILL.md) + [skills/echo/main.py](skills/echo/main.py)：脚本型，stdin JSON → stdout `Echo: …`。
  - [skills/meeting_notes/SKILL.md](skills/meeting_notes/SKILL.md)：提示词型，把会议记录整理成结构化纪要。
- 启用状态存在 `data/config.json` 的 `disabled_skills`（不是改 SKILL.md）；默认启用。目录重名 slash 的后来者会在列表 `errors` 中报出并跳过。

### 6.2 脚本执行契约

- 用 `sys.executable` 执行 `[python, <entry 绝对路径>]`，**不经过 shell**。
- 子进程工作目录（cwd）是 **技能根目录**（即使 `entry` 在 `scripts/main.py` 也是如此）。
- 通过 **stdin** 传入 UTF-8 JSON：`{"input": "<用户输入>"}`。
- 读取 **stdout**（UTF-8）作为技能输出；成功且有输出时直接作为助手回答，或作为模型工具结果。
- 非零退出码：捕获 stderr（截断 1500 字符）并返回“技能 /xxx 执行失败（退出码 N）：…”。
- 超时：默认 **60 秒**，可用环境变量 `YC_RAG_SKILL_TIMEOUT` 调整（代码允许 0.1–600 秒）；超时返回“执行超时”。
- 成功但 stdout 为空返回“技能运行完成，但没有输出。”；输出最多保留 100,000 字符。
- 子进程环境设置 `PYTHONIOENCODING=utf-8`、`PYTHONUTF8=1`，并附加只读的环境提示 `YC_RAG_ROOT`（项目根目录）、`YC_RAG_SKILL_DIR`（技能根目录）；不会把模型 API Key 注入技能进程环境。
- 超时只保证结束直接子进程；不提供沙箱 / 权限隔离（本地技能是你信任的代码，按当前用户权限运行）。

最小 `main.py` 示例（即内置 echo）：

```python
import json
import sys

payload = json.loads(sys.stdin.read() or "{}")
print("Echo: " + str(payload.get("input", "")))
```

### 6.3 调用方式与工具名

- 对话点名：`/echo 你好`；UI 中技能徽标标注“来自技能 /echo”。
- 模型工具：每个已启用技能注册为 `skill_<name>`（`<name>` 是技能目录名）。名字做 ASCII 合法化：小写字母、数字、下划线；含非法字符 / 中文 / 过长时截断并追加 `_<8位哈希>`，总长 ≤64，不同原名不因清洗而撞名。例如 `my-skill` → `skill_my_skill_<hash>`，`echo` → `skill_echo`。
- 工具参数 schema 固定为 `{"type":"object","properties":{"input":{"type":"string"}},"required":["input"]}`；`input` 必须是非空字符串。
- 提示词型工具被模型调用时返回 SKILL.md 正文（不含 frontmatter）；脚本型返回标准输出。
- 安装 ZIP：根目录含 `SKILL.md`，或**唯一顶层目录**中含 `SKILL.md` 且所有条目都在该目录下。目录名取顶层目录名；根级 ZIP 取 frontmatter `name`（不可用作 Windows 目录名时自动 slug / 哈希）。安装后默认启用并立即注册工具。
- ZIP 安全：拒绝绝对路径、盘符、`..`、NUL、加密、符号链接、解压后超过 20 MB 或 200 个文件；解压到技能目录内 `.install-<uuid>` 临时目录，校验 frontmatter / entry 后再原子改名；同名目录或 slash 冲突返回 409；失败会清理临时目录。
- 安装后模型工具即时热更新；手动在磁盘上新增目录或修改 SKILL.md 后，需要重启服务才能把新工具注册进工具表（`/slash` 与列表读取每次都会重新扫描）。

> 以后登录公司 wiki、解析 PDF / Word / Excel：写一个脚本型 Skill 即可，在 `main.py` 中用你选的库 / 内部 SDK 完成登录与解析，stdin 读 `{"input": ...}`，stdout 输出文本。V1 本身不包含也不调用任何真实公司系统或登录流程。

## 7. MCP 客户端与管理

### 7.1 配置示例

`data/config.json` 里的 `mcp_servers`（或直接通过 MCP 页面添加）：

```json
{
  "mcp_servers": [
    {
      "name": "demo",
      "command": "python",
      "args": ["examples/example_mcp_server.py"],
      "env": {},
      "enabled": true
    }
  ]
}
```

- MCP 子进程的 cwd 是 **项目根目录**，因此示例中的相对路径可直接使用；`command` 按系统 PATH 查找（也可填绝对路径，例如 `sys.executable` 对应的 `python.exe`）。
- 内置 [examples/example_mcp_server.py](examples/example_mcp_server.py) 是纯标准库极简 stdio server，提供 `echo(text)` 和 `add(a, b)` 两个工具；**不会默认启用**。
- 在 MCP 页面最快试用：**添加服务 → 载入示例配置 → 保存并连接**。成功后卡片会显示两个工具：`mcp__demo__echo`、`mcp__demo__add`；把开关关掉会立刻注销工具。

### 7.2 协议实现

- 标准 MCP stdio JSON-RPC 2.0：**逐行 JSON**（严格 UTF-8，单行一条消息）。
- 连接顺序：`initialize`（`protocolVersion: "2024-11-05"`、`capabilities: {}`、`clientInfo: {"name":"yc-rag","version":"1.0.0"}`）→ 收到 result → 发 `notifications/initialized` → `tools/list`（支持 `nextCursor` 分页，最多 50 页并防重复游标）。
- 工具调用：`tools/call`，`name` 为远端原名，`arguments` 为对象；返回结果合并 `content[].type=="text"` 的文本（也处理 image / resource / resource_link 占位与 `structuredContent`）。`isError: true` 会抛出可读的 `MCPError`。
- 进程管理：`subprocess.Popen` 启动；独立线程读 stdout、独立线程持续排空 stderr（保留最后若干行）；stdin 写锁；`_pending` id 匹配支持数字 / 数字字符串；超时 10 秒（initialize / tools list）与 60 秒（工具调用）；JSON-RPC error 转中文；服务端发来的不支持的请求回复 `-32601`；退出 / 关闭时唤醒等待者、terminate 后必要时 kill、关闭管道、join 线程。读取 stderr 不会阻塞主协议，测试用 2500 行 stderr 噪声验证过。
- 状态：`connected / error / disabled`；错误包含启动失败原因、超时 method、stderr 末尾或协议异常输出。连接失败只进入错误状态，应用继续工作。
- 启动时尝试连接所有 `enabled` 服务器；启停 / 重新连接会同步工具注册表。进程意外退出时，下一次列表刷新会标记 error 并移除工具。
- 注册名：`mcp__<server>__<tool>`；只保留合法 ASCII 字符，非法字符清洗、过长截断并哈希，总长 ≤64；`inputSchema` 必须是 `type=="object"` 且 properties 合法，否则回退 `{"type":"object","properties":{}}`；描述取 MCP 的 `description`。
- 环境变量：合并当前进程环境 + 服务 `env`；`GET /api/mcp` 仅返回值全为 `****` 的 `env` 与 `env_count`；真实值只在 `data/config.json`。同名更新会整体替换 `env`。
- V1 只实现 `tools` 能力；不实现 `resources`、`prompts`、`roots`、`sampling`、服务端主动请求、`listChanged` 订阅。

## 8. 插件与稳定小内核

### 8.1 架构

```text
浏览器（原生 HTML / CSS / JS；localStorage 存对话与知识范围）
        │  HTTP JSON / 静态资源
        ▼
yc_rag/server.py   ThreadingHTTPServer，路由、静态文件、安全头、错误映射
        ▼
yc_rag/app.py      Application：装配 ConfigStore / ModelService / KnowledgeBase /
                   SkillManager / MCPManager / PluginLoader / Agent，管理启动与关闭
   ├── models.py + config.py + llm.py
   │      模型配置打码 / CRUD / 激活 / 连接测试 → OpenAI 兼容 /chat/completions、/embeddings
   ├── knowledge.py
   │      ingest.py（urllib / HTML 抽取）→ chunker.py → index.sqlite（FTS5 + LIKE 表）
   │      tokenizer.py + retrieval.py（归一化 / 余弦 / RRF）
   │      → data/knowledge/<id>/{meta.json,content.txt,chunks.jsonl,index.sqlite,vectors.jsonl}
   ├── skills.py → skills/<id>/SKILL.md + 可选 .py 子进程
   ├── mcp_client.py → MCPClient（stdio JSON-RPC）+ MCPManager → 子进程工具
   ├── plugins_kernel.py → EventBus + ToolRegistry + PluginLoader ← plugins/*.py
   └── agent.py → 自动混合检索 + 系统提示 + 工具循环 + tools 降级 + 来源收集
```

核心工具（`knowledge_search`）、Skills、MCP、插件注册的工具全部进入同一个 `ToolRegistry`，Agent 每次从 `registry.openai_tools()` 取工具定义；每个工具带 `source`（`core` / `skill` / `mcp` / `plugin:<name>`）用于刷新时按来源整体注销再重建。

### 8.2 事件总线

`EventBus.on(event, callback)` 注册；`emit(event, **payload)` 按注册顺序同步调用。回调抛异常会被记录但不影响其他回调与主流程；`off(event, callback)` 可移除。Agent / 应用发出的关键事件：

| 事件 | 触发点 | 关键字参数 |
| --- | --- | --- |
| `startup` | 插件加载、Skill 工具注册、MCP 连接尝试完成后 | 无 |
| `message_received` | 收到一条对话消息（含 slash）后、任何模型/技能调用前 | `message` |
| `before_model_call` | 每次模型调用前（含 tools 失败后的无 tools 重试前） | `messages`, `tools`, `model`, `round` |
| `after_model_call` | 每次成功模型响应后 | `messages`, `tools`, `model`, `response`, `round` |
| `tool_called` | 每次执行工具后（包括 `/slash` 脚本与失败） | `name`, `arguments`, `result`, `error`, `round` |

`messages` 是 Agent 正在使用的消息列表，插件可就地修改（例如追加 system 提醒）；回调返回值被忽略。事件处理失败只记录日志。缺少的 payload 字段不会抛给调用方。

### 8.3 插件 API

`plugins/*.py` 按文件名排序扫描（跳过 `_` 开头的文件）；导入模块并调用其 `register(api)`。`api` 提供：

- `api.register_tool(name, description, parameters, handler)`：注册工具；`handler(arguments: dict)` 返回 str / dict / list / None；抛异常会变成 Agent 可读的工具错误。名字必须匹配 `^[A-Za-z0-9_]{1,64}$`。插件工具来源为 `plugin:<插件文件名>`。
- `api.on(event, callback)`：订阅事件。
- `api.logger`：以 `yc_rag.plugin.<name>` 命名的 `logging.Logger`。
- `api.root`：项目根目录 `Path`；`api.plugin_name`、`api.source` 也可用。
- 导入失败、缺少 `register(api)`、注册重名工具等都会把该插件记入 `Application.plugins.errors`，并回滚该插件已注册的工具；其他插件继续加载。核心工具不能被插件覆盖。

示例插件 [plugins/example_plugin.py](plugins/example_plugin.py)：

```python
from datetime import datetime


def register(api):
    def current_time(arguments):
        now = datetime.now().astimezone()
        return f"当前时间：{now.strftime('%Y-%m-%d %H:%M:%S')}（{now.tzname() or '本地时间'}）"

    api.register_tool(
        name="current_time",
        description="获取运行 YC-RAG 的这台电脑上的当前本地日期和时间。",
        parameters={"type": "object", "properties": {}, "additionalProperties": False},
        handler=current_time,
    )

    api.on("startup", lambda **kwargs: api.logger.info("example_plugin 已加载"))
```

`current_time` 默认随示例插件加载，轻量无害，模型可以正常选择是否调用；它不影响未配置模型时的关键词检索与脚本技能。新增 / 修改插件后需要重启服务（V1 不做插件热重载）；插件日志与错误可在 `/api/status` 的 `plugin_errors` 和终端日志里看到。

## 9. HTTP API 摘要

所有 API 返回 UTF-8 JSON（导出 ZIP 与静态资源除外）；出错返回 `{"error":"中文错误信息"}`，常见状态码 400 / 404 / 409 / 413 / 500 / 502。默认只监听 `127.0.0.1`。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health`、`/api/status`、`/api/tools` | 健康检查（版本）、总体状态（不含明文 Key）、工具注册表及来源 |
| GET / POST | `/api/models` | 列表（打码）/ 新建或按 `id` 更新模型；字段 `display_name, kind, base_url, api_key, model` |
| POST | `/api/models/test`、`/api/models/{id}/test` | 测试连接；可传 `id` 或未保存的连接字段；成功 `{ok:true, message, dimension?}`，连接失败 HTTP 200 `{ok:false,error}` |
| POST / DELETE | `/api/models/{id}/activate`、`/api/models/{id}` | 设为当前模型 / 删除配置 |
| GET / POST | `/api/knowledge` | 列出全部索引 meta / 入库（见下） |
| GET / PATCH / DELETE | `/api/knowledge/{id}` | 详情（`?preview=N`，0–50，默认 10）/ `{enabled: bool}` / 删除目录 |
| GET | `/api/knowledge/{id}/export` | 下载 `application/zip` 自包含索引包 |
| POST | `/api/knowledge/import` | 导入 ZIP；支持 multipart `file`、`application/zip` 原始体、JSON `{ "zip_base64": "..." }`（也接受 `content_base64`） |
| POST | `/api/search`（别名 `/api/knowledge/search`） | `{query, index_ids?, top_k?}` 混合检索，返回 `results/count/warnings/semantic_used` |
| GET / POST | `/api/skills` | 列表（含 `errors`，不含正文）/ 安装 ZIP（同 import 的三种上传方式） |
| GET / PATCH / DELETE | `/api/skills/{id}` | 详情（含 `body`、`content`）/ `{enabled: bool}` / 删除技能目录 |
| POST | `/api/skills/install`（也可 POST `/api/skills`） | 安装 ZIP；成功后同步工具表 |
| GET / POST | `/api/mcp` | 状态列表（工具、错误、环境变量打码）/ 新增或同名更新并尝试连接 |
| PATCH / DELETE | `/api/mcp/{name}` | `{enabled: bool}`（切换时尝试连接 / 关闭）/ 删除并关闭进程 |
| POST | `/api/mcp/{name}/reconnect` | 重新连接已启用服务（已停用返回 409） |
| POST | `/api/chat` | `{message, history?, index_ids?}`；返回 `answer, sources, tool_calls, warnings, skill, model, fallback_used` |

`POST /api/knowledge` 的 `source_type`（兼容字段 `type`）：

```json
{"source_type": "url", "url": "https://developer.mozilla.org/en-US/docs/Web/API/Fetch_API", "title": "可选标题"}
```

```json
{"source_type": "text", "title": "新人手册", "text": "# 新人手册\n\n正文…"}
```

```json
{"source_type": "file", "filename": "guide.md", "content": "# 指南\n\n正文…"}
```

模型 / 技能 / 知识库的新建成功状态码：知识入库与 ZIP 导入为 201，其余成功为 200。`POST /api/chat` 在未配置对话模型、未知 Skill、缺少输入等用户可修正情况下返回 400 和可读 `error`；脚本技能失败同样返回 400（错误文本含退出码 / 超时）；知识库或脚本不存在的 id 返回 404。

安全响应头：`X-Content-Type-Options: nosniff`、`Referrer-Policy: no-referrer`、`X-Frame-Options: DENY`；首页带 CSP（仅允许同源脚本 / 样式与 data 图片，禁止内联脚本、object、frame）。静态资源通过固定白名单提供，没有任意路径读取。

## 10. 测试与验收

### 10.1 运行

在项目根目录：

```powershell
python -m unittest discover -s tests -v
```

本次交付前最终运行结果（Python 3.14.8，PowerShell 中执行；没有第三方测试依赖）：

```text
Ran 113 tests in ~25s
OK (skipped=1)
```

唯一的跳过项是联网 MDN 测试，默认不访问外网。设置环境变量后可单独运行它：

```powershell
$env:YC_RAG_LIVE_TESTS = "1"
python -m unittest discover -s tests -p "test_live_mdn.py" -v
```

本次实际结果：`Ran 1 test … OK`（抓取 Fetch API 与 Request/cache，通过上述 8 + 10 块与关键词相关性命中检查；完整三页数据见上面的 HTTP 实测）。

> 测试临时工作区创建在项目内 `.test-tmp/`（已 `.gitignore`），测试结束由 `unittest` 清理；测试不写系统临时目录或项目外路径。运行真实联网测试会访问 MDN，可能需要代理 / 外网权限。

### 10.2 覆盖范围

- `test_tokenizer.py`：CJK unigram / bigram、英文小写 / 词干化 / 标点切分、全角混合、查询停用词过滤、去重与 FTS 表达式。
- `test_ranking_quality.py`：英文自然语言问句优先命中同名文档正文、查询词在每块都出现时仍按正文相关性排序、停用词不会把无关文档顶到第一。
- `test_entry.py`：`--run-skill` 入口在正常 Python 进程下执行脚本型 Skill（stdin JSON → stdout），缺失脚本时返回 2；这是打包 exe 后脚本型 Skill 能正常工作的关键路径。
- `test_chunker.py`：标题层级与返回父级、锚点 URL、长节块大小与重叠、无标题纯文本、代码 / 列表保留、空 section 不产出。
- `test_ingest.py`：HTML 正文优先级（article > main > body）、噪声过滤、标题 / 锚点、列表 / 代码 / 表格；本地 HTTP 的 gzip HTML、重定向、纯文本、windows-1252 fallback、PDF 拒绝、坏 gzip、404；文本 / 文件校验；索引目录文件与 meta；导出导入往返、前缀 ZIP、ZIP slip / 坏包拒绝、向量保留；本地 mock 的混合检索。
- `test_retrieval.py`：RRF、余弦 / 归一化、中文 / 英文关键词、跨索引融合、LIKE 兜底、停用 / 范围过滤；语义-only 余弦排序、关键词 + 语义双命中、模型不匹配只走关键词且不调用嵌入、维度不一致 warning、16 条分批、归一化向量文件。
- `test_llm.py`：mock HTTP 的对话 / 工具调用解析、坏工具参数、HTTP 错误、非 JSON、超时、API Key 脱敏、嵌入批量、维度校验、连接测试、旧 `function_call` 兼容、缺配置 / 缺 Key 报错。
- `test_skills.py`：frontmatter 解析、默认 slash、无效技能隔离、重复 slash、stdin / stdout 契约、技能根 cwd、错误 / 超时 / 空输出、启停持久化、删除范围；ZIP 安装、ZIP slip / 绝对路径 / 符号链接 / 缺 entry 拒绝、slash / 同名冲突、根级 ZIP。
- `test_mcp.py`：真实子进程示例 server 的 `initialize + tools/list + tools/call`；缺命令、静默超时、JSON-RPC error、stderr 排空 + 环境变量传递；Manager 的连接 / 启停 / 调用 / 重连 / 删除 / 环境变量打码；启动时连接已启用服务；无效 inputSchema 回退；名称 / 配置校验。
- `test_agent.py`：缺模型提示、自动检索上下文注入、`knowledge_search` 工具循环与 sources 去重、history 过滤转发、tools 失败自动降级、无索引调用规则、`/echo` 不依赖模型、提示词 Skill system 注入、slash 错误、模型调 entry / prompt / 插件工具、索引范围限制、工具参数错误。
- `test_kernel_plugins.py`：事件顺序与异常隔离、工具注册 / Schema / 结果规范化 / 重名与非法名、示例插件、坏插件隔离与工具回滚、禁止覆盖核心工具。
- `test_http_api.py`：真实 `ThreadingHTTPServer` 上的静态页 / 安全头、模型 CRUD / 掩码 / 更新留空 / 测试连接 / 激活 / 删除；知识 URL / 文本 / 文件入库、检索、启停、详情、导出、JSON base64 导入、删除与路径穿越；Skills multipart 安装、JSON base64 安装、ZIP slip、启停 / 工具即时更新 / 删除；MCP 启停 / 重连 / 失败状态 / 删除；对话 API 工具循环 / sources / history；坏 JSON 与错误 ZIP。
- `test_live_mdn.py`：默认跳过；开启环境变量后真实联网验证。

另外做过一次 **浏览器端到端交互验证**（临时 Chrome CDP 脚本，不随仓库交付）：桌面 1440×1000 下加载页面，真实点击 / 输入并断言，以下全部通过且浏览器控制台没有未捕获异常 / error 日志：发送普通问题并显示工具折叠过程 + 2 张来源卡、刷新后历史恢复、`/` 菜单过滤与补全 `/echo`、Enter 执行脚本技能、清空确认、知识库检索测试、通过弹窗新增文本索引并删除、模型连接测试、模型弹窗字段、Skill 启停与详情弹窗、MCP 示例服务启用连接（发现 2 个工具）再停用。页面截图保存在 [docs/screenshots/](docs/screenshots/)。

### 10.3 本次真实启动验收摘要

- 启动：`python -m yc_rag --no-browser --port <临时端口> --data-dir .test-tmp/acceptance-final`；`GET /api/health` 200。
- 入库：3 个真实 MDN 页面均 201；合计 61 块（见第 5 节）。`GET /api/knowledge` 返回 3 条；`GET /api/knowledge/<id>?preview=2` 返回 2 个预览块。
- 检索：`Fetch API`、`cache`、`browser cache`、`cache busting`、`streaming response` 均返回 5 条相关结果，`warnings=[]`；URL 带章节锚点。`GET /api/tools` 显示 `knowledge_search`、`current_time`、`skill_echo`、`skill_meeting_notes`。
- 导出：Fetch API 索引导出 ZIP 成功（约 7 KB）；测试中同一路径导出再导入已由 `test_http_api.py` 与 `test_ingest.py` 验证。
- 端口占用时自动递增到下一个端口：已单独实测（占住端口 P 后第二个实例绑定 P+1）。

### 10.4 重新打包单文件 exe（可选）

`YC-RAG.exe` 是用 PyInstaller 在本机打的单文件包，不提交到 Git。换机器或改了 `yc_rag/` 后可这样重打：

```powershell
cd C:\Users\y\Desktop\yc_rag
python -m pip install pyinstaller
python -m PyInstaller --onefile --name YC-RAG --paths . --add-data "yc_rag\web;yc_rag\web" --console yc_rag_entry.py
Copy-Item dist\YC-RAG.exe .\YC-RAG.exe -Force
```

`yc_rag_entry.py` 就是给 PyInstaller 用的两行入口。打包后的 exe 以自身所在目录为项目根（`skills/`、`plugins/`、`data/` 都在它旁边），界面资源打进包内。

**exe 下脚本型 Skill 用哪个 Python？** 优先用环境变量 `YC_RAG_PYTHON` 指定的解释器，其次看 PATH 里的 `python`（所以 `pip install` 给系统 Python 装的 PDF / Word 解析库，Skill 能直接 import）；若系统没有 Python，才退回 exe 内置运行时（`--run-skill` 入口，只带标准库）。用 `run_yc_rag.bat` / `python -m yc_rag` 启动时，Skill 直接使用当前 Python。想强制让 exe 的 Skill 用某个环境，可先 `set YC_RAG_PYTHON=D:\path\to\python.exe` 再启动 exe。

## 11. 数据、备份与迁移

- 运行数据默认都在 `data/`：`data/config.json`（模型 Key、MCP、禁用技能）与 `data/knowledge/<id>/…`。整个 `data/` 已被 `.gitignore` 忽略；交付工作区默认不包含测试数据。
- `config.json` 不存在时用默认空配置；损坏时会把原文件重命名为 `config.json.corrupt-<时间戳>` 并从默认配置继续启动，不会崩。
- 写配置与写 `meta.json` 用同目录临时文件 + `os.replace`，避免半截 JSON。
- **迁移一份知识**：
  1. 停止服务（建议）后直接复制 `data/knowledge/<id>/` 到新机器的 `data/knowledge/`；或
  2. 在界面导出 ZIP，在新环境“导入 ZIP”。
  ZIP 导入会生成新的索引 ID、重新根据 chunks 构建 `index.sqlite`（不信任 / 不执行包内 SQLite），重新计算 `char_count / content_hash`，并校验 `chunks.jsonl` 与 `vectors.jsonl` 的对应关系。导出包里的向量若模型信息与维度合法，会一并保留；损坏的向量则丢弃并提示，索引以关键词模式导入。
- 想重置全部本地数据：停止服务，删除 `data/`（或 `--data-dir` 指定目录），再启动。当前没有单独的“清空全部”按钮；删除单个索引可用知识库页面或 `DELETE /api/knowledge/{id}`。
- 清理浏览器里的对话记录用对话页“清空对话”；它与服务端数据无关。
- 手动复制到其他机器时请连同 `meta.json` 一起复制；列表、完整性与检索均依赖 `meta.json`、`chunks.jsonl`、`index.sqlite`；`index.sqlite` 丢失不会自动重建（重新入库或导出再导入可重建）。

## 12. 已实现 / 未做与已知限制

### 已实现（V1 范围）

- 中文界面与全部 5 个导航页；原生 HTML/CSS/JS 无 CDN；响应式布局；本地服务自动开浏览器；端口冲突递增；批处理启动；离线可用。
- 模型配置 CRUD / 激活 / 测试连接 / Key 打码 / 留空不改；OpenAI 兼容 chat + tools + embeddings；标准库 urllib 与中文错误映射；非流式稳定路径。
- 单目录自包含索引、扫描列表、URL / 文本 / txt·md 入库、HTML 主体抽取与噪声过滤、标题层级 + 锚点、分块与重叠、FTS5 + 中文 unigram/bigram、BM25 + LIKE 兜底、语义向量 + 余弦、RRF 混合、跨索引融合、相关性重排、工具检索与来源卡片、启停 / 详情 / 删除 / ZIP 导出导入。
- Skills 解析、列表 / 详情 / 启停 / 删除 / ZIP 安装、防 zip slip / 符号链接、脚本型与提示词型语义、`/slash` 补全、模型工具注册与热同步、超时 / 错误处理。
- MCP stdio 客户端全部基本流程、服务器管理、状态与错误展示、工具名字清洗、inputSchema 回退、示例 server（默认不启用）。
- 内核事件、工具注册表、插件加载器、示例 `current_time` 插件；全部工具走同一注册表。
- 单元 / 集成 / HTTP / 真实子进程 / mock LLM / mock embedding / 真实 MDN 联网测试；README 与启动脚本。

### 明确未做或限制

- **不内置 PDF / Word / Excel / 图片 / 视频解析**；V1 只内置 HTML / 纯文本 / txt·md。框架通过脚本型 Skill 留给后续实现（可用任意 Python 库或内部 SDK）；也未内置 OCR、音视频转写。
- **没有内置“代码梳理 / 执行流程图生成”专用功能**（客户原话是“有精力再做”）：V1 先把 RAG、Skill、MCP、插件框架做稳。代码仓库可以先打包成文本/txt 入库或日后写一个读代码的 Skill；要画流程图可以在二期用现有 Skill / MCP 机制接入绘图工具，不需要改内核。
- **非流式**：回答要等待完整返回后一次性显示；没有逐 token 流式输出、停止生成按钮或 token 用量界面。长回答等待时间受 120 秒对话超时限制。
- **未做真实网页登录 / 扫码 / 验证码 / SPA 渲染 / 反爬绕过**：`urllib` 只取服务器返回的静态 HTML / 纯文本，需要登录、Cookie、JavaScript 动态渲染的页面可能抽不到正文并报错；不处理 `br` 压缩；不解析响应里的链接集合。
- **未验证真实第三方 LLM 服务**：没有真实外部 Key；只通过 mock 服务验证协议。不同厂商对 `tools`、system 角色、参数名的兼容性可能不同；遇到工具相关 400/404/422 会降级，但其它差异不在 V1 保证范围内。视觉 / 音频模型不适用。
- **向量索引不提供“对已有索引重新生成 / 更换嵌入模型”按钮**：切换当前嵌入模型后，旧索引只走关键词并提示（这是有意的防错策略）；需要重新添加入库才能生成新向量。V1 不做索引内混用多个嵌入模型。
- **不是模型级 reranker**：相关性重排只是 BM25 基础上的轻量标题 / 覆盖 / 短语启发式；同章节不同块的重复展示可能出现（例如 `browser cache` 前三来自同一章节的不同块）。
- **MCP 只支持 tools**：没有 resources / prompts / roots / sampling / 服务端通知订阅；工具列表变化后需在页面重新连接；客户端超时时间固定为 10s / 60s，不可在 UI 配置；环境变量在页面不回显真实值（只显示数量 / `****`），更新同名服务时请重新输入 env。
- **Skill 只支持 Python 脚本 entry**：通过 `sys.executable` 启动；没有沙箱 / 权限白名单 / 资源限制（除超时外），是你本机信任的代码；没有任何内置公司系统登录；`SKILL.md` 的 YAML 是单行简化解析，不支持多行折叠 / 列表 / 锚点；不支持技能入口参数、脚本自动发现或热重载插件；模型工具名会被清洗，未必字面等于目录名。
- **插件只能在启动时加载**：运行中新增 / 修改插件不生效；插件错误可在 `/api/status` 与日志看到，但没有单独的插件管理 UI；插件导入同目录其它模块需要自行处理 `sys.path`（推荐单文件插件）。
- **单机单用户、无鉴权**：默认仅绑定 `127.0.0.1`，没有登录、CSRF token、角色或访问控制；不要把 `--host 0.0.0.0` 暴露到不可信公网 / 局域网。只面向本机使用。
- **HTML 抽取与正文范围**：基于 `html.parser` 的启发式，不执行页面脚本；对强依赖 DOM 注入、登录墙、iframe 正文、分页站点的效果有限。表格被扁平为行文本，不保留单元格合并语义。
- **网络与文本上限**：单页压缩后 12 MB / 解压后 10 MB；搜索 `top_k` API 最大 20；技能输出截断 100,000 字符；单条对话消息 20,000 字符；文本入库 500 万字符；ZIP 导入解压后 100 MB；超限会返回可读错误。
- **服务关闭依赖 Ctrl+C / 结束进程**：没有网页内“一键退出服务”按钮；强制结束进程时 MCP 子进程由操作系统回收，未做额外进程树守护。
- **数据保留**：删除索引为永久删除（无回收站）；`data/config.json` 中的 API Key 与 MCP env 为明文本地存储（Windows 文件权限即保护边界）；`history` 仅存在当前浏览器 profile。
- **没有独立全局 DB、没有后台队列 / 多进程并发写入锁**：索引写通过唯一临时目录 + 原子改名，配置写通过进程内锁 + 原子替换；同一 `data/` 同时跑两个 YC-RAG 实例不是受支持的使用方式。

## 13. 故障排查

| 现象 | 处理 |
| --- | --- |
| 双击 bat 窗口提示找不到 Python | 安装 Python 3.10+ 并勾选 “Add python.exe to PATH”；或设置好 PATH 后重开终端；也可以直接在 PowerShell 用 `python -m yc_rag` 验证是哪个 Python |
| 端口 8770 被占 | 无需处理：程序自动改用下一个；实际访问地址以终端打印为准 |
| 提问提示“尚未配置对话模型 / 未配置 API Key” | 到模型设置添加 chat 类型模型、填 Key 并设为当前；脚本 Skill `/echo` 和知识库检索不依赖它 |
| 模型接口返回错误 / 超时 | 看页面具体错误（401 检查 Key、404 检查 Base URL 与 model、超时检查网络与网关）；用“测试连接”先验证；Key 在错误里会脱敏 |
| 模型不支持 tools | Agent 会自动降级并在答案上方给出 warning；如果仍失败，错误信息会保留 |
| 向量模型不匹配 / 只有关键词结果 | 旧索引按当前嵌入模型的 id + model 名 + 维度校验，不匹配只走关键词并提示；重新添加资料入库或在模型设置切回原嵌入模型 |
| URL 入库报“未提取到有效正文” | 该页面可能需要登录、由 JS 渲染、正文在 iframe 或非 HTML / 文本类型；PDF / Word 等请通过脚本 Skill 处理；确认网址是公开 http(s) 页面 |
| 技能执行失败 / 超时 | 看错误里的退出码与 stderr；确保只依赖标准库或已在运行 Python 中安装的包；默认 60 秒超时可用 `YC_RAG_SKILL_TIMEOUT` 调整；脚本只读取 stdin、输出到 stdout |
| 安装 Skill / 导入 ZIP 失败 | 确认 ZIP 根目录或唯一顶层目录中有 `SKILL.md` / `meta.json`；拒绝绝对路径、`..`、符号链接；同名目录 / slash 冲突先删除旧技能 |
| MCP 显示连接失败 | 看卡片里的错误（命令是否在 PATH、参数路径是否相对项目根、stderr 末尾）；MCP 子进程的 cwd 是项目根；用“重新连接”；示例服务需要可用的 `python` 命令 |
| 界面打不开 / 数据损坏 | 确认终端中的实际端口未被防火墙拦截；停服后备份 / 重命名 `data/config.json`（损坏会自动备份为 `.corrupt-*`）；索引损坏可删除该索引目录后重新入库 |
| 想完全重置 | 停止服务 → 删除 `data/` 或 `--data-dir` 目录 → 重新启动；浏览器里再点“清空对话” |

## 14. 交付状态

- 运行依赖：无第三方包；`requirements.txt` 为说明性注释。开发 / 测试机器：Python 3.14.8、SQLite 3.53.4。
- 代码不修改、不删除仓库 `.git`，不 `git push`、不改写历史。当前改动均保留在工作区，由 main agent 审查后提交。
- 交付前清空了项目根 `data/`、`.test-tmp/` 与各 `__pycache__`；实际运行会按需重新生成。截图位于 `docs/screenshots/`，仅作界面预览。
- 文件入口速查：[yc_rag/__main__.py](yc_rag/__main__.py)（CLI）、[yc_rag/server.py](yc_rag/server.py)（HTTP）、[yc_rag/agent.py](yc_rag/agent.py)（Agent）、[yc_rag/knowledge.py](yc_rag/knowledge.py)（RAG）、[yc_rag/web/index.html](yc_rag/web/index.html)（界面）、[examples/example_mcp_server.py](examples/example_mcp_server.py)（MCP 示例）、[plugins/example_plugin.py](plugins/example_plugin.py)（插件示例）。
