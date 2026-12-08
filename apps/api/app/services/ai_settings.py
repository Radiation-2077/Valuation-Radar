from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.config import Settings

DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEEPSEEK_MODELS = ("deepseek-flash", "deepseek-v4-pro")
DEFAULT_DEEPSEEK_MODEL = "deepseek-flash"


class AISettingsError(ValueError):
    pass


@dataclass(frozen=True)
class DeepSeekRuntimeConfig:
    base_url: str
    model: str
    token: str | None
    managed_by: str
    updated_at: datetime | None

    @property
    def configured(self) -> bool:
        return bool(self.token)


def deepseek_settings_path(settings: Settings) -> Path:
    return settings.storage_root / "private" / "deepseek.json"


def load_deepseek_runtime(settings: Settings) -> DeepSeekRuntimeConfig:
    stored = _read_stored_settings(settings)
    model = str(stored.get("model") or settings.deepseek_model)
    if model not in DEEPSEEK_MODELS:
        model = DEFAULT_DEEPSEEK_MODEL
    stored_token = str(stored.get("token") or "").strip()
    environment_token = (
        settings.deepseek_api_key.get_secret_value().strip()
        if settings.deepseek_api_key is not None
        else ""
    )
    token = stored_token or environment_token or None
    managed_by = "panel" if stored_token else ("environment" if environment_token else "none")
    raw_updated_at = stored.get("updated_at")
    updated_at = (
        datetime.fromisoformat(str(raw_updated_at))
        if isinstance(raw_updated_at, str) and raw_updated_at
        else None
    )
    return DeepSeekRuntimeConfig(
        base_url=str(stored.get("base_url") or settings.deepseek_base_url).rstrip("/"),
        model=model,
        token=token,
        managed_by=managed_by,
        updated_at=updated_at,
    )


def save_deepseek_runtime(
    settings: Settings,
    *,
    model: str,
    token: str | None,
    clear_token: bool = False,
) -> DeepSeekRuntimeConfig:
    if model not in DEEPSEEK_MODELS:
        raise AISettingsError(f"unsupported DeepSeek model: {model}")
    path = deepseek_settings_path(settings)
    stored = _read_stored_settings(settings)
    if clear_token:
        stored.pop("token", None)
    elif token is not None and token.strip():
        stored["token"] = token.strip()
    stored.update(
        {
            "schema_version": "1.0",
            "provider": "deepseek",
            "base_url": DEEPSEEK_BASE_URL,
            "model": model,
            "updated_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
        }
    )
    _write_private_json(path, stored)
    return load_deepseek_runtime(settings)


def public_deepseek_settings(settings: Settings) -> dict[str, Any]:
    runtime = load_deepseek_runtime(settings)
    return {
        "provider": "deepseek",
        "base_url": runtime.base_url,
        "model": runtime.model,
        "configured": runtime.configured,
        "token_hint": _token_hint(runtime.token),
        "managed_by": runtime.managed_by,
        "updated_at": runtime.updated_at,
    }


def _read_stored_settings(settings: Settings) -> dict[str, Any]:
    path = deepseek_settings_path(settings)
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _write_private_json(path: Path, payload: dict[str, Any]) -> None:
    directory = path.parent
    directory.mkdir(parents=True, exist_ok=True)
    directory.chmod(0o700)
    content = (
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n"
    )
    descriptor, temporary_name = tempfile.mkstemp(
        dir=directory,
        prefix=f".{path.name}.",
        suffix=".tmp",
        text=True,
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        temporary_path.chmod(0o600)
        temporary_path.replace(path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


def _token_hint(token: str | None) -> str:
    if not token:
        return ""
    if len(token) <= 8:
        return "••••••••"
    return f"••••{token[-4:]}"
