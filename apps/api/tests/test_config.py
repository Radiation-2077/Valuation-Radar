from pathlib import Path

from app.core.config import PROJECT_ROOT, Settings


def test_relative_storage_root_resolves_from_project_root() -> None:
    settings = Settings(storage_root=Path("relative-storage"))

    assert settings.storage_root == (PROJECT_ROOT / "relative-storage").resolve()
    assert settings.staging_dir.is_absolute()


def test_pipeline_mode_defaults_to_legacy_and_allows_shadow_and_new() -> None:
    assert Settings(_env_file=None).valuation_pipeline_mode == "legacy"
    assert Settings(_env_file=None).shadow_llm_enabled is False
    assert Settings(_env_file=None).shadow_force_judgment is False
    assert Settings(_env_file=None).shadow_supplemental_refresh_enabled is False
    assert (
        Settings(
            _env_file=None,
            valuation_pipeline_mode="shadow",
        ).valuation_pipeline_mode
        == "shadow"
    )
    assert (
        Settings(
            _env_file=None,
            valuation_pipeline_mode="new",
        ).valuation_pipeline_mode
        == "new"
    )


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
