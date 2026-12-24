import hashlib
import io
import json
import logging
import math
import os
import re
import shutil
import sqlite3
import threading
import uuid
import zipfile
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Callable

from .chunker import build_chunks
from .config import utc_now
from .errors import AppError, NotFoundError, ValidationError
from .ingest import (
    blocks_from_text,
    derive_title_from_blocks,
    fetch_url,
    normalise_plain_content,
    validate_url,
)
from .llm import LLMError, embed_texts, model_readiness_error
from .retrieval import cosine_similarity, normalize_vector, rrf_fuse
from .tokenizer import fts_query, like_terms, normalize_text, query_tokens, tokenize


LOGGER = logging.getLogger("yc_rag.knowledge")
INDEX_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
ALLOWED_IMPORT_FILES = {"meta.json", "content.txt", "chunks.jsonl", "index.sqlite", "vectors.jsonl"}
MAX_IMPORT_BYTES = 100 * 1024 * 1024
MAX_IMPORT_FILES = 1000
FILE_EXTENSIONS = {".txt", ".md", ".markdown"}


def _clean_title(title: str | None, fallback: str = "未命名文档") -> str:
    cleaned = re.sub(r"\s+", " ", str(title or "")).strip()
    if not cleaned:
        cleaned = fallback
    return cleaned[:200] or "未命名文档"


def _content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _default_meta_fields(meta: dict, index_id: str) -> dict:
    result = dict(meta)
    result["id"] = index_id
    result.setdefault("title", index_id)
    result.setdefault("source_type", "text")
    result.setdefault("url", "")
    result.setdefault("created_at", "")
    result.setdefault("enabled", True)
    result.setdefault("chunk_count", 0)
    result.setdefault("char_count", 0)
    result.setdefault("content_hash", "")
    result.setdefault("embedding_model_id", None)
    result.setdefault("embedding_model_name", None)
    result.setdefault("embedding_dim", 0)
    result.setdefault("embedding_status", "none")
    result.setdefault("embedding_error", "")
    result["enabled"] = bool(result.get("enabled", True))
    result["chunk_count"] = int(result.get("chunk_count") or 0)
    result["char_count"] = int(result.get("char_count") or 0)
    result["embedding_dim"] = int(result.get("embedding_dim") or 0)
    return result


def _atomic_write_text(path: Path, text: str) -> None:
    temporary = path.with_name(path.name + f".{uuid.uuid4().hex}.tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    os.replace(temporary, path)


def _read_jsonl(path: Path) -> list[dict]:
    entries: list[dict] = []
    with path.open("r", encoding="utf-8-sig") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"第 {line_number} 行不是有效 JSON：{exc.msg}") from exc
            if not isinstance(item, dict):
                raise ValueError(f"第 {line_number} 行应为 JSON 对象")
            entries.append(item)
    return entries


def _build_sqlite(db_path: Path, chunks: list[dict]) -> None:
    if db_path.exists():
        db_path.unlink()
    connection = sqlite3.connect(str(db_path))
    try:
        connection.execute(
            "CREATE VIRTUAL TABLE chunks_fts USING fts5("
            "tokens, heading_tokens, tokenize = 'unicode61 remove_diacritics 2')"
        )
        connection.execute(
            "CREATE TABLE chunks_content ("
            "seq INTEGER PRIMARY KEY, text TEXT NOT NULL, heading TEXT NOT NULL, url TEXT NOT NULL)"
        )
        for chunk in chunks:
            seq = int(chunk["seq"])
            heading = str(chunk.get("heading") or "")
            text = str(chunk.get("text") or "")
            tokens = " ".join(tokenize(heading + "\n" + text))
            heading_tokens = " ".join(tokenize(heading))
            connection.execute(
                "INSERT INTO chunks_fts(rowid, tokens, heading_tokens) VALUES (?, ?, ?)",
                (seq + 1, tokens, heading_tokens),
            )
            connection.execute(
                "INSERT INTO chunks_content(seq, text, heading, url) VALUES (?, ?, ?, ?)",
                (seq + 1, text, heading, str(chunk.get("url") or "")),
            )
        connection.commit()
    finally:
        connection.close()


def _normalise_import_chunks(raw_chunks: list[dict]) -> list[dict]:
    chunks: list[dict] = []
    for chunk in raw_chunks:
        text = chunk.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ValidationError("导入的 chunks.jsonl 含有空文本块，无法导入。")
        heading = str(chunk.get("heading") or "")
        url = str(chunk.get("url") or "")
        chunks.append({"heading": heading, "url": url, "seq": len(chunks), "text": text})
    if not chunks:
        raise ValidationError("导入的索引不包含任何文本块。")
    return chunks


