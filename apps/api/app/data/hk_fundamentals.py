from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.data.attempts import AttemptRecorder
from app.data.collectors.base import HttpCapture, fetch_with_retries, looks_like_html
from app.data.errors import ErrorCode
from app.data.facts import FactDraft, FactStore
from app.data.normalizers.financials import period_for_report_date
from app.data.policies import RetryPolicy, SnapshotLimits
from app.models import FactObservation, MacroObservation, SourceFetchAttempt

HK_F10_URL = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
HK_FINANCIAL_REPORT = "RPT_HKF10_FN_MAININDICATOR"
HK_INCOME_REPORT = "RPT_HKF10_FN_INCOME"
HK_COMPANY_PROFILE_REPORT = "RPT_HKF10_INFO_ORGPROFILE"
HK_BUSINESS_REPORT = "RPT_HKF10_ORG_BUSSINESS"

HK_FINANCIAL_FIELDS = (
    ("OPERATE_INCOME", "revenue", "CNY"),
    ("HOLDER_PROFIT", "net_profit_parent", "CNY"),
    ("NETCASH_OPERATE", "operating_cash_flow", "CNY"),
    ("TOTAL_ASSETS", "total_assets", "CNY"),
    ("TOTAL_LIABILITIES", "total_liabilities", "CNY"),
    ("TOTAL_PARENT_EQUITY", "equity_parent", "CNY"),
    ("BASIC_EPS", "eps_basic", "CNY/share"),
    ("BPS", "book_value_per_share", "CNY/share"),
    ("ROE_AVG", "roe_weighted", "%"),
    ("ROA", "roa", "%"),
)


@dataclass(frozen=True)
class HkFundamentalResult:
    status: str
    facts: list[FactObservation]
    attempt_ids: list[int]
    snapshot_ids: list[int]
    error_code: str | None = None
    message: str | None = None


