from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx

from app.data.collectors.base import (
    HttpCapture,
    fetch_with_retries,
    looks_like_html,
)
from app.data.errors import ErrorCode
from app.data.policies import RetryPolicy, SnapshotLimits

EASTMONEY_DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
EASTMONEY_HEADERS = {"User-Agent": "Mozilla/5.0 ValuationRadar/0.1"}


@dataclass(frozen=True)
class EastmoneyReportBatch:
    report_name: str
    adapter_id: str
    captures: tuple[HttpCapture, ...]
    rows: tuple[dict[str, Any], ...]

    @property
    def capture(self) -> HttpCapture:
        return self.captures[-1]


class EastmoneyJsonCollector:
    provider = "eastmoney"

    def __init__(
        self,
        *,
        client: httpx.Client | None = None,
        limits: SnapshotLimits,
        retry_policy: RetryPolicy,
    ) -> None:
        self.client = client or httpx.Client(timeout=20, headers=EASTMONEY_HEADERS)
        self.limits = limits
        self.retry_policy = retry_policy

    def fetch_report(
        self,
        *,
        report_name: str,
        security_code: str,
        sort_column: str,
        adapter_id: str,
        page_size: int = 8,
        required_fields: tuple[str, ...] = (),
    ) -> EastmoneyReportBatch:
        params = {
            "reportName": report_name,
            "columns": "ALL",
            "filter": f'(SECURITY_CODE="{security_code}")',
            "pageSize": str(page_size),
            "sortColumns": sort_column,
            "sortTypes": "-1",
        }
        captures = fetch_with_retries(
            self.client,
            url=EASTMONEY_DATACENTER_URL,
            provider=self.provider,
            adapter_id=adapter_id,
            adapter_version="1.0.0",
            limits=self.limits,
            retry_policy=self.retry_policy,
            params=params,
            headers=EASTMONEY_HEADERS,
        )
        capture = captures[-1]
        rows: list[dict[str, Any]] = []
        if capture.error_code is None:
            rows = self._parse_rows(capture, required_fields)
        return EastmoneyReportBatch(
            report_name=report_name,
            adapter_id=adapter_id,
            captures=tuple(captures),
            rows=tuple(rows),
        )

    def _parse_rows(
        self,
        capture: HttpCapture,
        required_fields: tuple[str, ...],
    ) -> list[dict[str, Any]]:
        if capture.body is None:
            capture.mark_invalid(ErrorCode.EMPTY_RESPONSE, "empty Eastmoney response")
            return []
        if looks_like_html(capture.body):
            capture.mark_invalid(
                ErrorCode.HTML_ERROR_PAGE,
                "Eastmoney returned an HTML page instead of JSON",
            )
            return []
        try:
            payload = json.loads(capture.body.decode("utf-8", errors="strict"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            capture.mark_invalid(
                ErrorCode.CONTENT_DECODE_ERROR,
                f"invalid Eastmoney JSON: {exc}",
            )
            return []
        if not isinstance(payload, dict) or payload.get("success") is not True:
            capture.mark_invalid(
                ErrorCode.RESPONSE_SCHEMA_CHANGED,
                "Eastmoney response envelope is not successful",
            )
            return []
        result = payload.get("result")
        data = result.get("data") if isinstance(result, dict) else None
        if not isinstance(data, list) or not data:
            capture.mark_invalid(
                ErrorCode.EMPTY_RESPONSE,
                "Eastmoney response contains no report rows",
            )
            return []
        rows = [row for row in data if isinstance(row, dict)]
        if len(rows) != len(data):
            capture.mark_invalid(
                ErrorCode.RESPONSE_SCHEMA_CHANGED,
                "Eastmoney report rows must be objects",
            )
            return []
        for index, row in enumerate(rows):
            missing = [field for field in required_fields if field not in row]
            if missing:
                capture.mark_invalid(
                    ErrorCode.RESPONSE_SCHEMA_CHANGED,
                    f"Eastmoney row {index} missing fields: {', '.join(missing)}",
                )
                return []

        observed_dates = _row_dates(
            rows,
            ("REPORT_DATE", "TRADE_DATE", "EX_DIVIDEND_DATE"),
        )
        notice_dates = _row_dates(
            rows,
            ("NOTICE_DATE", "UPDATE_DATE", "PLAN_NOTICE_DATE"),
        )
        if observed_dates:
            capture.observed_at = max(observed_dates)
        if notice_dates:
            capture.available_at = max(notice_dates)
            capture.available_at_basis = "notice_date"
        else:
            capture.available_at = capture.finished_at.date()
            capture.available_at_basis = "fetched_at"
        capture.validation_passed = True
        capture.metadata["parser_version"] = (
            f"{capture.adapter_id}.1.0.0"
        )
        return rows


def _row_dates(
    rows: list[dict[str, Any]],
    field_names: tuple[str, ...],
) -> list[date]:
    dates: list[date] = []
    for row in rows:
        for field in field_names:
            value = row.get(field)
            if isinstance(value, str):
                try:
                    dates.append(date.fromisoformat(value[:10]))
                except ValueError:
                    continue
    return dates

