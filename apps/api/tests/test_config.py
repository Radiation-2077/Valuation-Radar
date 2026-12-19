from pathlib import Path

from app.core.config import PROJECT_ROOT, Settings


def test_relative_storage_root_resolves_from_project_root() -> None:
    settings = Settings(storage_root=Path("relative-storage"))

    assert settings.storage_root == (PROJECT_ROOT / "relative-storage").resolve()
    assert settings.staging_dir.is_absolute()


def test_valuation_settings_have_no_legacy_mode_switch() -> None:
    settings = Settings(_env_file=None)

    assert settings.valuation_llm_enabled is True
    assert settings.force_judgment is False
    assert settings.deepseek_judgment_model == "deepseek-flash"
    assert settings.deepseek_judgment_timeout_seconds == 300
    assert settings.deepseek_judgment_max_tokens == 16_384
    assert not hasattr(settings, "valuation_pipeline_mode")
    assert not hasattr(settings, "shadow_llm_enabled")
    assert not hasattr(settings, "codex_binary")


def test_snapshot_and_retry_policy_settings_are_typed() -> None:
    settings = Settings(
        snapshot_max_response_bytes=128,
        snapshot_max_decompressed_bytes=256,
        financial_max_response_bytes=2048,
        financial_max_decompressed_bytes=4096,
        bank_disclosure_max_response_bytes=8192,
        bank_disclosure_max_decompressed_bytes=16384,
        snapshot_max_total_run_bytes=1024,
        snapshot_snippet_bytes=32,
        snapshot_retention_days=30,
        quote_retry_max_attempts=3,
        quote_retry_backoff_seconds=[0.1, 0.2],
        judgment_context_max_tokens=9000,
        deepseek_judgment_timeout_seconds=420,
        deepseek_judgment_max_tokens=20_000,
    )

    assert settings.snapshot_limits.max_response_bytes == 128
    assert settings.snapshot_limits.max_total_run_snapshot_bytes == 1024
    assert settings.financial_snapshot_limits.max_response_bytes == 2048
    assert settings.financial_snapshot_limits.max_decompressed_bytes == 4096
    assert settings.bank_disclosure_snapshot_limits.max_response_bytes == 8192
    assert settings.bank_disclosure_snapshot_limits.max_decompressed_bytes == 16384
    assert settings.quote_retry_policy.max_attempts == 3
    assert settings.quote_retry_policy.backoff_seconds == (0.1, 0.2)
    assert settings.judgment_context_max_tokens == 9000
    assert settings.deepseek_judgment_timeout_seconds == 420
    assert settings.deepseek_judgment_max_tokens == 20_000
