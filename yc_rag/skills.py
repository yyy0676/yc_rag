import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import uuid
import zipfile
from pathlib import Path

from .config import ConfigStore
from .errors import AppError, ConflictError, NotFoundError, ToolExecutionError, ValidationError
from .tools import skill_tool_name


ALLOWED_FRONTMATTER_KEYS = {"name", "description", "slash", "version", "entry"}
MAX_SKILL_ZIP_FILES = 200
MAX_SKILL_ZIP_BYTES = 20 * 1024 * 1024
WINDOWS_RESERVED_NAMES = {
    "con", "prn", "aux", "nul",
    *(f"com{index}" for index in range(1, 10)),
    *(f"lpt{index}" for index in range(1, 10)),
}


def skill_command(entry_path: Path) -> list[str]:
    if not getattr(sys, "frozen", False):
        return [sys.executable, str(entry_path)]
    interpreter = str(os.environ.get("YC_RAG_PYTHON") or "").strip() or shutil.which("python")
    if interpreter:
        return [interpreter, str(entry_path)]
    return [sys.executable, "--run-skill", str(entry_path)]


class SkillExecutionError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        quote = value[0]
        inner = value[1:-1]
        if quote == '"':
            try:
                parsed = json.loads(value)
                return parsed if isinstance(parsed, str) else inner
            except json.JSONDecodeError:
                return inner
        return inner.replace("''", "'")
    return value


def parse_skill_document(text: str) -> tuple[dict[str, str], str]:
    raw = str(text).lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = raw.split("\n")
    if not lines or lines[0].strip() != "---":
        raise ValueError("SKILL.md 必须以 --- 开头的 frontmatter 起始")
    closing = next((index for index in range(1, len(lines)) if lines[index].strip() == "---"), None)
    if closing is None:
        raise ValueError("SKILL.md 的 frontmatter 缺少结束的 ---")
    fields: dict[str, str] = {}
    for index in range(1, closing):
        line = lines[index]
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if ":" not in line:
            raise ValueError(f"frontmatter 第 {index + 1} 行缺少冒号")
        key, value = line.split(":", 1)
        key = key.strip()
        if not key:
            raise ValueError(f"frontmatter 第 {index + 1} 行缺少字段名")
        fields[key] = _unquote(value)
    body = "\n".join(lines[closing + 1 :]).strip()
    return fields, body


def _safe_directory_name(value: str) -> str | None:
    candidate = str(value).strip()
    if not candidate or len(candidate) > 60 or candidate.startswith(".") or candidate.endswith((" ", ".")):
        return None
    if any(character in '<>:"/\\|?*' or ord(character) < 32 for character in candidate):
        return None
    stem = candidate.split(".", 1)[0].lower()
    if stem in WINDOWS_RESERVED_NAMES:
        return None
    return candidate


def _slug_directory_name(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(value).lower()).strip("-")[:40]
    if slug and slug not in WINDOWS_RESERVED_NAMES:
        return slug
    digest = hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:8]
    return "skill-" + digest