def ingest_hk_financials(
    session: Session,
    *,
    storage_root: Path,
    instrument_id: int,
    security_code: str,
    run_id: str,
    market: str = "H",
    limits: SnapshotLimits,
    retry_policy: RetryPolicy,
    client: httpx.Client | None = None,
) -> HkFundamentalResult:
    del market
    with _client(client) as http:
        secucode = f"{security_code.split('.', 1)[0].zfill(5)}.HK"
        income_capture = _fetch(
            http,
            adapter_id="eastmoney.hk_financials.income",
            report_name=HK_INCOME_REPORT,
            columns=(
                "SECUCODE,SECURITY_CODE,REPORT_DATE,CURRENCY,"
                "CURRENCY_CODE,STD_ITEM_CODE,ITEM_NAME,AMOUNT"
            ),
            filters=f'(SECUCODE="{secucode}")',
            page_size=300,
            sort_columns="REPORT_DATE",
            limits=limits,
            retry_policy=retry_policy,
        )
        financial_capture = _fetch(
            http,
            adapter_id="eastmoney.hk_financials.indicators",
            report_name=HK_FINANCIAL_REPORT,
            columns="ALL",
            filters=f'(SECUCODE="{secucode}")',
            page_size=12,
            sort_columns="REPORT_DATE",
            limits=limits,
            retry_policy=retry_policy,
        )
        captures = (*income_capture[0], *financial_capture[0])
        recorder = AttemptRecorder(session, storage_root, limits)
        attempts = [
            recorder.record_capture(
                capture,
                run_id=run_id,
                metric_group="financials",
                instrument_id=instrument_id,
                market="H",
            )
            for capture in captures
        ]
        final_attempts = (attempts[len(income_capture[0]) - 1], attempts[-1])
        errors = [
            capture.error_message
            for capture in (income_capture[1], financial_capture[1])
            if capture.error_code is not None
        ]
        if errors:
            return HkFundamentalResult(
                status="blocked",
                facts=[],
                attempt_ids=[attempt.id for attempt in attempts],
                snapshot_ids=[
                    attempt.snapshot_id
                    for attempt in attempts
                    if attempt.snapshot_id is not None
                ],
                error_code=ErrorCode.RESPONSE_SCHEMA_CHANGED.value,
                message="；".join(errors),
            )
        income_rows = income_capture[2]
        currency = str(income_rows[0].get("CURRENCY_CODE") or "").upper()
        if currency != "CNY":
            return HkFundamentalResult(
                status="blocked",
                facts=[],
                attempt_ids=[attempt.id for attempt in attempts],
                snapshot_ids=[
                    attempt.snapshot_id
                    for attempt in attempts
                    if attempt.snapshot_id is not None
                ],
                error_code="unsupported_financial_currency",
                message=(
                    f"港股报表币种为 {currency or '未知'}，当前估值事实要求人民币口径"
                ),
            )
        if any(attempt.snapshot_id is None for attempt in final_attempts):
            return HkFundamentalResult(
                status="blocked",
                facts=[],
                attempt_ids=[attempt.id for attempt in attempts],
                snapshot_ids=[],
                error_code=ErrorCode.ADAPTER_OUTPUT_CONTRACT_ERROR.value,
                message="港股财务数据缺少有效来源快照",
            )
        income_attempt, financial_attempt = final_attempts
        assert income_attempt.snapshot_id is not None
        assert financial_attempt.snapshot_id is not None
        fallback_available_at = financial_capture[1].finished_at.date()
        hkd_cny = session.scalar(
            select(MacroObservation.value)
            .where(MacroObservation.key == "hkd_cny")
            .order_by(
                MacroObservation.observed_at.desc(),
                MacroObservation.id.desc(),
            )
            .limit(1)
        )
        drafts = [
            *_financial_drafts(
                financial_capture[2],
                instrument_id=instrument_id,
                source_snapshot_id=financial_attempt.snapshot_id,
                source_attempt_id=financial_attempt.id,
                fallback_available_at=fallback_available_at,
                hkd_cny=float(hkd_cny) if hkd_cny is not None else None,
            ),
            *_income_drafts(
                income_rows,
                instrument_id=instrument_id,
                source_snapshot_id=income_attempt.snapshot_id,
                source_attempt_id=income_attempt.id,
                fallback_available_at=income_capture[1].finished_at.date(),
            ),
        ]
        if not drafts:
            return HkFundamentalResult(
                status="blocked",
                facts=[],
                attempt_ids=[attempt.id for attempt in attempts],
                snapshot_ids=[financial_attempt.snapshot_id],
                error_code="hk_financials_empty",
                message="港股财务接口没有可归一化的财务指标",
            )
        facts = FactStore(session, storage_root).save_many(drafts)
        return HkFundamentalResult(
            status="accepted",
            facts=facts,
            attempt_ids=[attempt.id for attempt in attempts],
            snapshot_ids=[
                attempt.snapshot_id
                for attempt in attempts
                if attempt.snapshot_id is not None
            ],
        )