class KnowledgeBase:
    def __init__(self, root: Path, embedding_provider: Callable[[], dict | None]) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.embedding_provider = embedding_provider
        self._lock = threading.RLock()

    def list_indexes(self) -> list[dict]:
        items: list[dict] = []
        try:
            entries = list(self.root.iterdir())
        except OSError:
            return []
        for directory in entries:
            if directory.name.startswith(".") or not directory.is_dir() or not INDEX_ID_PATTERN.match(directory.name):
                continue
            meta_path = directory / "meta.json"
            if not meta_path.is_file():
                continue
            try:
                raw = json.loads(meta_path.read_text(encoding="utf-8-sig"))
                if not isinstance(raw, dict):
                    continue
                items.append(_default_meta_fields(raw, directory.name))
            except (OSError, ValueError) as exc:
                LOGGER.warning("跳过无法读取的索引 %s：%s", directory.name, exc)
                continue
        items.sort(key=lambda meta: (str(meta.get("created_at") or ""), str(meta.get("id"))), reverse=True)
        return items

    def _resolve_directory(self, index_id: str) -> Path:
        if not isinstance(index_id, str) or not INDEX_ID_PATTERN.match(index_id):
            raise NotFoundError("知识库不存在。")
        root = self.root.resolve()
        target = self.root / index_id
        if target.is_symlink():
            raise NotFoundError("知识库不存在。")
        resolved = target.resolve()
        if resolved.parent != root:
            raise NotFoundError("知识库不存在。")
        return resolved

    def _load_meta(self, index_id: str) -> dict:
        directory = self._resolve_directory(index_id)
        meta_path = directory / "meta.json"
        if not meta_path.is_file():
            raise NotFoundError("知识库不存在或已被删除。")
        try:
            raw = json.loads(meta_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise AppError(f"知识库「{index_id}」的元数据损坏：{exc}", 500) from exc
        if not isinstance(raw, dict):
            raise AppError(f"知识库「{index_id}」的元数据损坏。", 500)
        return _default_meta_fields(raw, index_id)

    def get_meta(self, index_id: str) -> dict:
        return self._load_meta(index_id)

    def get_detail(self, index_id: str, preview: int = 10) -> dict:
        meta = self._load_meta(index_id)
        try:
            limit = max(0, min(50, int(preview)))
        except (TypeError, ValueError):
            limit = 10
        directory = self._resolve_directory(index_id)
        chunks = self._read_chunks_directory(directory)
        return {"index": meta, "chunks": chunks[:limit]}

    def _new_index_id(self) -> str:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        for _ in range(20):
            candidate = f"kb-{stamp}-{uuid.uuid4().hex[:6]}"
            if not (self.root / candidate).exists():
                return candidate
        return f"kb-{stamp}-{uuid.uuid4().hex[:12]}"

    def add_url(self, url: str, title: str | None = None) -> dict:
        cleaned_url = validate_url(url)
        fetched = fetch_url(cleaned_url)
        override = _clean_title(title, "") if title and str(title).strip() else ""
        effective_title = override or fetched["title"]
        return self._create_index(
            source_type="url",
            title=effective_title,
            content=fetched["content"],
            blocks=fetched["blocks"],
            url=fetched["url"],
            extras={"encoding": fetched.get("encoding"), "content_type": fetched.get("content_type")},
        )

    def add_text(
        self,
        title: str | None,
        text: str,
        *,
        source_type: str = "text",
        filename: str | None = None,
    ) -> dict:
        if source_type not in {"text", "file"}:
            raise ValidationError("source_type 只能是 text 或 file。")
        if not isinstance(text, str):
            raise ValidationError("文本内容格式不正确。")
        content = normalise_plain_content(text)
        if not content:
            raise ValidationError("请输入要入库的文本内容。")
        if len(content) > 5_000_000:
            raise ValidationError("文本内容过长（超过 500 万字符），请拆分为多份后分别入库。")
        safe_filename = ""
        fallback_title = "粘贴文本"
        if source_type == "file":
            safe_filename = Path(str(filename or "上传文件.txt")).name
            suffix = Path(safe_filename).suffix.lower()
            if suffix not in FILE_EXTENSIONS:
                raise ValidationError("V1 文件入库仅支持 .txt、.md、.markdown 纯文本文件。")
            fallback_title = Path(safe_filename).stem or "上传文件"
        blocks = blocks_from_text(content)
        if not blocks:
            raise ValidationError("文本中没有可用于建立索引的内容。")
        derived = derive_title_from_blocks(blocks, fallback=fallback_title)
        effective_title = _clean_title(title, derived) if title and str(title).strip() else _clean_title(derived, fallback_title)
        extras = {"filename": safe_filename} if source_type == "file" else {}
        return self._create_index(
            source_type=source_type,
            title=effective_title,
            content=content,
            blocks=blocks,
            url="",
            extras=extras,
        )

    def _create_index(
        self,
        *,
        source_type: str,
        title: str,
        content: str,
        blocks: list[dict],
        url: str,
        extras: dict | None = None,
    ) -> dict:
        chunks = build_chunks(blocks, title, base_url=url if source_type == "url" else None)
        if not chunks:
            raise ValidationError("文档中没有可用于建立索引的正文内容。")
        warnings: list[str] = []
        vectors: list[list[float]] | None = None
        embedding_fields = {
            "embedding_model_id": None,
            "embedding_model_name": None,
            "embedding_dim": 0,
            "embedding_status": "none",
            "embedding_error": "",
        }
        embedding_config = self.embedding_provider()
        if embedding_config:
            readiness_error = model_readiness_error(embedding_config, "embedding")
            if readiness_error:
                embedding_fields.update({"embedding_status": "failed", "embedding_error": readiness_error})
                warnings.append(f"{readiness_error} 已仅建立关键词索引。")
            else:
                try:
                    embedding_inputs = [f"{chunk['heading']}\n{chunk['text']}" for chunk in chunks]
                    raw_vectors = embed_texts(embedding_config, embedding_inputs, batch_size=16)
                    if len(raw_vectors) != len(chunks):
                        raise ValueError(f"嵌入接口返回数量不匹配：期望 {len(chunks)}，实际 {len(raw_vectors)}")
                    vectors = [normalize_vector(vector) for vector in raw_vectors]
                    dimension = len(vectors[0])
                    if any(len(vector) != dimension for vector in vectors):
                        raise ValueError("嵌入接口返回的向量维度不一致")
                    embedding_fields.update(
                        {
                            "embedding_model_id": embedding_config.get("id"),
                            "embedding_model_name": embedding_config.get("model"),
                            "embedding_dim": dimension,
                            "embedding_status": "ready",
                            "embedding_error": "",
                        }
                    )
                except (LLMError, ValueError) as exc:
                    message = exc.message if isinstance(exc, LLMError) else str(exc)
                    vectors = None
                    embedding_fields.update({"embedding_status": "failed", "embedding_error": message})
                    warnings.append(f"向量生成失败，已仅建立关键词索引：{message}")
        meta = {
            "format_version": 1,
            "title": title,
            "source_type": source_type,
            "url": url,
            "created_at": utc_now(),
            "enabled": True,
            "chunk_count": len(chunks),
            "char_count": len(content),
            "content_hash": _content_hash(content),
            **embedding_fields,
        }
        if extras:
            for key, value in extras.items():
                if value not in (None, ""):
                    meta[key] = value
        meta["retrieval"] = "hybrid" if embedding_fields["embedding_status"] == "ready" else "keyword"
        with self._lock:
            index_id = self._new_index_id()
            meta["id"] = index_id
            self._persist_index(index_id, meta, content, chunks, vectors)
            self._write_meta(index_id, meta)
        return {"index": meta, "warnings": warnings}

    def _persist_index(
        self,
        index_id: str,
        meta: dict,
        content: str,
        chunks: list[dict],
        vectors: list[list[float]] | None,
    ) -> None:
        temporary = self.root / f".tmp-{index_id}-{uuid.uuid4().hex[:8]}"
        temporary.mkdir(parents=True, exist_ok=False)
        try:
            with (temporary / "content.txt").open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(content)
            with (temporary / "chunks.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
                for chunk in chunks:
                    handle.write(json.dumps(chunk, ensure_ascii=False) + "\n")
            _build_sqlite(temporary / "index.sqlite", chunks)
            if vectors is not None:
                with (temporary / "vectors.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
                    for chunk, vector in zip(chunks, vectors):
                        handle.write(json.dumps({"seq": int(chunk["seq"]), "vector": vector}, ensure_ascii=False) + "\n")
            with (temporary / "meta.json").open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
            target = self.root / index_id
            if target.exists():
                raise AppError(f"知识库 id 冲突：{index_id}", 500)
            os.replace(temporary, target)
        except Exception:
            shutil.rmtree(temporary, ignore_errors=True)
            raise

    def _write_meta(self, index_id: str, meta: dict) -> None:
        directory = self._resolve_directory(index_id)
        _atomic_write_text(directory / "meta.json", json.dumps(meta, ensure_ascii=False, indent=2) + "\n")

    def set_enabled(self, index_id: str, enabled: bool) -> dict:
        if not isinstance(enabled, bool):
            raise ValidationError("enabled 必须是布尔值。")
        with self._lock:
            meta = self._load_meta(index_id)
            meta["enabled"] = enabled
            meta["updated_at"] = utc_now()
            self._write_meta(index_id, meta)
            return meta

    def delete(self, index_id: str) -> None:
        with self._lock:
            meta_path = self._resolve_directory(index_id) / "meta.json"
            if not meta_path.is_file():
                raise NotFoundError("知识库不存在或已被删除。")
            target = self.root / index_id
            resolved = target.resolve()
            if target.is_symlink() or resolved.parent != self.root.resolve():
                raise NotFoundError("知识库不存在。")
            try:
                shutil.rmtree(resolved)
            except OSError as exc:
                raise AppError(f"删除知识库失败：{exc}", 500) from exc

    def export_zip(self, index_id: str) -> tuple[bytes, str]:
        with self._lock:
            meta = self._load_meta(index_id)
            directory = self._resolve_directory(index_id)
            names = ["meta.json", "content.txt", "chunks.jsonl", "index.sqlite"]
            if (directory / "vectors.jsonl").is_file():
                names.append("vectors.jsonl")
            for name in names:
                if not (directory / name).is_file():
                    raise AppError(f"知识库文件不完整：缺少 {name}", 500)
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("meta.json", json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
                for name in names[1:]:
                    archive.write(directory / name, arcname=name)
            return buffer.getvalue(), f"{index_id}.zip"

    def import_zip(self, data: bytes) -> dict:
        if not data:
            raise ValidationError("ZIP 文件为空。")
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as exc:
            raise ValidationError("上传的文件不是有效的 ZIP 压缩包。") from exc
        warnings: list[str] = []
        with archive:
            candidates: dict[str, zipfile.ZipInfo] = {}
            for info in archive.infolist():
                if info.is_dir():
                    continue
                if len(candidates) >= MAX_IMPORT_FILES:
                    raise ValidationError("ZIP 内文件数量过多，无法导入。")
                if info.flag_bits & 0x1:
                    raise ValidationError("不支持导入加密的 ZIP 文件。")
                mode = (info.external_attr >> 16) & 0o170000
                if mode == 0o120000:
                    raise ValidationError("ZIP 中不允许包含符号链接。")
                name = info.filename.replace("\\", "/")
                while name.startswith("./"):
                    name = name[2:]
                if "\x00" in name or name.startswith("/") or re.match(r"^[A-Za-z]:", name):
                    raise ValidationError("ZIP 中包含不安全的绝对路径，已拒绝导入。")
                parts = [part for part in name.split("/") if part not in ("", ".")]
                if not parts or any(part == ".." for part in parts):
                    raise ValidationError("ZIP 中包含路径穿越条目，已拒绝导入。")
                if parts[0] == "__MACOSX" or parts[-1] == ".DS_Store":
                    continue
                normalized = "/".join(parts)
                if info.file_size > MAX_IMPORT_BYTES:
                    raise ValidationError("ZIP 中的文件过大，无法导入。")
                candidates[normalized] = info
            if sum(info.file_size for info in candidates.values()) > MAX_IMPORT_BYTES:
                raise ValidationError("ZIP 解压后的内容超过 100 MB，无法导入。")

            if "meta.json" not in candidates:
                roots = {name.split("/", 1)[0] for name in candidates if "/" in name}
                if len(roots) != 1:
                    raise ValidationError("ZIP 根目录必须包含 meta.json（或只有一个顶层目录且其中包含 meta.json）。")
                prefix = next(iter(roots)) + "/"
                if not all(name.startswith(prefix) for name in candidates):
                    raise ValidationError("ZIP 目录结构不符合知识库导出包格式。")
                relative = {name[len(prefix):]: info for name, info in candidates.items()}
            else:
                relative = candidates
            if not all(name in ALLOWED_IMPORT_FILES for name in relative):
                unexpected = sorted(name for name in relative if name not in ALLOWED_IMPORT_FILES)[0]
                raise ValidationError(f"ZIP 中包含不支持的条目：{unexpected}")
            required = {"meta.json", "content.txt", "chunks.jsonl"}
            missing = sorted(required - set(relative))
            if missing:
                raise ValidationError("ZIP 缺少必要文件：" + "、".join(missing))

            def read_entry(name: str) -> bytes:
                info = relative[name]
                with archive.open(info) as handle:
                    payload = handle.read(MAX_IMPORT_BYTES + 1)
                if len(payload) > MAX_IMPORT_BYTES:
                    raise ValidationError(f"ZIP 条目过大：{name}")
                return payload

            try:
                meta_raw = json.loads(read_entry("meta.json").decode("utf-8-sig"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValidationError(f"导入包中的 meta.json 无效：{exc}") from exc
            if not isinstance(meta_raw, dict):
                raise ValidationError("导入包中的 meta.json 应为 JSON 对象。")
            try:
                content = read_entry("content.txt").decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise ValidationError("导入包中的 content.txt 不是 UTF-8 文本。") from exc
            if not content.strip():
                raise ValidationError("导入包中的 content.txt 为空。")
            try:
                raw_chunks = _read_jsonl_from_bytes(read_entry("chunks.jsonl"))
            except (UnicodeDecodeError, ValueError) as exc:
                raise ValidationError(f"导入包中的 chunks.jsonl 无效：{exc}") from exc
            old_sequences: list[int] = []
            for position, chunk in enumerate(raw_chunks):
                old_seq = chunk.get("seq", position)
                if not isinstance(old_seq, int) or isinstance(old_seq, bool):
                    raise ValidationError("导入的 chunks.jsonl 中 seq 字段无效。")
                old_sequences.append(old_seq)
            if len(set(old_sequences)) != len(old_sequences):
                raise ValidationError("导入的 chunks.jsonl 中存在重复 seq。")
            chunks = _normalise_import_chunks(raw_chunks)
            for position, chunk in enumerate(chunks):
                chunk["seq"] = position

            embedding_fields = {
                "embedding_model_id": None,
                "embedding_model_name": None,
                "embedding_dim": 0,
                "embedding_status": "none",
                "embedding_error": "",
            }
            vectors: list[list[float]] | None = None
            if "vectors.jsonl" in relative:
                try:
                    raw_vectors = _read_jsonl_from_bytes(read_entry("vectors.jsonl"))
                    vector_map: dict[int, list[float]] = {}
                    for item in raw_vectors:
                        seq = item.get("seq")
                        vector = item.get("vector")
                        if not isinstance(seq, int) or isinstance(seq, bool):
                            raise ValueError("向量 seq 无效")
                        if not isinstance(vector, list) or not vector:
                            raise ValueError("向量内容为空")
                        if any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)) for value in vector):
                            raise ValueError("向量包含非数字")
                        if seq in vector_map:
                            raise ValueError("向量 seq 重复")
                        vector_map[seq] = normalize_vector([float(value) for value in vector])
                    if set(vector_map) != set(old_sequences):
                        raise ValueError("向量与文本块的 seq 不一致")
                    ordered = [vector_map[old_sequences[position]] for position in range(len(chunks))]
                    dimension = len(ordered[0])
                    if any(len(vector) != dimension for vector in ordered):
                        raise ValueError("向量维度不一致")
                    model_id = meta_raw.get("embedding_model_id")
                    model_name = meta_raw.get("embedding_model_name")
                    if isinstance(model_id, str) and model_id and isinstance(model_name, str) and model_name:
                        vectors = ordered
                        embedding_fields.update(
                            {
                                "embedding_model_id": model_id,
                                "embedding_model_name": model_name,
                                "embedding_dim": dimension,
                                "embedding_status": "ready",
                            }
                        )
                    else:
                        raise ValueError("导出包缺少嵌入模型信息")
                except (UnicodeDecodeError, ValueError) as exc:
                    warnings.append(f"向量文件无效，已导入为纯关键词索引：{exc}")
                    vectors = None

            title = _clean_title(meta_raw.get("title"), Path(str(meta_raw.get("title") or "导入的知识库")).stem or "导入的知识库")
            source_type = meta_raw.get("source_type") if meta_raw.get("source_type") in {"url", "text", "file"} else "text"
            created_at = meta_raw.get("created_at") if isinstance(meta_raw.get("created_at"), str) else utc_now()
            meta = {
                "format_version": 1,
                "title": title,
                "source_type": source_type,
                "url": str(meta_raw.get("url") or ""),
                "created_at": created_at,
                "enabled": bool(meta_raw.get("enabled", True)),
                "chunk_count": len(chunks),
                "char_count": len(content),
                "content_hash": _content_hash(content),
                **embedding_fields,
                "retrieval": "hybrid" if vectors is not None else "keyword",
                "imported_at": utc_now(),
            }
            if source_type == "file" and isinstance(meta_raw.get("filename"), str):
                meta["filename"] = Path(meta_raw["filename"]).name
            with self._lock:
                index_id = self._new_index_id()
                meta["id"] = index_id
                self._persist_index(index_id, meta, content, chunks, vectors)
                self._write_meta(index_id, meta)
        return {"index": meta, "warnings": warnings}

    def _read_chunks_directory(self, directory: Path) -> list[dict]:
        path = directory / "chunks.jsonl"
        if not path.is_file():
            raise AppError("知识库缺少 chunks.jsonl 文件。", 500)
        return _read_jsonl(path)

    def _read_vectors_directory(self, directory: Path, count: int) -> dict[int, list[float]]:
        path = directory / "vectors.jsonl"
        if not path.is_file():
            raise ValueError("缺少 vectors.jsonl")
        entries = _read_jsonl(path)
        vectors: dict[int, list[float]] = {}
        for item in entries:
            seq = item.get("seq")
            vector = item.get("vector")
            if not isinstance(seq, int) or isinstance(seq, bool) or not isinstance(vector, list):
                raise ValueError("vectors.jsonl 格式无效")
            vectors[seq] = [float(value) for value in vector]
        if len(vectors) != count:
            raise ValueError("vectors.jsonl 数量与文本块不一致")
        return vectors

    def _fts_search(self, db_path: Path, query: str, count: int, limit: int) -> list[tuple[int, float]]:
        expression = fts_query(query)
        if not expression:
            return []
        connection = sqlite3.connect(str(db_path), timeout=5)
        try:
            rows = connection.execute(
                "SELECT rowid, bm25(chunks_fts, 3.0, 2.0) AS rank "
                "FROM chunks_fts WHERE chunks_fts MATCH ? ORDER BY rank LIMIT ?",
                (expression, limit),
            ).fetchall()
        finally:
            connection.close()
        results: list[tuple[int, float]] = []
        for rowid, rank in rows:
            seq = int(rowid) - 1
            if 0 <= seq < count and rank is not None:
                results.append((seq, -float(rank)))
        return results

    def _like_search(self, db_path: Path, query: str, count: int, limit: int) -> list[tuple[int, float]]:
        terms = like_terms(query)
        if not terms:
            return []
        score_parts: list[str] = []
        parameters: list = []
        for term in terms:
            pattern = "%" + _escape_like(normalize_text(term)) + "%"
            score_parts.append(
                "(CASE WHEN lower(heading) LIKE ? ESCAPE '\\' THEN 3 ELSE 0 END + "
                "CASE WHEN lower(text) LIKE ? ESCAPE '\\' THEN 1 ELSE 0 END)"
            )
            parameters.extend([pattern, pattern])
        sql = (
            "SELECT seq, hits FROM (SELECT seq, (" + " + ".join(score_parts) + ") AS hits "
            "FROM chunks_content) WHERE hits > 0 ORDER BY hits DESC, seq ASC LIMIT ?"
        )
        parameters.append(limit)
        connection = sqlite3.connect(str(db_path), timeout=5)
        try:
            rows = connection.execute(sql, parameters).fetchall()
        finally:
            connection.close()
        results: list[tuple[int, float]] = []
        for seq, hits in rows:
            mapped = int(seq) - 1
            if 0 <= mapped < count:
                results.append((mapped, float(hits)))
        return results

    def _keyword_search(self, directory: Path, query: str, count: int, limit: int) -> list[tuple[int, float]]:
        db_path = directory / "index.sqlite"
        if not db_path.is_file():
            raise FileNotFoundError("缺少 index.sqlite")
        hits = self._fts_search(db_path, query, count, limit)
        if hits:
            return hits
        return self._like_search(db_path, query, count, limit)

    @staticmethod
    def _make_document(meta: dict, chunk: dict, seq: int) -> dict:
        return {
            "chunk_id": f"{meta['id']}:{seq}",
            "index_id": meta["id"],
            "index_title": meta.get("title") or meta["id"],
            "url": chunk.get("url") or meta.get("url") or "",
            "heading": chunk.get("heading") or "",
            "text": chunk.get("text") or "",
            "seq": seq,
            "score": 0.0,
            "matched_by": [],
        }

    def search(self, query: str, *, index_ids: list[str] | None = None, top_k: int = 8) -> dict:
        if not isinstance(query, str) or not query.strip():
            raise ValidationError("请输入检索关键词。")
        query = query.strip()[:2000]
        try:
            top_k = int(top_k)
        except (TypeError, ValueError) as exc:
            raise ValidationError("top_k 必须是整数。") from exc
        top_k = max(1, min(20, top_k))
        warnings: list[str] = []
        all_indexes = self.list_indexes()
        enabled = [meta for meta in all_indexes if meta.get("enabled")]
        if index_ids is None:
            candidates = enabled
        else:
            if not isinstance(index_ids, list):
                raise ValidationError("index_ids 必须是知识库 id 列表。")
            requested: list[str] = []
            for value in index_ids:
                if isinstance(value, str) and value not in requested:
                    requested.append(value)
            candidates = [meta for meta in enabled if meta["id"] in requested]
            by_id = {meta["id"]: meta for meta in all_indexes}
            for index_id in requested:
                if index_id not in by_id:
                    warnings.append(f"指定的知识库不存在：{index_id}")
                elif not by_id[index_id].get("enabled"):
                    warnings.append(f"知识库「{by_id[index_id].get('title', index_id)}」已停用，已跳过。")
        if not candidates:
            return {
                "query": query,
                "results": [],
                "count": 0,
                "warnings": list(dict.fromkeys(warnings)),
                "semantic_used": False,
                "candidate_indexes": 0,
            }

        has_vector_candidates = any(
            meta.get("embedding_status") == "ready" and int(meta.get("embedding_dim") or 0) > 0
            for meta in candidates
        )
        embedding_config: dict | None = None
        config_issue: str | None = None
        active = self.embedding_provider()
        if active:
            readiness = model_readiness_error(active, "embedding")
            if readiness:
                config_issue = readiness
            else:
                embedding_config = active
        if has_vector_candidates:
            if config_issue:
                warnings.append(f"{config_issue} 带向量的知识库已仅使用关键词检索。")
            elif embedding_config is None:
                warnings.append("当前未激活嵌入模型，带向量的知识库仅使用关键词检索。")
        vector_meta: list[dict] = []
        if embedding_config is not None:
            for meta in candidates:
                if meta.get("embedding_status") != "ready" or int(meta.get("embedding_dim") or 0) <= 0:
                    continue
                if (
                    meta.get("embedding_model_id") != embedding_config.get("id")
                    or meta.get("embedding_model_name") != embedding_config.get("model")
                ):
                    warnings.append(
                        f"知识库「{meta.get('title', meta['id'])}」的向量模型与当前嵌入模型不一致，已仅使用关键词检索。"
                    )
                    continue
                vector_meta.append(meta)
        vector_ids_ready = {meta["id"] for meta in vector_meta}
        query_vector: list[float] | None = None
        if embedding_config is not None and vector_meta:
            try:
                query_vector = normalize_vector(embed_texts(embedding_config, [query], batch_size=16)[0])
            except (LLMError, ValueError, IndexError) as exc:
                message = exc.message if isinstance(exc, LLMError) else str(exc)
                warnings.append(f"生成查询向量失败，已降级为关键词检索：{message}")
                query_vector = None
                vector_ids_ready.clear()

        docs: dict[str, dict] = {}
        keyword_candidates: list[tuple[float, int, int, str]] = []
        vector_candidates: list[tuple[float, int, int, str]] = []
        candidate_limit = max(20, min(60, top_k * 4))
        normalized_query = re.sub(r"\s+", " ", normalize_text(query)).strip()
        coverage_terms = [token for token in query_tokens(query) if len(token) >= 2] or query_tokens(query)[:4]
        for index_order, meta in enumerate(candidates):
            index_id = meta["id"]
            directory = self.root / index_id
            try:
                chunks = self._read_chunks_directory(directory)
            except Exception as exc:
                warnings.append(f"知识库「{meta.get('title', index_id)}」读取失败，已跳过：{exc}")
                continue
            if not chunks:
                continue
            normalized_title = re.sub(r"\s+", " ", normalize_text(meta.get("title") or "")).strip()
            title_phrases = normalized_query in normalized_title if len(normalized_query) >= 2 else False
            title_coverage = 0.0
            title_precision = 0.0
            title_tokens: set[str] = set()
            if coverage_terms:
                title_tokens = set(tokenize(normalized_title))
                title_coverage = sum(1 for token in coverage_terms if token in title_tokens) / len(coverage_terms)
                title_precision = (
                    sum(1 for token in title_tokens if token in coverage_terms) / len(title_tokens)
                    if title_tokens
                    else 0.0
                )
            try:
                keyword_hits = self._keyword_search(directory, query, len(chunks), candidate_limit)
            except Exception as exc:
                warnings.append(f"知识库「{meta.get('title', index_id)}」关键词检索失败，已跳过关键词结果：{exc}")
                keyword_hits = []
            best_keyword_score = max((max(0.0, float(score)) for _, score in keyword_hits), default=0.0)
            for seq, keyword_score in keyword_hits:
                if 0 <= seq < len(chunks):
                    document = self._make_document(meta, chunks[seq], seq)
                    docs[document["chunk_id"]] = document
                    chunk_text = str(chunks[seq].get("text") or "")
                    chunk_token_list = tokenize(chunk_text)
                    chunk_token_counts = Counter(chunk_token_list)
                    coverage = (
                        sum(1 for token in coverage_terms if chunk_token_counts.get(token, 0) > 0) / len(coverage_terms)
                        if coverage_terms
                        else 0.0
                    )
                    term_frequency = sum(min(10, chunk_token_counts.get(token, 0)) for token in coverage_terms)
                    normalized_keyword = (
                        max(0.0, float(keyword_score)) / best_keyword_score if best_keyword_score > 0 else 0.0
                    )
                    boost = (
                        6.0 * normalized_keyword
                        + 8.0 * coverage
                        + min(2.5, math.log1p(term_frequency))
                    )
                    if coverage > 0:
                        boost += 8.0 * title_precision
                        if title_phrases:
                            boost += 4.0
                            if normalized_title == normalized_query:
                                boost += 8.0
                        else:
                            boost += 1.0 * title_coverage
                    if len(normalized_query) >= 3 and normalized_query in normalize_text(chunk_text):
                        boost += 1.5
                    keyword_candidates.append((boost, index_order, seq, document["chunk_id"]))

            if index_id not in vector_ids_ready or query_vector is None:
                continue
            try:
                vectors = self._read_vectors_directory(directory, len(chunks))
            except Exception as exc:
                warnings.append(f"知识库「{meta.get('title', index_id)}」向量读取失败，已仅使用关键词检索：{exc}")
                continue
            stored_dim = int(meta.get("embedding_dim") or 0)
            if stored_dim != len(query_vector):
                warnings.append(
                    f"知识库「{meta.get('title', index_id)}」的向量维度与当前嵌入模型不一致"
                    f"（索引 {stored_dim} 维，查询 {len(query_vector)} 维），已仅使用关键词检索。"
                )
                continue
            scored: list[tuple[float, int]] = []
            for seq, chunk in enumerate(chunks):
                vector = vectors.get(seq)
                if vector is None or len(vector) != len(query_vector):
                    continue
                scored.append((cosine_similarity(query_vector, vector), seq))
            scored.sort(key=lambda item: (-item[0], item[1]))
            for similarity, seq in scored[:candidate_limit]:
                document = docs.get(f"{index_id}:{seq}")
                if document is None:
                    document = self._make_document(meta, chunks[seq], seq)
                    docs[document["chunk_id"]] = document
                vector_candidates.append((float(similarity), index_order, seq, document["chunk_id"]))

        keyword_candidates.sort(key=lambda item: (-item[0], item[1], item[2]))
        vector_candidates.sort(key=lambda item: (-item[0], item[1], item[2]))
        keyword_ranked = [item[3] for item in keyword_candidates]
        vector_ranked = [item[3] for item in vector_candidates]
        fused = rrf_fuse([keyword_ranked, vector_ranked], k=60, top_n=top_k)
        keyword_members = set(keyword_ranked)
        vector_members = set(vector_ranked)
        results: list[dict] = []
        for chunk_id, score in fused:
            document = dict(docs[chunk_id])
            matched: list[str] = []
            if chunk_id in keyword_members:
                matched.append("keyword")
            if chunk_id in vector_members:
                matched.append("semantic")
            document["score"] = score
            document["matched_by"] = matched
            results.append(document)
        return {
            "query": query,
            "results": results,
            "count": len(results),
            "warnings": list(dict.fromkeys(warnings)),
            "semantic_used": bool(vector_ranked),
            "candidate_indexes": len(candidates),
        }


def _read_jsonl_from_bytes(raw: bytes) -> list[dict]:
    entries: list[dict] = []
    text = raw.decode("utf-8-sig")
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"第 {line_number} 行不是有效 JSON：{exc.msg}") from exc
        if not isinstance(item, dict):
            raise ValueError(f"第 {line_number} 行应为 JSON 对象")
        entries.append(item)
    return entries
