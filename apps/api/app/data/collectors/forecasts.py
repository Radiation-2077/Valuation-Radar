from __future__ import annotations

import json
from datetime import date
from typing import Any

import httpx

from app.data.collectors.base import (
    HttpCapture,
    fetch_with_retries,
    looks_like_html,
)
from app.data.collectors.eastmoney import (
    EASTMONEY_HEADERS,
    EastmoneyReportBatch,
)
from app.data.errors import ErrorCode
from app.data.policies import RetryPolicy, SnapshotLimits

EASTMONEY_FORECAST_URL = (
    "https://emweb.securities.eastmoney.com/PC_HSF10/"
    "ProfitForecast/PageAjax"
)


class EastmoneyForecastAdapter:
    adapter_version = "1.0.0"

    def __init__(
        self,
        *,
        client: httpx.Client | None = None,
        limits: SnapshotLimits,
        retry_policy: RetryPolicy,
    ) -> None:
        self.client = client or httpx.Client(
            timeout=20,
            headers=EASTMONEY_HEADERS,
        )
        self.limits = limits
        self.retry_policy = retry_policy

    def fetch(self, security_code: str) -> EastmoneyReportBatch:
        code = _f10_code(security_code)
        captures = fetch_with_retries(
            self.client,
            url=EASTMONEY_FORECAST_URL,
            provider="eastmoney",
            adapter_id="eastmoney.forecasts",
            adapter_version=self.adapter_version,
            limits=self.limits,
            retry_policy=self.retry_policy,
            params={"code": code},
            headers=EASTMONEY_HEADERS,
        )
        capture = captures[-1]
        rows: list[dict[str, Any]] = []
        if capture.error_code is None:
            rows = _parse_rows(capture)
        return EastmoneyReportBatch(
            report_name="RPT_F10_PROFIT_FORECAST",
            adapter_id="eastmoney.forecasts",
            captures=tuple(captures),
            rows=tuple(rows),
        )


def _parse_rows(capture: HttpCapture) -> list[dict[str, Any]]:
    if capture.body is None:
        capture.mark_invalid(ErrorCode.EMPTY_RESPONSE, "empty forecast response")
        return []
    if looks_like_html(capture.body):
        capture.mark_invalid(
            ErrorCode.HTML_ERROR_PAGE,
            "Eastmoney returned an HTML forecast page",
        )
        return []
    try:
        payload = json.loads(capture.body.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        capture.mark_invalid(
            ErrorCode.CONTENT_DECODE_ERROR,
            f"invalid forecast JSON: {exc}",
        )
        return []
    rows = payload.get("jgyc") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not rows:
        capture.mark_invalid(
            ErrorCode.RESPONSE_SCHEMA_CHANGED,
            "forecast response contains no institutional estimates",
        )
        return []
    if not all(isinstance(row, dict) for row in rows):
        capture.mark_invalid(
            ErrorCode.RESPONSE_SCHEMA_CHANGED,
            "forecast rows must be objects",
        )
        return []
    summary_rows = [
        row
        for row in rows
        if isinstance(row.get("ORG_NAME_ABBR"), str)
        and "平均" in str(row["ORG_NAME_ABBR"])
    ]
    if not summary_rows:
        capture.mark_invalid(
            ErrorCode.RESPONSE_SCHEMA_CHANGED,
            "forecast response contains no consensus average",
        )
        return []
    published = _latest_publication_date(rows)
    if published is not None:
        capture.observed_at = published
        capture.available_at = published
        capture.available_at_basis = "notice_date"
    capture.validation_passed = True
    capture.metadata["parser_version"] = "eastmoney.forecasts.1.0.0"
    return summary_rows


def _f10_code(security_code: str) -> str:
    code = security_code.split(".", 1)[0]
    if code.startswith("6"):
        market = "SH"
    elif code.startswith(("4", "8")):
        market = "BJ"
    else:
        market = "SZ"
    return f"{market}{code}"


def _latest_publication_date(rows: list[dict[str, Any]]) -> date | None:
    dates: list[date] = []
    for row in rows:
        raw = row.get("PUBLISH_DATE")
        if not isinstance(raw, str):
            continue
        try:
            dates.append(date.fromisoformat(raw[:10]))
        except ValueError:
            continue
    return max(dates) if dates else None
