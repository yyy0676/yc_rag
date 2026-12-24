import copy
import json
import logging
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .errors import AppError


LOGGER = logging.getLogger("yc_rag.config")


def default_config() -> dict:
    return {
        "models": [],
        "active_chat_id": None,
        "active_embedding_id": None,
        "mcp_servers": [],
        "disabled_skills": [],
    }


def normalize_config(data: Any) -> dict:
    normalized = default_config()
    if not isinstance(data, dict):
        return normalized
    if isinstance(data.get("models"), list):
        normalized["models"] = [copy.deepcopy(item) for item in data["models"] if isinstance(item, dict)]
    if isinstance(data.get("active_chat_id"), str):
        normalized["active_chat_id"] = data["active_chat_id"]
    if isinstance(data.get("active_embedding_id"), str):
        normalized["active_embedding_id"] = data["active_embedding_id"]
    if isinstance(data.get("mcp_servers"), list):
        normalized["mcp_servers"] = [copy.deepcopy(item) for item in data["mcp_servers"] if isinstance(item, dict)]
    if isinstance(data.get("disabled_skills"), list):
        normalized["disabled_skills"] = [str(item) for item in data["disabled_skills"]]
    return normalized


class ConfigStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._data = self._load()

    def _load(self) -> dict:
        if not self.path.exists():
            return default_config()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
            if not isinstance(raw, dict):
                raise ValueError("配置文件顶层必须是 JSON 对象")
            return normalize_config(raw)
        except Exception as exc:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            backup = self.path.with_name(self.path.name + f".corrupt-{stamp}")
            try:
                os.replace(self.path, backup)
                LOGGER.warning("配置文件损坏，已备份到 %s：%s", backup, exc)
            except OSError:
                LOGGER.warning("配置文件损坏且无法备份：%s", exc)
            return default_config()

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + f".{uuid.uuid4().hex}.tmp")
        serialized = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        last_error: OSError | None = None
        for attempt in range(5):
            try:
                with temporary.open("w", encoding="utf-8", newline="\n") as handle:
                    handle.write(serialized)
                os.replace(temporary, self.path)
                return
            except OSError as exc:
                last_error = exc
                time.sleep(0.05 * (attempt + 1))
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise AppError(f"无法保存数据文件：{last_error}", 500)

    def read(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._data)

    def mutate(self, callback: Callable[[dict], Any]) -> Any:
        with self._lock:
            data = copy.deepcopy(self._data)
            result = callback(data)
            normalized = normalize_config(data)
            self._write(normalized)
            self._data = normalized
            return copy.deepcopy(result)

    def replace(self, data: dict) -> None:
        with self._lock:
            normalized = normalize_config(data)
            self._write(normalized)
            self._data = normalized


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