def ingest_hk_business(
    session: Session,
    *,
    storage_root: Path,
    instrument_id: int,
    security_code: str,
    run_id: str,
    market: str = "H",
    as_of: date,
    limits: SnapshotLimits,
    retry_policy: RetryPolicy,
    client: httpx.Client | None = None,
) -> HkFundamentalResult:
    del market
    with _client(client) as http:
        secucode = f"{security_code.split('.', 1)[0].zfill(5)}.HK"
        profile = _fetch(
            http,
            adapter_id="eastmoney.hk_business.profile",
            report_name=HK_COMPANY_PROFILE_REPORT,
            columns=(
                "SECUCODE,SECURITY_CODE,SECURITY_NAME_ABBR,ORG_NAME,"
                "BELONG_INDUSTRY,ORG_PROFILE"
            ),
            filters=f'(SECUCODE="{secucode}")',
            page_size=1,
            sort_columns="",
            limits=limits,
            retry_policy=retry_policy,
        )
        review = _fetch(
            http,
            adapter_id="eastmoney.hk_business.review",
            report_name=HK_BUSINESS_REPORT,
            columns="SECUCODE,REPORT_DATE,BUSINESS_REVIEW",
            filters=f'(SECUCODE="{secucode}")',
            page_size=1,
            sort_columns="REPORT_DATE",
            limits=limits,
            retry_policy=retry_policy,
        )
        outlook = _fetch(
            http,
            adapter_id="eastmoney.hk_business.outlook",
            report_name=HK_BUSINESS_REPORT,
            columns="SECUCODE,REPORT_DATE,FUTURE_EXPECT",
            filters=f'(SECUCODE="{secucode}")',
            page_size=1,
            sort_columns="REPORT_DATE",
            limits=limits,
            retry_policy=retry_policy,
        )
        captures = (*profile[0], *review[0], *outlook[0])
        recorder = AttemptRecorder(session, storage_root, limits)
        attempts = [
            recorder.record_capture(
                capture,
                run_id=run_id,
                metric_group="business",
                instrument_id=instrument_id,
                market="H",
            )
            for capture in captures
        ]
        finals = (
            attempts[len(profile[0]) - 1],
            attempts[len(profile[0]) + len(review[0]) - 1],
            attempts[-1],
        )
        errors = [
            capture.error_message
            for capture, rows in (
                (profile[1], profile[2]),
                (review[1], review[2]),
                (outlook[1], outlook[2]),
            )
            if capture.error_code is not None or not rows
        ]
        if errors or any(attempt.snapshot_id is None for attempt in finals):
            return HkFundamentalResult(
                status="blocked",
                facts=[],
                attempt_ids=[attempt.id for attempt in attempts],
                snapshot_ids=[
                    attempt.snapshot_id
                    for attempt in attempts
                    if attempt.snapshot_id is not None
                ],
                error_code=ErrorCode.RESPONSE_SCHEMA_CHANGED.value,
                message="；".join(errors) or "港股公司资料缺少有效来源快照",
            )
        drafts = _business_drafts(
            profile_rows=profile[2],
            review_rows=review[2],
            outlook_rows=outlook[2],
            instrument_id=instrument_id,
            profile_attempt=finals[0],
            review_attempt=finals[1],
            outlook_attempt=finals[2],
            as_of=as_of,
        )
        if not {"company.profile", "business.main_business"} <= {
            draft.metric_code for draft in drafts
        }:
            return HkFundamentalResult(
                status="blocked",
                facts=[],
                attempt_ids=[attempt.id for attempt in attempts],
                snapshot_ids=[],
                error_code="hk_business_empty",
                message="港股公司资料没有可用的业务说明",
            )
        facts = FactStore(session, storage_root).save_many(drafts)
        return HkFundamentalResult(
            status="accepted",
            facts=facts,
            attempt_ids=[attempt.id for attempt in attempts],
            snapshot_ids=[
                attempt.snapshot_id
                for attempt in attempts
                if attempt.snapshot_id is not None
            ],
        )


class _client:
    def __init__(self, client: httpx.Client | None) -> None:
        self.client = client
        self.owned: httpx.Client | None = None

    def __enter__(self) -> httpx.Client:
        if self.client is not None:
            return self.client
        self.owned = httpx.Client(timeout=20, headers={"User-Agent": "Mozilla/5.0"})
        return self.owned

    def __exit__(self, *args: object) -> None:
        if self.owned is not None:
            self.owned.close()


def _fetch(
    client: httpx.Client,
    *,
    adapter_id: str,
    report_name: str,
    columns: str,
    filters: str,
    page_size: int,
    sort_columns: str,
    limits: SnapshotLimits,
    retry_policy: RetryPolicy,
) -> tuple[tuple[HttpCapture, ...], HttpCapture, list[dict[str, Any]]]:
    params = {
        "reportName": report_name,
        "columns": columns,
        "filter": filters,
        "pageNumber": "1",
        "pageSize": str(page_size),
        "source": "F10",
        "client": "PC",
    }
    if sort_columns:
        params["sortColumns"] = sort_columns
        params["sortTypes"] = "-1"
    captures = fetch_with_retries(
        client,
        url=HK_F10_URL,
        provider="eastmoney",
        adapter_id=adapter_id,
        adapter_version="1.0.0",
        limits=limits,
        retry_policy=retry_policy,
            params=params,
            headers={"User-Agent": "Mozilla/5.0 ValuationRadar/0.1"},
    )
    capture = captures[-1]
    rows: list[dict[str, Any]] = []
    if capture.error_code is None:
        rows = _parse_rows(capture)
        if rows:
            capture.validation_passed = True
            capture.observed_at = capture.finished_at.date()
            capture.available_at = capture.finished_at.date()
            capture.available_at_basis = "fetched_at"
            capture.metadata["parser_version"] = f"{adapter_id}.1.0.0"
    return tuple(captures), capture, rows


