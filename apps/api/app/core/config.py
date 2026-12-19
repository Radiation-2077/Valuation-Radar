from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.data.policies import RetryPolicy, SnapshotLimits

PROJECT_ROOT = Path(__file__).resolve().parents[4]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "估值雷达 API"
    app_env: str = "development"
    api_prefix: str = "/api/v1"
    database_url: str = f"sqlite:///{PROJECT_ROOT / 'storage' / 'app.db'}"
    timezone: str = "Asia/Shanghai"
    deepseek_model: str = "deepseek-flash"
    deepseek_judgment_model: str = "deepseek-flash"
    deepseek_api_key: SecretStr | None = None
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_chat_timeout_seconds: int = Field(default=120, gt=0, le=600)
    deepseek_judgment_timeout_seconds: int = Field(default=300, gt=0, le=1_200)
    deepseek_judgment_max_tokens: int = Field(
        default=16_384,
        gt=0,
        le=32_768,
    )
    deepseek_chat_context_max_tokens: int = Field(default=16_000, gt=0)
    deepseek_usd_cny_rate: float = Field(default=7.1, gt=0)
    valuation_llm_enabled: bool = True
    force_judgment: bool = False
    valuation_auto_retry_attempts: int = Field(default=2, ge=0, le=5)
    valuation_auto_retry_backoff_seconds: float = Field(
        default=2.0,
        ge=0,
        le=30,
    )
    snapshot_max_response_bytes: int = Field(default=65_536, gt=0)
    snapshot_max_decompressed_bytes: int = Field(default=65_536, gt=0)
    financial_max_response_bytes: int = Field(default=2_097_152, gt=0)
    financial_max_decompressed_bytes: int = Field(default=2_097_152, gt=0)
    business_max_response_bytes: int = Field(default=2_097_152, gt=0)
    business_max_decompressed_bytes: int = Field(default=2_097_152, gt=0)
    bank_disclosure_max_response_bytes: int = Field(default=3_500_000, gt=0)
    bank_disclosure_max_decompressed_bytes: int = Field(default=3_500_000, gt=0)
    snapshot_max_total_run_bytes: int = Field(default=8_388_608, gt=0)
    snapshot_snippet_bytes: int = Field(default=8_192, ge=0)
    snapshot_retention_days: int = Field(default=365, gt=0)
    quote_retry_max_attempts: int = Field(default=2, ge=1, le=5)
    quote_retry_backoff_seconds: list[float] = Field(
        default_factory=lambda: [0.5, 1.5]
    )
    judgment_context_max_tokens: int = Field(default=12_000, gt=0)
    section_evidence_max_tokens: int = Field(default=4_000, gt=0)
    narrative_context_max_tokens: int = Field(default=4_000, gt=0)
    frontend_dist: Path = PROJECT_ROOT / "apps" / "web" / "dist"
    storage_root: Path = PROJECT_ROOT / "storage"

    @property
    def ai_model_name(self) -> str:
        return self.deepseek_judgment_model

    @field_validator("storage_root")
    @classmethod
    def resolve_storage_root(cls, value: Path) -> Path:
        path = value.expanduser()
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        return path.resolve()

    @property
    def staging_dir(self) -> Path:
        return self.storage_root / "staging"

    @property
    def common_dir(self) -> Path:
        return self.storage_root / "common"

    @property
    def snapshot_limits(self) -> SnapshotLimits:
        return SnapshotLimits(
            max_response_bytes=self.snapshot_max_response_bytes,
            max_decompressed_bytes=self.snapshot_max_decompressed_bytes,
            max_total_run_snapshot_bytes=self.snapshot_max_total_run_bytes,
            snapshot_snippet_bytes=self.snapshot_snippet_bytes,
            snapshot_retention_days=self.snapshot_retention_days,
        )

    @property
    def financial_snapshot_limits(self) -> SnapshotLimits:
        return SnapshotLimits(
            max_response_bytes=self.financial_max_response_bytes,
            max_decompressed_bytes=self.financial_max_decompressed_bytes,
            max_total_run_snapshot_bytes=self.snapshot_max_total_run_bytes,
            snapshot_snippet_bytes=self.snapshot_snippet_bytes,
            snapshot_retention_days=self.snapshot_retention_days,
        )

    @property
    def business_snapshot_limits(self) -> SnapshotLimits:
        return SnapshotLimits(
            max_response_bytes=self.business_max_response_bytes,
            max_decompressed_bytes=self.business_max_decompressed_bytes,
            max_total_run_snapshot_bytes=self.snapshot_max_total_run_bytes,
            snapshot_snippet_bytes=self.snapshot_snippet_bytes,
            snapshot_retention_days=self.snapshot_retention_days,
        )

    @property
    def bank_disclosure_snapshot_limits(self) -> SnapshotLimits:
        return SnapshotLimits(
            max_response_bytes=self.bank_disclosure_max_response_bytes,
            max_decompressed_bytes=self.bank_disclosure_max_decompressed_bytes,
            max_total_run_snapshot_bytes=self.snapshot_max_total_run_bytes,
            snapshot_snippet_bytes=self.snapshot_snippet_bytes,
            snapshot_retention_days=self.snapshot_retention_days,
        )

    @property
    def quote_retry_policy(self) -> RetryPolicy:
        return RetryPolicy(
            max_attempts=self.quote_retry_max_attempts,
            backoff_seconds=tuple(self.quote_retry_backoff_seconds),
        )

    def ensure_storage(self) -> None:
        for path in (
            self.storage_root,
            self.staging_dir,
            self.storage_root / "backups",
            self.storage_root / "common",
            self.storage_root / "logs",
            self.storage_root / "private",
            self.storage_root / "source_snapshots",
        ):
            path.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    return Settings()
