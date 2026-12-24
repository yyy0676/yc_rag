import re
import urllib.error
import urllib.request
import zlib
from html.parser import HTMLParser
from urllib.parse import urlparse

from .chunker import prepare_blocks, serialize_blocks
from .errors import ExternalServiceError, ValidationError


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36 YC-RAG/1.0"
)
FETCH_TIMEOUT = 30.0
MAX_RAW_BYTES = 12 * 1024 * 1024
MAX_TEXT_BYTES = 10 * 1024 * 1024
VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
}
SKIP_TAGS = {
    "script", "style", "nav", "header", "footer", "aside", "noscript",
    "svg", "canvas", "form", "button", "select", "option", "iframe",
    "template", "dialog", "object", "embed",
}
NOISE_CLASSES = {
    "article-footer", "prev-next", "metadata", "breadcrumbs", "sidebar",
    "toc", "feedback", "skip-link", "baseline-indicator",
}
HEADING_TAGS = {f"h{level}": level for level in range(1, 7)}
BLOCK_CONTAINERS = {
    "address", "article", "blockquote", "body", "caption", "center", "dd",
    "details", "div", "dl", "dt", "fieldset", "figcaption", "figure",
    "hgroup", "html", "legend", "li", "main", "p", "section", "summary",
}


class HtmlNode:
    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag: str, attrs: dict[str, str], parent: "HtmlNode | None" = None) -> None:
        self.tag = tag
        self.attrs = attrs
        self.children: list[HtmlNode | str] = []
        self.parent = parent


class _DomBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = HtmlNode("document", {})
        self.stack: list[HtmlNode] = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = HtmlNode(tag.lower(), {key.lower(): (value or "") for key, value in attrs}, self.stack[-1])
        self.stack[-1].children.append(node)
        if node.tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = HtmlNode(tag.lower(), {key.lower(): (value or "") for key, value in attrs}, self.stack[-1])
        self.stack[-1].children.append(node)

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == lowered:
                del self.stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if data:
            self.stack[-1].children.append(data)


def _is_noise(node: HtmlNode) -> bool:
    if node.tag in SKIP_TAGS:
        return True
    attrs = node.attrs
    if "hidden" in attrs or attrs.get("aria-hidden", "").lower() == "true":
        return True
    if attrs.get("role", "").lower() in {"navigation", "complementary", "banner", "contentinfo"}:
        return True
    classes = set(attrs.get("class", "").lower().split())
    return bool(classes & NOISE_CLASSES)


def _find_all(node: HtmlNode, tag: str) -> list[HtmlNode]:
    found: list[HtmlNode] = []
    stack: list[HtmlNode] = [node]
    while stack:
        current = stack.pop()
        for child in reversed(current.children):
            if isinstance(child, HtmlNode):
                if tag == "*" or child.tag == tag:
                    found.append(child)
                stack.append(child)
    return found


def _first(node: HtmlNode, tag: str) -> HtmlNode | None:
    found = _find_all(node, tag)
    return found[0] if found else None


def _raw_text(node: HtmlNode, *, include_skipped: bool = False) -> str:
    parts: list[str] = []
    stack: list[HtmlNode | str] = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, str):
            parts.append(current)
            continue
        if current is not node and not include_skipped and _is_noise(current):
            continue
        if current.tag == "br":
            parts.append("\n")
        stack.extend(reversed(current.children))
    return "".join(parts)


def _normalise_inline(text: str) -> str:
    cleaned = text.replace("\xa0", " ").replace("\u200b", "").replace("\u00ad", "")
    return re.sub(r"\s+", " ", cleaned).strip()


