from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SnapshotLimits:
    max_response_bytes: int = 65_536
    max_decompressed_bytes: int = 65_536
    max_total_run_snapshot_bytes: int = 2_097_152
    snapshot_snippet_bytes: int = 8_192
    snapshot_retention_days: int = 365

    def __post_init__(self) -> None:
        values = {
            "max_response_bytes": self.max_response_bytes,
            "max_decompressed_bytes": self.max_decompressed_bytes,
            "max_total_run_snapshot_bytes": self.max_total_run_snapshot_bytes,
            "snapshot_retention_days": self.snapshot_retention_days,
        }
        for name, value in values.items():
            if value < 1:
                raise ValueError(f"{name} must be positive")
        if self.snapshot_snippet_bytes < 0:
            raise ValueError("snapshot_snippet_bytes cannot be negative")


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 2
    backoff_seconds: tuple[float, ...] = (0.5, 1.5)

    def __post_init__(self) -> None:
        if not 1 <= self.max_attempts <= 5:
            raise ValueError("max_attempts must be between 1 and 5")
        if len(self.backoff_seconds) < self.max_attempts - 1:
            raise ValueError("backoff_seconds must cover every retry")
        if any(value < 0 for value in self.backoff_seconds):
            raise ValueError("backoff_seconds cannot contain negative values")


DEFAULT_QUOTE_LIMITS = SnapshotLimits()
DEFAULT_QUOTE_RETRY = RetryPolicy()

