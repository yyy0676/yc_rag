import copy
import re
import uuid
from urllib.parse import urlparse

from .config import ConfigStore, utc_now
from .errors import NotFoundError, ValidationError


MODEL_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def mask_api_key(api_key: str) -> str:
    if not api_key:
        return ""
    if len(api_key) <= 4:
        return "****"
    return "****" + api_key[-4:]


def public_model(model: dict) -> dict:
    public = copy.deepcopy(model)
    raw_key = str(public.get("api_key") or "")
    public["api_key"] = mask_api_key(raw_key)
    public["has_api_key"] = bool(raw_key)
    return public


def validate_base_url(value: str) -> str:
    base_url = str(value or "").strip().rstrip("/")
    parsed = urlparse(base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValidationError("Base URL 必须是有效的 http:// 或 https:// 地址，例如 https://api.deepseek.com/v1。")
    if parsed.username or parsed.password:
        raise ValidationError("Base URL 中不要包含用户名或密码。")
    if parsed.fragment or parsed.query:
        raise ValidationError("Base URL 中不要包含查询参数或 # 片段。")
    return base_url


def _repair_active_ids(data: dict) -> None:
    models = data.get("models") or []
    chat_ids = {model.get("id") for model in models if model.get("kind") == "chat"}
    embedding_ids = {model.get("id") for model in models if model.get("kind") == "embedding"}
    if data.get("active_chat_id") not in chat_ids:
        data["active_chat_id"] = None
    if data.get("active_embedding_id") not in embedding_ids:
        data["active_embedding_id"] = None


class ModelService:
    def __init__(self, config_store: ConfigStore) -> None:
        self.config_store = config_store

    def list_public(self) -> dict:
        data = self.config_store.read()
        return {
            "models": [public_model(model) for model in data.get("models", [])],
            "active_chat_id": data.get("active_chat_id"),
            "active_embedding_id": data.get("active_embedding_id"),
        }

    def get_raw(self, model_id: str) -> dict | None:
        for model in self.config_store.read().get("models", []):
            if model.get("id") == model_id:
                return model
        return None

    def get_active(self, kind: str) -> dict | None:
        data = self.config_store.read()
        active_id = data.get("active_chat_id") if kind == "chat" else data.get("active_embedding_id")
        if not active_id:
            return None
        for model in data.get("models", []):
            if model.get("id") == active_id and model.get("kind") == kind:
                return model
        return None

    def get_active_chat(self) -> dict | None:
        return self.get_active("chat")

    def get_active_embedding(self) -> dict | None:
        return self.get_active("embedding")

    def save(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise ValidationError("请求格式不正确，应为 JSON 对象。")
        supplied_id = payload.get("id")
        supplied_id = str(supplied_id).strip() if supplied_id not in (None, "") else ""
        if supplied_id and not MODEL_ID_PATTERN.match(supplied_id):
            raise ValidationError("模型 id 只能包含字母、数字、点、下划线和连字符，且不超过 64 个字符。")

        def apply(data: dict) -> dict:
            models = data.setdefault("models", [])
            existing = next((model for model in models if model.get("id") == supplied_id), None) if supplied_id else None
            model_id = existing["id"] if existing else (supplied_id or self._new_id(models))
            merged = copy.deepcopy(existing) if existing else {
                "id": model_id,
                "created_at": utc_now(),
            }
            if existing:
                for field in ("display_name", "kind", "base_url", "model", "api_key"):
                    if field in payload:
                        merged[field] = payload[field]
            else:
                merged["display_name"] = payload.get("display_name", payload.get("name", ""))
                merged["kind"] = payload.get("kind", "chat")
                merged["base_url"] = payload.get("base_url", "")
                merged["model"] = payload.get("model", "")
                merged["api_key"] = payload.get("api_key", "")

            display_name = str(merged.get("display_name") or "").strip()
            if not display_name:
                raise ValidationError("请填写模型显示名称。")
            if len(display_name) > 80:
                raise ValidationError("模型显示名称不能超过 80 个字符。")
            kind = str(merged.get("kind") or "chat").strip()
            if kind not in {"chat", "embedding"}:
                raise ValidationError("模型类型只能是 chat 或 embedding。")
            base_url = validate_base_url(str(merged.get("base_url") or ""))
            model_name = str(merged.get("model") or "").strip()
            if not model_name:
                raise ValidationError("请填写模型名称（model）。")

            existing_key = str(existing.get("api_key") or "") if existing else ""
            incoming_key = merged.get("api_key")
            if existing and (
                incoming_key is None
                or str(incoming_key).strip() == ""
                or str(incoming_key).strip() == mask_api_key(existing_key)
            ):
                api_key = existing_key
            else:
                api_key = str(incoming_key or "").strip()

            merged.update(
                {
                    "id": model_id,
                    "display_name": display_name,
                    "kind": kind,
                    "base_url": base_url,
                    "api_key": api_key,
                    "model": model_name,
                    "updated_at": utc_now(),
                }
            )
            if existing:
                models[models.index(existing)] = merged
            else:
                models.append(merged)
            _repair_active_ids(data)
            active_field = "active_chat_id" if kind == "chat" else "active_embedding_id"
            if data.get(active_field) is None:
                data[active_field] = model_id
            return {"id": model_id}

        result = self.config_store.mutate(apply)
        raw_model = self.get_raw(result["id"])
        return public_model(raw_model or {})

    def _new_id(self, models: list[dict]) -> str:
        existing = {model.get("id") for model in models}
        while True:
            candidate = "mdl_" + uuid.uuid4().hex[:10]
            if candidate not in existing:
                return candidate

    def delete(self, model_id: str) -> None:
        def apply(data: dict) -> None:
            models = data.setdefault("models", [])
            remaining = [model for model in models if model.get("id") != model_id]
            if len(remaining) == len(models):
                raise NotFoundError("模型不存在或已被删除。")
            data["models"] = remaining
            _repair_active_ids(data)

        self.config_store.mutate(apply)

    def activate(self, model_id: str) -> dict:
        def apply(data: dict) -> None:
            target = next((model for model in data.get("models", []) if model.get("id") == model_id), None)
            if not target:
                raise NotFoundError("模型不存在或已被删除。")
            if target.get("kind") == "chat":
                data["active_chat_id"] = model_id
            else:
                data["active_embedding_id"] = model_id

        self.config_store.mutate(apply)
        raw_model = self.get_raw(model_id)
        return public_model(raw_model or {})

    def resolve_test_config(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise ValidationError("请求格式不正确，应为 JSON 对象。")
        supplied_id = str(payload.get("id") or "").strip()
        existing = self.get_raw(supplied_id) if supplied_id else None
        if supplied_id and existing is None and not (payload.get("base_url") and payload.get("model")):
            raise NotFoundError("模型不存在或已被删除。")
        merged = copy.deepcopy(existing) if existing else {"kind": "chat", "display_name": "连接测试"}
        for field in ("display_name", "kind", "base_url", "model"):
            if payload.get(field) not in (None, ""):
                merged[field] = payload[field]
        existing_key = str(existing.get("api_key") or "") if existing else ""
        incoming_key = payload.get("api_key")
        if incoming_key not in (None, "") and str(incoming_key).strip() not in ("", mask_api_key(existing_key)):
            merged["api_key"] = str(incoming_key).strip()
        elif existing_key:
            merged["api_key"] = existing_key
        else:
            merged["api_key"] = ""
        display_name = str(merged.get("display_name") or "连接测试").strip()
        kind = str(merged.get("kind") or "chat").strip()
        if kind not in {"chat", "embedding"}:
            raise ValidationError("模型类型只能是 chat 或 embedding。")
        base_url = validate_base_url(str(merged.get("base_url") or ""))
        model_name = str(merged.get("model") or "").strip()
        if not model_name:
            raise ValidationError("请填写模型名称（model）。")
        merged.update(
            {
                "id": supplied_id or (existing or {}).get("id") or "test",
                "display_name": display_name,
                "kind": kind,
                "base_url": base_url,
                "model": model_name,
                "api_key": str(merged.get("api_key") or ""),
            }
        )
        return merged