def _normalise_code(text: str) -> str:
    cleaned = text.replace("\xa0", " ").replace("\u200b", "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in cleaned.split("\n")]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def _inline_text(node: HtmlNode) -> str:
    return _raw_text(node)


def _heading_anchor(node: HtmlNode) -> str | None:
    direct = str(node.attrs.get("id") or "").strip()
    if direct:
        return direct
    for descendant in _find_all(node, "*" ):
        identifier = str(descendant.attrs.get("id") or "").strip()
        if identifier:
            return identifier
        if descendant.tag == "a" and descendant.attrs.get("name"):
            return str(descendant.attrs["name"]).strip()
    return None


class _BlockRenderer:
    def __init__(self) -> None:
        self.blocks: list[dict] = []

    def render(self, root: HtmlNode) -> list[dict]:
        self._flow(root, None)
        return self.blocks

    def _flow(self, node: HtmlNode, list_prefix: str | None) -> None:
        buffer: list[str] = []

        def flush() -> None:
            text = _normalise_inline("".join(buffer))
            buffer.clear()
            if not text:
                return
            if list_prefix is not None:
                self.blocks.append({"kind": "list_item", "text": list_prefix + text, "anchor": None})
            else:
                self.blocks.append({"kind": "paragraph", "text": text, "anchor": None})

        for child in node.children:
            if isinstance(child, str):
                buffer.append(child)
                continue
            if _is_noise(child):
                continue
            tag = child.tag
            if tag in HEADING_TAGS:
                flush()
                text = _normalise_inline(_inline_text(child))
                if text:
                    self.blocks.append(
                        {
                            "kind": "heading",
                            "level": HEADING_TAGS[tag],
                            "text": text,
                            "anchor": _heading_anchor(child),
                        }
                    )
            elif tag == "pre":
                flush()
                code = _normalise_code(_raw_text(child))
                if code:
                    self.blocks.append({"kind": "code", "text": code, "anchor": None})
            elif tag in {"ul", "ol"}:
                flush()
                if list_prefix is not None:
                    self._render_list(child, "  " * (list_prefix.count("  ") + 1))
                else:
                    self._render_list(child, None)
            elif tag == "table":
                flush()
                self._render_table(child)
            elif tag == "br":
                buffer.append(" ")
            elif tag in BLOCK_CONTAINERS:
                flush()
                self._flow(child, list_prefix)
                flush()
            else:
                buffer.append(_inline_text(child))
        flush()

    def _render_list(self, node: HtmlNode, parent_prefix: str | None) -> None:
        depth = (parent_prefix.count("  ") + 1) if parent_prefix else 1
        ordered = node.tag == "ol"
        item_index = 0
        for child in node.children:
            if isinstance(child, str):
                continue
            if _is_noise(child):
                continue
            if child.tag in {"ul", "ol"}:
                self._render_list(child, "  " * depth)
                continue
            if child.tag != "li":
                self._flow(child, None)
                continue
            item_index += 1
            marker = f"{item_index}. " if ordered else "- "
            prefix = "  " * (depth - 1) + marker
            self._flow(child, prefix)

    def _render_table(self, node: HtmlNode) -> None:
        rows: list[HtmlNode] = []

        def collect_rows(parent: HtmlNode) -> None:
            for child in parent.children:
                if not isinstance(child, HtmlNode) or _is_noise(child):
                    continue
                if child.tag == "tr":
                    rows.append(child)
                elif child.tag in {"thead", "tbody", "tfoot"}:
                    collect_rows(child)

        collect_rows(node)
        for row in rows:
            cells: list[str] = []
            for cell in row.children:
                if isinstance(cell, HtmlNode) and cell.tag in {"th", "td"} and not _is_noise(cell):
                    text = _normalise_inline(_inline_text(cell))
                    if text:
                        cells.append(text)
            if cells:
                self.blocks.append({"kind": "table_row", "text": " | ".join(cells), "anchor": None})


def _document_title(document: HtmlNode) -> str:
    title_node = _first(document, "title")
    title = _normalise_inline(_raw_text(title_node, include_skipped=True)) if title_node else ""
    if not title:
        for meta in _find_all(document, "meta"):
            if meta.attrs.get("property", "").lower() == "og:title" and meta.attrs.get("content"):
                title = _normalise_inline(meta.attrs["content"])
                break
    title = re.sub(r"\s*\|\s*MDN(?:\s+Web\s+Docs)?\s*$", "", title, flags=re.IGNORECASE)
    return title.strip()


def extract_html(html: str) -> dict:
    builder = _DomBuilder()
    try:
        builder.feed(html)
        builder.close()
    except Exception as exc:
        raise ValidationError(f"HTML 解析失败：{exc}") from exc
    document = builder.root
    document_title = _document_title(document)
    selected: HtmlNode | None = None
    selected_tag = "document"
    for tag in ("article", "main", "body"):
        candidates = _find_all(document, tag)
        if not candidates:
            continue
        best = max(candidates, key=lambda node: len(_raw_text(node)))
        if len(_normalise_inline(_raw_text(best))) > 0:
            selected = best
            selected_tag = tag
            break
    if selected is None:
        selected = document
    blocks = _BlockRenderer().render(selected)
    first_h1 = next((block for block in blocks if block.get("kind") == "heading" and block.get("level") == 1), None)
    if first_h1 and first_h1.get("text"):
        title = str(first_h1["text"]).strip()
    elif document_title:
        title = document_title
    else:
        title = "未命名文档"
    return {
        "title": _normalise_inline(title)[:200] or "未命名文档",
        "document_title": document_title,
        "root_tag": selected_tag,
        "blocks": blocks,
    }


def blocks_from_text(text: str) -> list[dict]:
    normalized = str(text).replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    blocks: list[dict] = []
    paragraph: list[str] = []
    code_lines: list[str] = []
    in_fence = False
    fence_marker = "```"

    def flush_paragraph() -> None:
        if not paragraph:
            return
        content = _normalise_inline(" ".join(part.strip() for part in paragraph))
        paragraph.clear()
        if content:
            blocks.append({"kind": "paragraph", "text": content, "anchor": None})

    def flush_code() -> None:
        content = "\n".join(code_lines).rstrip()
        code_lines.clear()
        if content.strip():
            blocks.append({"kind": "code", "text": content, "anchor": None})

    for line in normalized.split("\n"):
        stripped = line.strip()
        if not in_fence and (stripped.startswith("```") or stripped.startswith("~~~")):
            flush_paragraph()
            in_fence = True
            fence_marker = stripped[:3]
            code_lines.clear()
            continue
        if in_fence:
            if stripped.startswith(fence_marker):
                in_fence = False
                flush_code()
            else:
                code_lines.append(line.rstrip())
            continue
        heading = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if heading:
            flush_paragraph()
            title = _normalise_inline(heading.group(2))
            if title:
                blocks.append({"kind": "heading", "level": len(heading.group(1)), "text": title, "anchor": None})
            continue
        if not stripped:
            flush_paragraph()
            continue
        list_match = re.match(r"^(?:[-*+]|\d+[.)])\s+(.+)$", stripped)
        if list_match:
            flush_paragraph()
            blocks.append({"kind": "list_item", "text": stripped, "anchor": None})
            continue
        paragraph.append(stripped)
    flush_paragraph()
    if in_fence:
        flush_code()
    return blocks


def derive_title_from_blocks(blocks: list[dict], fallback: str = "未命名文档") -> str:
    first_heading = next((block for block in blocks if block.get("kind") == "heading" and block.get("text")), None)
    if first_heading:
        return _normalise_inline(str(first_heading["text"]))[:200]
    first_text = next((block for block in blocks if block.get("text")), None)
    if first_text:
        return _normalise_inline(str(first_text["text"]))[:60]
    return fallback


def validate_url(url: str) -> str:
    cleaned = str(url or "").strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValidationError("请输入有效的 http:// 或 https:// 网址。")
    return cleaned


def _decode_bytes(raw: bytes, content_type: str) -> tuple[str, str]:
    header_charset = ""
    match = re.search(r"charset\s*=\s*[\"']?([A-Za-z0-9._-]+)", content_type, flags=re.IGNORECASE)
    if match:
        header_charset = match.group(1)
    head = raw[:8192].decode("ascii", "ignore")
    meta_charset = ""
    meta_match = re.search(r"<meta[^>]+charset\s*=\s*[\"']?\s*([A-Za-z0-9._-]+)", head, flags=re.IGNORECASE)
    if meta_match:
        meta_charset = meta_match.group(1)
    if not meta_charset:
        http_equiv = re.search(
            r"<meta[^>]+content\s*=\s*[\"'][^\"']*charset=([A-Za-z0-9._-]+)",
            head,
            flags=re.IGNORECASE,
        )
        if http_equiv:
            meta_charset = http_equiv.group(1)

    if raw.startswith(b"\xef\xbb\xbf"):
        candidates = ["utf-8-sig"]
    elif raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        candidates = ["utf-16"]
    else:
        candidates = []
        for charset in (header_charset, meta_charset):
            if charset and charset.lower().replace("-", "") == "utf8":
                candidates.append(charset)
        candidates.append("utf-8")
        for charset in (meta_charset, header_charset):
            if charset and charset not in candidates:
                candidates.append(charset)
        for charset in ("gb18030", "windows-1252"):
            if charset not in candidates:
                candidates.append(charset)

    for charset in candidates:
        try:
            return raw.decode(charset), charset
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace"), "utf-8"


def _decompress_zlib(raw: bytes, wbits: int, limit: int) -> bytes:
    decompressor = zlib.decompressobj(wbits)
    output = decompressor.decompress(raw, limit + 1)
    if len(output) > limit or decompressor.unconsumed_tail:
        raise ExternalServiceError("网页解压后内容过大，已停止抓取。")
    tail = decompressor.flush(limit + 1 - len(output))
    output += tail
    if len(output) > limit:
        raise ExternalServiceError("网页解压后内容过大，已停止抓取。")
    return output


def _decompress(raw: bytes, encoding_header: str) -> bytes:
    encodings = [item.strip().lower() for item in (encoding_header or "").split(",") if item.strip()]
    encodings = [item for item in encodings if item != "identity"]
    if not encodings:
        return raw
    data = raw
    for encoding in reversed(encodings):
        try:
            if encoding in {"gzip", "x-gzip"}:
                data = _decompress_zlib(data, 16 + zlib.MAX_WBITS, MAX_TEXT_BYTES)
            elif encoding == "deflate":
                try:
                    data = _decompress_zlib(data, zlib.MAX_WBITS, MAX_TEXT_BYTES)
                except zlib.error:
                    data = _decompress_zlib(data, -zlib.MAX_WBITS, MAX_TEXT_BYTES)
            else:
                raise ExternalServiceError(f"服务器返回了不支持的压缩格式：{encoding}。")
        except zlib.error as exc:
            raise ExternalServiceError(f"网页解压失败：{exc}") from exc
        if len(data) > MAX_TEXT_BYTES:
            raise ExternalServiceError("网页解压后内容过大，已停止抓取。")
    return data


def fetch_url(url: str, timeout: float = FETCH_TIMEOUT) -> dict:
    cleaned = validate_url(url)
    request = urllib.request.Request(
        cleaned,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5",
            "Accept-Encoding": "gzip, deflate",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = int(getattr(response, "status", 200) or 200)
            final_url = response.geturl()
            content_type = str(response.headers.get("Content-Type") or "")
            content_encoding = str(response.headers.get("Content-Encoding") or "")
            raw = response.read(MAX_RAW_BYTES + 1)
    except urllib.error.HTTPError as exc:
        status_code = exc.code
        reason = exc.reason
        try:
            exc.close()
        except Exception:
            pass
        raise ExternalServiceError(f"抓取网页失败（HTTP {status_code}）：{reason}") from exc
    except urllib.error.URLError as exc:
        raise ExternalServiceError(f"无法访问该网址：{exc.reason}") from exc
    except TimeoutError as exc:
        raise ExternalServiceError(f"抓取网页超时（{timeout:g} 秒），请稍后重试或检查网络。") from exc
    except OSError as exc:
        raise ExternalServiceError(f"抓取网页失败：{exc}") from exc
    if status < 200 or status >= 300:
        raise ExternalServiceError(f"抓取网页失败（HTTP {status}）。")
    if len(raw) > MAX_RAW_BYTES:
        raise ExternalServiceError("网页内容过大（压缩后超过 12 MB），已停止抓取。")
    final_parsed = urlparse(final_url)
    if final_parsed.scheme not in {"http", "https"}:
        raise ExternalServiceError("网页重定向到了不支持的地址类型。")

    raw = _decompress(raw, content_encoding)
    if len(raw) > MAX_TEXT_BYTES:
        raise ExternalServiceError("网页内容过大（解压后超过 10 MB），已停止抓取。")
    mime = content_type.split(";", 1)[0].strip().lower()
    allowed = mime in {"text/html", "application/xhtml+xml", "text/plain", "text/markdown"}
    if not allowed:
        shown = mime or "未知"
        raise ValidationError(f"仅支持 HTML 或纯文本页面（当前 Content-Type：{shown}）。PDF、Word 等文件请通过后续 Skill 处理。")

    text, encoding = _decode_bytes(raw, content_type)
    if mime in {"text/html", "application/xhtml+xml"}:
        extracted = extract_html(text)
        blocks = extracted["blocks"]
        if not blocks:
            raise ValidationError("未能从该页面提取到有效正文。可能需要登录、页面由 JavaScript 动态渲染，或内容不是文本。")
        title = extracted["title"]
        content = serialize_blocks(prepare_blocks(blocks, title))
        return {
            "url": final_url,
            "title": title,
            "blocks": blocks,
            "content": content,
            "encoding": encoding,
            "content_type": mime,
        }

    blocks = blocks_from_text(text)
    if not blocks:
        raise ValidationError("该文本页面没有可入库的内容。")
    fallback = final_parsed.path.rstrip("/").rsplit("/", 1)[-1] or final_parsed.netloc
    title = derive_title_from_blocks(blocks, fallback=fallback)
    content = serialize_blocks(prepare_blocks(blocks, title))
    return {
        "url": final_url,
        "title": title,
        "blocks": blocks,
        "content": content,
        "encoding": encoding,
        "content_type": mime,
    }


def normalise_plain_content(text: str) -> str:
    cleaned = str(text).replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    return cleaned.strip() + "\n" if cleaned.strip() else ""
