from __future__ import annotations

import stat
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import app
from app.services.ai_settings import deepseek_settings_path


def test_deepseek_token_panel_never_returns_full_token(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(_env_file=None, storage_root=tmp_path / "storage")
    monkeypatch.setattr(
        "app.api.v1.router.get_settings",
        lambda: settings,
    )
    client = TestClient(app)

    empty = client.get("/api/v1/ai-settings/deepseek")
    assert empty.status_code == 200
    assert empty.json()["configured"] is False
    assert empty.json()["managed_by"] == "none"
    assert empty.json()["judgment_model"] == "deepseek-flash"

    saved = client.patch(
        "/api/v1/ai-settings/deepseek",
        json={
            "model": "deepseek-flash",
            "judgment_model": "deepseek-v4-pro",
            "token": "sk-test-deepseek-token-1234",
        },
    )
    assert saved.status_code == 200
    payload = saved.json()
    assert payload["configured"] is True
    assert payload["managed_by"] == "panel"
    assert payload["judgment_model"] == "deepseek-v4-pro"
    assert payload["token_hint"] == "••••1234"
    assert "sk-test" not in saved.text

    path = deepseek_settings_path(settings)
    assert path.is_file()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    cleared = client.patch(
        "/api/v1/ai-settings/deepseek",
        json={
            "model": "deepseek-v4-pro",
            "judgment_model": "deepseek-flash",
            "clear_token": True,
        },
    )
    assert cleared.status_code == 200
    assert cleared.json()["configured"] is False
    assert cleared.json()["model"] == "deepseek-v4-pro"
    assert cleared.json()["judgment_model"] == "deepseek-flash"
    assert cleared.json()["token_hint"] == ""
