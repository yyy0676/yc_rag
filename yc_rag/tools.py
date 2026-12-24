import hashlib
import re
import unicodedata


TOOL_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{1,64}$")


def _hash8(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:8]


def _sanitize_ascii(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", str(value)).lower()
    cleaned = re.sub(r"[^a-z0-9_]+", "_", normalized)
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    return cleaned


def _finish_name(base_name: str, raw: str, force_hash: bool, max_len: int = 64) -> str:
    if not force_hash and len(base_name) <= max_len:
        return base_name
    suffix = "_" + _hash8(raw)
    limit = max(1, max_len - len(suffix))
    prefix = base_name[:limit].rstrip("_") or base_name[:limit] or "tool"
    return prefix + suffix


def skill_tool_name(skill_id: str) -> str:
    raw = str(skill_id)
    base = _sanitize_ascii(raw)
    clean = bool(base) and base == raw.lower()
    candidate = "skill_" + (base or _hash8(raw))
    return _finish_name(candidate, raw, force_hash=not clean)


def mcp_tool_name(server_name: str, tool_name: str) -> str:
    raw_server = str(server_name)
    raw_tool = str(tool_name)
    clean_server = _sanitize_ascii(raw_server)
    clean_tool = _sanitize_ascii(raw_tool)
    clean = bool(clean_server) and bool(clean_tool) and clean_server == raw_server.lower() and clean_tool == raw_tool.lower()
    candidate = f"mcp__{clean_server or _hash8(raw_server)}__{clean_tool or _hash8(raw_tool)}"
    return _finish_name(candidate, f"{raw_server}__{raw_tool}", force_hash=not clean)