def _parse_rows(capture: HttpCapture) -> list[dict[str, Any]]:
    if capture.body is None:
        capture.mark_invalid(ErrorCode.EMPTY_RESPONSE, "empty HK F10 response")
        return []
    if looks_like_html(capture.body):
        capture.mark_invalid(
            ErrorCode.HTML_ERROR_PAGE,
            "HK F10 returned an HTML page",
        )
        return []
    try:
        payload = json.loads(capture.body.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        capture.mark_invalid(
            ErrorCode.CONTENT_DECODE_ERROR,
            f"invalid HK F10 JSON: {exc}",
        )
        return []
    result = payload.get("result") if isinstance(payload, dict) else None
    rows = result.get("data") if isinstance(result, dict) else None
    if not isinstance(rows, list) or not rows:
        capture.mark_invalid(
            ErrorCode.EMPTY_RESPONSE,
            "HK F10 response contains no rows",
        )
        return []
    return [row for row in rows if isinstance(row, dict)]


def _financial_drafts(
    rows: list[dict[str, Any]],
    *,
    instrument_id: int,
    source_snapshot_id: int,
    source_attempt_id: int,
    fallback_available_at: date,
    hkd_cny: float | None,
) -> list[FactDraft]:
    drafts: list[FactDraft] = []
    for index, row in enumerate(rows):
        report_date = _date(row.get("REPORT_DATE"))
        period_start, period_type, frequency = period_for_report_date(report_date)
        for field_name, metric_code, unit in HK_FINANCIAL_FIELDS:
            value = _number(row.get(field_name))
            if value is None:
                continue
            drafts.append(
                FactDraft(
                    instrument_id=instrument_id,
                    provider="eastmoney",
                    adapter_id="eastmoney.hk_financials.indicators",
                    metric_code=metric_code,
                    period_start=period_start,
                    period_end=report_date,
                    period_type=period_type,
                    frequency=frequency,
                    basis="consolidated",
                    currency="CNY",
                    unit=unit,
                    numeric_value=value,
                    text_value=None,
                    observed_at=report_date,
                    available_at=fallback_available_at,
                    available_at_basis="fetched_at",
                    backtest_eligible=False,
                    source_snapshot_id=source_snapshot_id,
                    source_attempt_id=source_attempt_id,
                    source_locator=f"result.data[{index}].{field_name}",
                    parser_version="eastmoney.hk_financials.1.0.0",
                    quality_status="single_source",
                    metadata={
                        "market": "H",
                        "report_name": HK_FINANCIAL_REPORT,
                        "raw_field": field_name,
                    },
                )
            )
    if hkd_cny is not None and hkd_cny > 0 and rows:
        latest = rows[0]
        dividend_hkd = _number(latest.get("DPS_HKD"))
        if dividend_hkd is not None and dividend_hkd > 0:
            report_date = _date(latest.get("REPORT_DATE"))
            period_start, _, _ = period_for_report_date(report_date)
            drafts.append(
                FactDraft(
                    instrument_id=instrument_id,
                    provider="eastmoney",
                    adapter_id="eastmoney.hk_financials.indicators",
                    metric_code="dividend.cash_per_share_pretax",
                    period_start=period_start,
                    period_end=report_date,
                    period_type="point_in_time",
                    frequency="event",
                    basis="reported",
                    currency="CNY",
                    unit="CNY/share",
                    numeric_value=dividend_hkd * hkd_cny,
                    text_value=None,
                    observed_at=report_date,
                    available_at=fallback_available_at,
                    available_at_basis="fetched_at",
                    backtest_eligible=False,
                    source_snapshot_id=source_snapshot_id,
                    source_attempt_id=source_attempt_id,
                    source_locator="derived.DPS_HKD_x_hkd_cny",
                    parser_version="eastmoney.hk_financials.1.0.0",
                    quality_status="single_source",
                    metadata={
                        "market": "H",
                        "raw_field": "DPS_HKD",
                        "dividend_hkd": dividend_hkd,
                        "hkd_cny": hkd_cny,
                    },
                )
            )
    return drafts


def _business_drafts(
    *,
    profile_rows: list[dict[str, Any]],
    review_rows: list[dict[str, Any]],
    outlook_rows: list[dict[str, Any]],
    instrument_id: int,
    profile_attempt: SourceFetchAttempt,
    review_attempt: SourceFetchAttempt,
    outlook_attempt: SourceFetchAttempt,
    as_of: date,
) -> list[FactDraft]:
    profile = profile_rows[0]
    review = review_rows[0]
    outlook = outlook_rows[0]
    facts: list[FactDraft] = []
    for metric_code, value, field_name, attempt, adapter_id in (
        (
            "company.profile",
            profile.get("ORG_PROFILE"),
            "ORG_PROFILE",
            profile_attempt,
            "eastmoney.hk_business.profile",
        ),
        (
            "company.industry",
            profile.get("BELONG_INDUSTRY"),
            "BELONG_INDUSTRY",
            profile_attempt,
            "eastmoney.hk_business.profile",
        ),
        (
            "company.business_scope",
            profile.get("ORG_PROFILE"),
            "ORG_PROFILE",
            profile_attempt,
            "eastmoney.hk_business.profile",
        ),
        (
            "business.main_business",
            review.get("BUSINESS_REVIEW"),
            "BUSINESS_REVIEW",
            review_attempt,
            "eastmoney.hk_business.review",
        ),
        (
            "business.competitive_advantage",
            outlook.get("FUTURE_EXPECT"),
            "FUTURE_EXPECT",
            outlook_attempt,
            "eastmoney.hk_business.outlook",
        ),
    ):
        text = str(value or "").strip()
        if not text:
            continue
        assert attempt.snapshot_id is not None
        facts.append(
            FactDraft(
                instrument_id=instrument_id,
                provider="eastmoney",
                adapter_id=adapter_id,
                metric_code=metric_code,
                period_start=None,
                period_end=as_of,
                period_type="point_in_time",
                frequency="event",
                basis="reported",
                currency="CNY",
                unit="text",
                numeric_value=None,
                text_value=text,
                observed_at=as_of,
                available_at=as_of,
                available_at_basis="fetched_at",
                backtest_eligible=False,
                source_snapshot_id=attempt.snapshot_id,
                source_attempt_id=attempt.id,
                source_locator=f"result.data[0].{field_name}",
                parser_version=f"{adapter_id}.1.0.0",
                quality_status="single_source",
                metadata={"market": "H", "report_name": HK_BUSINESS_REPORT},
            )
        )
    return facts


def _income_drafts(
    rows: list[dict[str, Any]],
    *,
    instrument_id: int,
    source_snapshot_id: int,
    source_attempt_id: int,
    fallback_available_at: date,
) -> list[FactDraft]:
    report_dates = [
        _date(row.get("REPORT_DATE"))
        for row in rows
        if row.get("REPORT_DATE")
    ]
    if not report_dates:
        return []
    latest_period = max(report_dates)
    latest_rows = {
        str(row.get("STD_ITEM_CODE")): row
        for row in rows
        if row.get("REPORT_DATE")
        and _date(row.get("REPORT_DATE")) == latest_period
    }
    _, period_type, frequency = period_for_report_date(latest_period)
    drafts: list[FactDraft] = []
    for item_code, metric_code, unit in (
        ("004001999", "revenue", "CNY"),
        ("004025002", "net_profit_parent", "CNY"),
        ("004027002", "eps_basic", "CNY/share"),
    ):
        row = latest_rows.get(item_code)
        value = _number(row.get("AMOUNT")) if row is not None else None
        if value is None:
            continue
        drafts.append(
            FactDraft(
                instrument_id=instrument_id,
                provider="eastmoney",
                adapter_id="eastmoney.hk_financials.income",
                metric_code=metric_code,
                period_start=None,
                period_end=latest_period,
                period_type=period_type,
                frequency=frequency,
                basis="consolidated",
                currency="CNY",
                unit=unit,
                numeric_value=value,
                text_value=None,
                observed_at=latest_period,
                available_at=fallback_available_at,
                available_at_basis="fetched_at",
                backtest_eligible=False,
                source_snapshot_id=source_snapshot_id,
                source_attempt_id=source_attempt_id,
                source_locator=f"result.data[{item_code}].AMOUNT",
                parser_version="eastmoney.hk_financials.1.0.0",
                quality_status="single_source",
                metadata={
                    "market": "H",
                    "report_name": HK_INCOME_REPORT,
                    "item_code": item_code,
                    "item_name": (
                        row.get("ITEM_NAME") if row is not None else None
                    ),
                },
            )
        )
    return drafts


def _date(value: object) -> date:
    if not isinstance(value, str):
        raise ValueError("report date is missing")
    return date.fromisoformat(value[:10])


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)
