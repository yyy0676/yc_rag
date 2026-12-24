import re
from urllib.parse import quote


MAX_CHUNK_CHARS = 900
MAX_UNIT_CHARS = 360
OVERLAP_CHARS = 140


def prepare_blocks(blocks: list[dict], root_title: str) -> list[dict]:
    prepared = [dict(block) for block in blocks if str(block.get("text", "")).strip()]
    title = (root_title or "未命名文档").strip()
    first_heading = next((block for block in prepared if block.get("kind") == "heading"), None)
    if first_heading is None or int(first_heading.get("level") or 1) != 1:
        prepared.insert(0, {"kind": "heading", "level": 1, "text": title, "anchor": None})
    return prepared


def serialize_blocks(blocks: list[dict]) -> str:
    parts: list[str] = []
    for block in blocks:
        text = str(block.get("text", "")).strip()
        if not text:
            continue
        kind = block.get("kind", "paragraph")
        if kind == "heading":
            level = max(1, min(6, int(block.get("level") or 1)))
            parts.append("#" * level + " " + text)
        elif kind == "code":
            parts.append("```\n" + text + "\n```")
        elif kind == "table_row":
            parts.append("| " + text + " |")
        else:
            parts.append(text)
    return "\n\n".join(parts).strip() + "\n"


def _join_sentence(left: str, right: str) -> str:
    if left and left[-1] in "。！？；!?;":
        return left + right
    return left + " " + right


def _split_long_sentence(sentence: str, limit: int) -> list[str]:
    pieces: list[str] = []
    remaining = sentence.strip()
    while len(remaining) > limit:
        window = remaining[: limit + 1]
        boundary = -1
        for marker in (" ", "\t", "\n", "，", "、", ",", "；", ";", "：", ":"):
            position = window.rfind(marker)
            if position > boundary:
                boundary = position
        if boundary < limit // 3:
            boundary = limit
        cut = boundary + 1 if boundary < limit and remaining[boundary] not in " \t\n" else boundary
        piece = remaining[:cut].strip()
        if not piece:
            cut = limit
            piece = remaining[:cut]
        pieces.append(piece)
        remaining = remaining[cut:].lstrip()
    if remaining.strip():
        pieces.append(remaining.strip())
    return pieces


def split_text_unit(text: str, limit: int = MAX_UNIT_CHARS, prefer_lines: bool = False) -> list[str]:
    text = text.strip()
    if not text:
        return []
    if len(text) <= limit:
        return [text]
    if prefer_lines:
        units: list[str] = []
        current: list[str] = []
        current_length = 0
        for line in text.splitlines():
            stripped = line.rstrip()
            if len(stripped) > limit:
                if current:
                    units.append("\n".join(current).strip())
                    current, current_length = [], 0
                units.extend(split_text_unit(stripped, limit=limit, prefer_lines=False))
                continue
            addition = len(stripped) + (1 if current else 0)
            if current and current_length + addition > limit:
                units.append("\n".join(current).strip())
                current, current_length = [], 0
            current.append(stripped)
            current_length += len(stripped) + (1 if len(current) > 1 else 0)
        if current:
            units.append("\n".join(current).strip())
        return [unit for unit in units if unit]

    sentences = [part.strip() for part in re.split(r"(?<=[。！？；!?;])|(?<=\.)(?=\s|$)", text) if part.strip()]
    units: list[str] = []
    current = ""
    for sentence in sentences:
        sentence_parts = [sentence] if len(sentence) <= limit else _split_long_sentence(sentence, limit)
        for part in sentence_parts:
            if not current:
                current = part
            elif len(_join_sentence(current, part)) <= limit:
                current = _join_sentence(current, part)
            else:
                units.append(current)
                current = part
    if current:
        units.append(current)
    return units


def _overlap_tail(text: str, limit: int = OVERLAP_CHARS) -> str:
    if len(text) <= limit:
        return text
    tail = text[-limit:]
    for index, character in enumerate(tail[: limit // 2]):
        if character in "。！？；.!?;\n":
            candidate = tail[index + 1 :].strip()
            if len(candidate) >= 20:
                return candidate
    for index, character in enumerate(tail[: limit // 3]):
        if character.isspace():
            candidate = tail[index + 1 :].strip()
            if len(candidate) >= 20:
                return candidate
    return tail.strip()


def _pack_units(units: list[str], overlap_limit: int = OVERLAP_CHARS) -> list[str]:
    chunks: list[str] = []
    current = ""
    for unit in units:
        candidate = current + "\n\n" + unit if current else unit
        if current and len(candidate) > MAX_CHUNK_CHARS:
            chunks.append(current)
            overlap = _overlap_tail(current, overlap_limit)
            if overlap and len(overlap) + 2 + len(unit) <= MAX_CHUNK_CHARS:
                current = overlap + "\n\n" + unit
            else:
                current = unit
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


def _section_url(base_url: str | None, anchor: str | None) -> str:
    if not base_url:
        return ""
    base = base_url.split("#", 1)[0]
    if anchor:
        return base + "#" + quote(anchor, safe="-_.~:")
    return base


def build_chunks(blocks: list[dict], root_title: str, base_url: str | None = None) -> list[dict]:
    prepared = prepare_blocks(blocks, root_title)
    sections: list[dict] = []
    heading_stack: list[dict] = []
    current_section: dict | None = None

    for block in prepared:
        kind = block.get("kind", "paragraph")
        text = str(block.get("text", "")).strip()
        if not text:
            continue
        if kind == "heading":
            level = max(1, min(6, int(block.get("level") or 1)))
            while heading_stack and heading_stack[-1]["level"] >= level:
                heading_stack.pop()
            inherited_anchor = heading_stack[-1]["anchor"] if heading_stack else None
            anchor = block.get("anchor") or inherited_anchor
            heading_stack.append({"level": level, "text": text, "anchor": anchor})
            heading = " > ".join(item["text"] for item in heading_stack)
            current_section = {
                "heading": heading,
                "anchor": anchor,
                "units": [],
            }
            sections.append(current_section)
            continue
        if current_section is None:
            current_section = {"heading": root_title or "未命名文档", "anchor": None, "units": []}
            sections.append(current_section)
        prefer_lines = kind in {"code", "table_row"}
        current_section["units"].extend(split_text_unit(text, prefer_lines=prefer_lines))

    chunks: list[dict] = []
    for section in sections:
        if not section["units"]:
            continue
        url = _section_url(base_url, section["anchor"])
        for chunk_text in _pack_units(section["units"]):
            if not chunk_text.strip():
                continue
            chunks.append(
                {
                    "heading": section["heading"],
                    "url": url,
                    "seq": len(chunks),
                    "text": chunk_text.strip(),
                }
            )
    return chunks
