from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

import httpx

from app.data.errors import ErrorCode, ResponseTooLarge, is_retryable
from app.data.policies import RetryPolicy, SnapshotLimits

SENSITIVE_HEADERS = frozenset(
    {
        "authorization",
        "cookie",
        "proxy-authorization",
        "set-cookie",
        "x-api-key",
    }
)


@dataclass
class HttpCapture:
    provider: str
    adapter_id: str
    adapter_version: str
    url: str
    method: str
    params: dict[str, Any]
    headers_safe: dict[str, str]
    attempt_number: int
    started_at: datetime
    finished_at: datetime
    http_status: int | None
    content_type: str
    content_encoding: str
    body: bytes | None
    body_complete: bool = True
    error_code: ErrorCode | None = None
    error_message: str = ""
    observed_at: date | None = None
    available_at: date | None = None
    available_at_basis: str = "fetched_at"
    validation_passed: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def retryable(self) -> bool:
        return self.error_code is not None and is_retryable(self.error_code)

    @property
    def outcome(self) -> str:
        if self.error_code == ErrorCode.SKIPPED_DEGRADED_ADAPTER:
            return "skipped_degraded"
        if self.validation_passed and self.error_code is None:
            return "accepted"
        if self.body is not None:
            return "invalid_content"
        return "transport_error"

    def mark_invalid(self, error_code: ErrorCode, message: str) -> None:
        self.validation_passed = False
        self.error_code = error_code
        self.error_message = message


def fetch_http_capture(
    client: httpx.Client,
    *,
    url: str,
    provider: str,
    adapter_id: str,
    adapter_version: str,
    attempt_number: int,
    limits: SnapshotLimits,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    method: str = "GET",
) -> HttpCapture:
    started_at = datetime.now(UTC).replace(tzinfo=None)
    safe_headers = redact_headers(headers or {})
    request_params = dict(params or {})
    status: int | None = None
    content_type = ""
    content_encoding = ""
    body: bytes | None = None
    body_complete = True
    error_code: ErrorCode | None = None
    error_message = ""

    try:
        with client.stream(
            method,
            url,
            params=request_params or None,
            headers=headers,
        ) as response:
            status = response.status_code
            content_type = response.headers.get("content-type", "")
            content_encoding = response.headers.get("content-encoding", "")
            body, body_complete, size_error = _read_limited_body(response, limits)
            if size_error is not None:
                error_code = ErrorCode.RESPONSE_TOO_LARGE
                error_message = size_error
            elif status == 429:
                error_code = ErrorCode.RATE_LIMITED
                error_message = "source rate limited the request"
            elif status >= 500:
                error_code = ErrorCode.HTTP_5XX
                error_message = f"source returned HTTP {status}"
            elif status >= 400:
                error_code = ErrorCode.HTTP_4XX
                error_message = f"source returned HTTP {status}"
            elif body is None or not body:
                body = None
                error_code = ErrorCode.EMPTY_RESPONSE
                error_message = "source returned an empty response"
    except httpx.TimeoutException as exc:
        error_code = ErrorCode.SOURCE_TIMEOUT
        error_message = str(exc) or "source request timed out"
    except httpx.HTTPError as exc:
        error_code = ErrorCode.NETWORK_UNAVAILABLE
        error_message = str(exc) or "source request failed"

    finished_at = datetime.now(UTC).replace(tzinfo=None)
    return HttpCapture(
        provider=provider,
        adapter_id=adapter_id,
        adapter_version=adapter_version,
        url=url,
        method=method,
        params=request_params,
        headers_safe=safe_headers,
        attempt_number=attempt_number,
        started_at=started_at,
        finished_at=finished_at,
        http_status=status,
        content_type=content_type,
        content_encoding=content_encoding,
        body=body,
        body_complete=body_complete,
        error_code=error_code,
        error_message=error_message,
        observed_at=finished_at.date(),
        available_at=finished_at.date(),
    )


def fetch_with_retries(
    client: httpx.Client,
    *,
    url: str,
    provider: str,
    adapter_id: str,
    adapter_version: str,
    limits: SnapshotLimits,
    retry_policy: RetryPolicy,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    method: str = "GET",
    sleeper: Callable[[float], None] = time.sleep,
) -> list[HttpCapture]:
    captures: list[HttpCapture] = []
    for attempt_number in range(1, retry_policy.max_attempts + 1):
        capture = fetch_http_capture(
            client,
            url=url,
            provider=provider,
            adapter_id=adapter_id,
            adapter_version=adapter_version,
            attempt_number=attempt_number,
            limits=limits,
            params=params,
            headers=headers,
            method=method,
        )
        captures.append(capture)
        if not capture.retryable or attempt_number >= retry_policy.max_attempts:
            break
        sleeper(retry_policy.backoff_seconds[attempt_number - 1])
    return captures


def redact_headers(headers: dict[str, str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for key, value in headers.items():
        result[key] = "<redacted>" if key.lower() in SENSITIVE_HEADERS else value
    return result


def decode_text(body: bytes | None, encoding: str) -> str:
    if body is None:
        raise ValueError("response body is empty")
    return body.decode(encoding, errors="strict")


def looks_like_html(body: bytes | None) -> bool:
    if body is None:
        return False
    prefix = body[:256].lstrip().lower()
    return prefix.startswith((b"<!doctype html", b"<html", b"<head", b"<body"))


def content_type_is(capture: HttpCapture, allowed_prefixes: tuple[str, ...]) -> bool:
    content_type = capture.content_type.lower().split(";", 1)[0].strip()
    return any(content_type.startswith(prefix) for prefix in allowed_prefixes)


def _read_limited_body(
    response: httpx.Response,
    limits: SnapshotLimits,
) -> tuple[bytes | None, bool, str | None]:
    content_length = response.headers.get("content-length")
    if content_length is not None:
        try:
            declared_bytes = int(content_length)
        except ValueError:
            declared_bytes = 0
        if declared_bytes > limits.max_response_bytes:
            snippet = _read_diagnostic_snippet(response, limits.snapshot_snippet_bytes)
            return snippet, False, (
                f"declared response size {declared_bytes} exceeds "
                f"{limits.max_response_bytes} bytes"
            )

    chunks: list[bytes] = []
    decompressed_bytes = 0
    try:
        for chunk in response.iter_bytes():
            decompressed_bytes += len(chunk)
            if (
                response.num_bytes_downloaded > limits.max_response_bytes
                or decompressed_bytes > limits.max_decompressed_bytes
            ):
                snippet = b"".join(chunks)[: limits.snapshot_snippet_bytes]
                return snippet or None, False, (
                    "response exceeds configured compressed or decompressed size limit"
                )
            chunks.append(chunk)
    except ResponseTooLarge:
        raise
    return b"".join(chunks), True, None


def _read_diagnostic_snippet(
    response: httpx.Response,
    snippet_bytes: int,
) -> bytes | None:
    if snippet_bytes < 1:
        return None
    content = bytearray()
    for chunk in response.iter_bytes(chunk_size=min(snippet_bytes, 4096)):
        remaining = snippet_bytes - len(content)
        content.extend(chunk[:remaining])
        if len(content) >= snippet_bytes:
            break
    return bytes(content) or None