def _safe_zip_member(name: str) -> list[str]:
    normalized = name.replace("\\", "/")
    if "\x00" in normalized or normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        raise ValidationError("ZIP 中包含不安全的绝对路径，已拒绝安装。")
    parts = [part for part in normalized.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise ValidationError("ZIP 中包含路径穿越条目，已拒绝安装。")
    return parts


class SkillManager:
    def __init__(self, skills_dir: Path, config_store: ConfigStore) -> None:
        self.skills_dir = Path(skills_dir)
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        self.config_store = config_store
        self._lock = threading.RLock()

    def _disabled_ids(self) -> set[str]:
        return set(self.config_store.read().get("disabled_skills", []))

    def _parse_skill(self, directory: Path, disabled: set[str]) -> dict:
        skill_file = directory / "SKILL.md"
        raw_text = skill_file.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
        fields, body = parse_skill_document(raw_text)
        name = str(fields.get("name") or "").strip()
        description = str(fields.get("description") or "").strip()
        if not name:
            raise ValueError("frontmatter 缺少 name")
        if not description:
            raise ValueError("frontmatter 缺少 description")
        version = str(fields.get("version") or "1.0.0").strip() or "1.0.0"
        slash = str(fields.get("slash") or "").strip() or "/" + directory.name
        if not slash.startswith("/"):
            slash = "/" + slash
        if slash == "/" or any(character.isspace() for character in slash) or len(slash) > 80:
            raise ValueError("slash 必须是以 / 开头且不含空白字符的名称")
        entry_value = str(fields.get("entry") or "").strip()
        entry_path: Path | None = None
        entry_relative: str | None = None
        if entry_value:
            entry_candidate = Path(entry_value)
            if entry_candidate.is_absolute() or any(part == ".." for part in entry_candidate.parts):
                raise ValueError("entry 必须是技能目录内的相对路径，不能包含 ..")
            resolved = (directory / entry_candidate).resolve()
            root = directory.resolve()
            if not resolved.is_relative_to(root) or resolved == root:
                raise ValueError("entry 必须位于技能目录内部")
            if resolved.suffix.lower() != ".py":
                raise ValueError("entry 必须指向 .py 脚本")
            if not resolved.is_file():
                raise ValueError(f"entry 脚本不存在：{entry_value}")
            entry_path = resolved
            entry_relative = entry_candidate.as_posix()
        if not entry_path and not body:
            raise ValueError("提示词型技能必须在 SKILL.md 中提供正文")
        enabled = directory.name not in disabled
        return {
            "id": directory.name,
            "directory": directory.resolve(),
            "name": name[:120],
            "description": description[:1000],
            "slash": slash,
            "version": version[:40],
            "entry": entry_relative,
            "entry_path": entry_path,
            "body": body,
            "content": raw_text,
            "kind": "script" if entry_path else "prompt",
            "enabled": enabled,
            "tool_name": skill_tool_name(directory.name),
        }

    def discover(self) -> tuple[list[dict], list[dict]]:
        disabled = self._disabled_ids()
        skills: list[dict] = []
        errors: list[dict] = []
        seen_slashes: dict[str, str] = {}
        try:
            directories = sorted(
                (entry for entry in self.skills_dir.iterdir() if entry.is_dir() and not entry.name.startswith(".")),
                key=lambda entry: entry.name,
            )
        except OSError:
            return [], []
        for directory in directories:
            skill_file = directory / "SKILL.md"
            if not skill_file.is_file():
                continue
            try:
                skill = self._parse_skill(directory, disabled)
            except Exception as exc:
                errors.append({"directory": directory.name, "error": str(exc)})
                continue
            if skill["slash"] in seen_slashes:
                errors.append(
                    {
                        "directory": directory.name,
                        "error": f"slash {skill['slash']} 与技能 {seen_slashes[skill['slash']]} 冲突",
                    }
                )
                continue
            seen_slashes[skill["slash"]] = directory.name
            skills.append(skill)
        return skills, errors

    @staticmethod
    def _public_skill(skill: dict, *, detail: bool = False) -> dict:
        public = {
            "id": skill["id"],
            "name": skill["name"],
            "description": skill["description"],
            "slash": skill["slash"],
            "version": skill["version"],
            "entry": skill["entry"],
            "kind": skill["kind"],
            "enabled": skill["enabled"],
            "tool_name": skill["tool_name"],
        }
        if detail:
            public["content"] = skill["content"]
            public["body"] = skill["body"]
        return public

    def list_public(self) -> dict:
        skills, errors = self.discover()
        return {"skills": [self._public_skill(skill) for skill in skills], "errors": errors}

    def _require_directory(self, skill_id: str) -> Path:
        if not isinstance(skill_id, str) or not skill_id or skill_id in {".", ".."}:
            raise NotFoundError("技能不存在。")
        if skill_id.startswith(".") or any(separator in skill_id for separator in ("/", "\\", "\x00")):
            raise NotFoundError("技能不存在。")
        root = self.skills_dir.resolve()
        target = self.skills_dir / skill_id
        if target.is_symlink():
            raise NotFoundError("技能不存在。")
        resolved = target.resolve()
        if resolved.parent != root or not resolved.is_dir() or not (resolved / "SKILL.md").is_file():
            raise NotFoundError("技能不存在。")
        return resolved

    def find_skill(self, skill_id: str) -> dict:
        skills, _errors = self.discover()
        for skill in skills:
            if skill["id"] == skill_id:
                return skill
        directory = self._require_directory(skill_id)
        try:
            return self._parse_skill(directory, self._disabled_ids())
        except Exception as exc:
            raise AppError(f"技能 {skill_id} 的 SKILL.md 无效：{exc}", 400) from exc

    def get_public(self, skill_id: str) -> dict:
        return self._public_skill(self.find_skill(skill_id), detail=True)

    def find_enabled_by_slash(self, slash: str) -> dict | None:
        skills, _errors = self.discover()
        for skill in skills:
            if skill["enabled"] and skill["slash"] == slash:
                return skill
        return None

    def set_enabled(self, skill_id: str, enabled: bool) -> dict:
        if not isinstance(enabled, bool):
            raise ValidationError("enabled 必须是布尔值。")
        directory = self._require_directory(skill_id)
        skill = self._parse_skill(directory, set())
        if enabled:
            existing, _errors = self.discover()
            for other in existing:
                if other["id"] != skill_id and other["enabled"] and other["slash"] == skill["slash"]:
                    raise ConflictError(f"slash {skill['slash']} 已被技能 {other['id']} 使用，无法同时启用。")

        def apply(data: dict) -> None:
            disabled = [item for item in data.get("disabled_skills", []) if item != skill_id]
            if not enabled:
                disabled.append(skill_id)
            data["disabled_skills"] = disabled

        self.config_store.mutate(apply)
        return self._public_skill(self.find_skill(skill_id))

    def delete(self, skill_id: str) -> None:
        with self._lock:
            directory = self._require_directory(skill_id)
            if directory == self.skills_dir.resolve() or directory.parent != self.skills_dir.resolve():
                raise NotFoundError("技能不存在。")
            try:
                shutil.rmtree(directory)
            except OSError as exc:
                raise AppError(f"删除技能失败：{exc}", 500) from exc
            self.config_store.mutate(
                lambda data: data.__setitem__(
                    "disabled_skills", [item for item in data.get("disabled_skills", []) if item != skill_id]
                )
            )

    def install_zip(self, data: bytes) -> dict:
        if not data:
            raise ValidationError("上传的 ZIP 文件为空。")
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except (zipfile.BadZipFile, OSError) as exc:
            raise ValidationError("上传的文件不是有效的 ZIP 压缩包。") from exc
        with archive:
            entries: dict[str, zipfile.ZipInfo] = {}
            for info in archive.infolist():
                if info.is_dir():
                    continue
                if info.flag_bits & 0x1:
                    raise ValidationError("不支持安装加密的 ZIP 文件。")
                mode = (info.external_attr >> 16) & 0o170000
                if mode == 0o120000:
                    raise ValidationError("技能包中不允许包含符号链接。")
                parts = _safe_zip_member(info.filename)
                if not parts or parts[0] == "__MACOSX" or parts[-1] == ".DS_Store":
                    continue
                if info.file_size > MAX_SKILL_ZIP_BYTES or len(entries) >= MAX_SKILL_ZIP_FILES:
                    raise ValidationError("技能包过大或文件数量过多，无法安装。")
                entries["/".join(parts)] = info
            if not entries:
                raise ValidationError("ZIP 中没有可安装的技能文件。")
            if sum(info.file_size for info in entries.values()) > MAX_SKILL_ZIP_BYTES:
                raise ValidationError("技能包解压后超过 20 MB，无法安装。")
            prefix = ""
            if "SKILL.md" not in entries:
                roots = {name.split("/", 1)[0] for name in entries if "/" in name}
                if len(roots) != 1:
                    raise ValidationError("ZIP 根目录或唯一顶层目录中必须包含 SKILL.md。")
                prefix = next(iter(roots)) + "/"
                if not all(name.startswith(prefix) for name in entries):
                    raise ValidationError("ZIP 目录结构不符合技能包格式。")
            relative = {
                name[len(prefix) :]: info for name, info in entries.items() if name.startswith(prefix)
            }
            if "SKILL.md" not in relative:
                raise ValidationError("ZIP 中缺少 SKILL.md。")
            for name in relative:
                if not name:
                    raise ValidationError("技能包中存在无效的空路径。")
            try:
                skill_text = read_archive_member(archive, relative["SKILL.md"], MAX_SKILL_ZIP_BYTES).decode("utf-8-sig")
                fields, _body = parse_skill_document(skill_text)
            except (UnicodeDecodeError, ValueError) as exc:
                raise ValidationError(f"技能包中的 SKILL.md 无效：{exc}") from exc
            top_folder = prefix.rstrip("/")
            install_name = _safe_directory_name(top_folder) if top_folder else _safe_directory_name(fields.get("name", ""))
            if not install_name:
                install_name = _slug_directory_name(fields.get("name") or top_folder or "skill")
            with self._lock:
                existing, _errors = self.discover()
                if (self.skills_dir / install_name).exists():
                    raise ConflictError(f"同名技能已存在：{install_name}。请先删除后再安装。")
                temp_dir = self.skills_dir / f".install-{uuid.uuid4().hex}"
                temp_dir.mkdir(parents=True, exist_ok=False)
                try:
                    for relative_name, info in relative.items():
                        payload = read_archive_member(archive, info, MAX_SKILL_ZIP_BYTES)
                        target = (temp_dir / relative_name).resolve()
                        if not target.is_relative_to(temp_dir.resolve()):
                            raise ValidationError("ZIP 中包含不安全的路径条目，已拒绝安装。")
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(payload)
                    try:
                        parsed = self._parse_skill(temp_dir, set())
                    except Exception as exc:
                        raise ValidationError(f"技能校验失败：{exc}") from exc
                    for other in existing:
                        if other["slash"] == parsed["slash"]:
                            raise ConflictError(f"slash {parsed['slash']} 已被技能 {other['id']} 使用。")
                    target_dir = self.skills_dir / install_name
                    os.replace(temp_dir, target_dir)
                except Exception:
                    shutil.rmtree(temp_dir, ignore_errors=True)
                    raise
                self.config_store.mutate(
                    lambda config: config.__setitem__(
                        "disabled_skills",
                        [item for item in config.get("disabled_skills", []) if item != install_name],
                    )
                )
                return self.get_public(install_name)

    def execute(self, skill_id: str, input_text: str, timeout: float | None = None) -> str:
        skill = self.find_skill(skill_id)
        if not skill["enabled"]:
            raise SkillExecutionError(f"技能 {skill['slash']} 已停用，请先在 Skills 页面启用。")
        entry_path = skill.get("entry_path")
        if entry_path is None:
            raise SkillExecutionError(f"技能 {skill['slash']} 是提示词型技能，不能直接作为脚本执行。")
        if timeout is None:
            try:
                timeout = float(os.environ.get("YC_RAG_SKILL_TIMEOUT", "60"))
            except ValueError:
                timeout = 60.0
        timeout = max(0.1, min(float(timeout), 600.0))
        environment = os.environ.copy()
        environment["PYTHONIOENCODING"] = "utf-8"
        environment["PYTHONUTF8"] = "1"
        environment["YC_RAG_ROOT"] = str(self.skills_dir.parent.resolve())
        environment["YC_RAG_SKILL_DIR"] = str(skill["directory"])
        payload = json.dumps({"input": str(input_text)}, ensure_ascii=False)
        command = skill_command(entry_path)
        try:
            completed = subprocess.run(
                command,
                input=payload,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                cwd=str(skill["directory"]),
                env=environment,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise SkillExecutionError(f"技能 {skill['slash']} 执行超时（{timeout:g} 秒）。") from exc
        except OSError as exc:
            raise SkillExecutionError(f"技能 {skill['slash']} 启动失败：{exc}") from exc
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()
            if len(detail) > 1500:
                detail = detail[:1500] + "…"
            raise SkillExecutionError(
                f"技能 {skill['slash']} 执行失败（退出码 {completed.returncode}）：{detail or '没有错误输出'}"
            )
        output = (completed.stdout or "").strip()
        if not output:
            return "技能运行完成，但没有输出。"
        return output[:100_000]


def read_archive_member(archive: zipfile.ZipFile, info: zipfile.ZipInfo, limit: int) -> bytes:
    with archive.open(info) as handle:
        payload = handle.read(limit + 1)
    if len(payload) > limit:
        raise ValidationError(f"ZIP 条目过大：{info.filename}")
    return payload
