from __future__ import annotations

from enum import StrEnum
from typing import Any


class ErrorCode(StrEnum):
    NETWORK_UNAVAILABLE = "network_unavailable"
    SOURCE_TIMEOUT = "source_timeout"
    ADAPTER_UNAVAILABLE = "adapter_unavailable"
    ADAPTER_EXECUTION_ERROR = "adapter_execution_error"
    ADAPTER_OUTPUT_CONTRACT_ERROR = "adapter_output_contract_error"
    HTTP_4XX = "http_4xx"
    HTTP_5XX = "http_5xx"
    RATE_LIMITED = "rate_limited"
    EMPTY_RESPONSE = "empty_response"
    HTML_ERROR_PAGE = "html_error_page"
    CONTENT_DECODE_ERROR = "content_decode_error"
    RESPONSE_SCHEMA_CHANGED = "response_schema_changed"
    INCOMPLETE_BATCH = "incomplete_batch"
    INVALID_OBSERVATION_TIME = "invalid_observation_time"
    STALE_DATA = "stale_data"
    CROSSCHECK_MISSING = "crosscheck_missing"
    SOURCE_CONFLICT = "source_conflict"
    SNAPSHOT_INTEGRITY_ERROR = "snapshot_integrity_error"
    RESPONSE_TOO_LARGE = "response_too_large"
    SKIPPED_DEGRADED_ADAPTER = "skipped_degraded_adapter"


RETRYABLE_ERROR_CODES = frozenset(
    {
        ErrorCode.NETWORK_UNAVAILABLE,
        ErrorCode.SOURCE_TIMEOUT,
        ErrorCode.HTTP_5XX,
        ErrorCode.RATE_LIMITED,
        ErrorCode.EMPTY_RESPONSE,
        ErrorCode.CONTENT_DECODE_ERROR,
    }
)


class ValuationDataError(RuntimeError):
    def __init__(
        self,
        error_code: ErrorCode,
        message: str,
        *,
        retryable: bool | None = None,
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.retryable = is_retryable(error_code) if retryable is None else retryable
        self.context = dict(context or {})


class ResponseTooLarge(ValuationDataError):
    def __init__(self, message: str, *, limit: int, observed_bytes: int) -> None:
        super().__init__(
            ErrorCode.RESPONSE_TOO_LARGE,
            message,
            retryable=False,
            context={"limit": limit, "observed_bytes": observed_bytes},
        )
        self.limit = limit
        self.observed_bytes = observed_bytes


class SnapshotIntegrityError(ValuationDataError):
    def __init__(self, message: str, *, storage_path: str) -> None:
        super().__init__(
            ErrorCode.SNAPSHOT_INTEGRITY_ERROR,
            message,
            retryable=False,
            context={"storage_path": storage_path},
        )
        self.storage_path = storage_path


def is_retryable(error_code: ErrorCode) -> bool:
    return error_code in RETRYABLE_ERROR_CODES

