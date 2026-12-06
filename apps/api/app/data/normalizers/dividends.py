from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.data.facts import FactDraft

DIVIDEND_PARSER_VERSION = "eastmoney.dividends.1.0.0"


def normalize_dividend_rows(
    rows: list[dict[str, Any]],
    *,
    instrument_id: int,
    source_snapshot_id: int,
    source_attempt_id: int | None,
    fallback_available_at: date,
    fallback_available_at_basis: str,
) -> list[FactDraft]:
    drafts: list[FactDraft] = []
    for index, row in enumerate(rows):
        report_date = _date(row.get("REPORT_DATE"))
        notice_date = _date_or_none(row.get("NOTICE_DATE"))
        available_at = notice_date or fallback_available_at
        available_at_basis = (
            "notice_date"
            if notice_date is not None
            else fallback_available_at_basis
        )
        observed_at = notice_date or report_date
        common: dict[str, Any] = {
            "instrument_id": instrument_id,
            "provider": "eastmoney",
            "adapter_id": "eastmoney.dividends",
            "period_start": None,
            "period_end": report_date,
            "period_type": "point_in_time",
            "frequency": "event",
            "basis": "reported",
            "currency": "CNY",
            "observed_at": observed_at,
            "available_at": available_at,
            "available_at_basis": available_at_basis,
            "backtest_eligible": available_at_basis == "notice_date",
            "source_snapshot_id": source_snapshot_id,
            "source_attempt_id": source_attempt_id,
            "parser_version": DIVIDEND_PARSER_VERSION,
            "quality_status": "single_source",
            "metadata": {"report_name": "RPT_SHAREBONUS_DET"},
        }
        dividend_ratio = _number(row.get("DIVIDENT_RATIO"))
        if dividend_ratio is not None:
            drafts.append(
                FactDraft(
                    **common,
                    metric_code="dividend.yield_reported",
                    unit="%",
                    numeric_value=dividend_ratio * 100,
                    text_value=None,
                    source_locator=f"result.data[{index}].DIVIDENT_RATIO",
                )
            )
        pretax_bonus = _number(row.get("PRETAX_BONUS_RMB"))
        if pretax_bonus is not None:
            drafts.append(
                FactDraft(
                    **common,
                    metric_code="dividend.cash_per_share_pretax",
                    unit="CNY/share",
                    numeric_value=pretax_bonus / 10,
                    text_value=None,
                    source_locator=f"result.data[{index}].PRETAX_BONUS_RMB",
                )
            )
        plan = row.get("IMPL_PLAN_PROFILE")
        if isinstance(plan, str) and plan:
            drafts.append(
                FactDraft(
                    **common,
                    metric_code="dividend.plan_profile",
                    unit="text",
                    numeric_value=None,
                    text_value=plan,
                    source_locator=f"result.data[{index}].IMPL_PLAN_PROFILE",
                )
            )
    ttm = _ttm_cash_dividend(
        rows,
        instrument_id=instrument_id,
        source_snapshot_id=source_snapshot_id,
        source_attempt_id=source_attempt_id,
        fallback_available_at=fallback_available_at,
        fallback_available_at_basis=fallback_available_at_basis,
    )
    if ttm is not None:
        drafts.append(ttm)
    return drafts


def _ttm_cash_dividend(
    rows: list[dict[str, Any]],
    *,
    instrument_id: int,
    source_snapshot_id: int,
    source_attempt_id: int | None,
    fallback_available_at: date,
    fallback_available_at_basis: str,
) -> FactDraft | None:
    start = fallback_available_at - timedelta(days=365)
    by_report_date: dict[date, tuple[date, dict[str, Any], float]] = {}
    for row in rows:
        amount = _number(row.get("PRETAX_BONUS_RMB"))
        report_date = _date_or_none(row.get("REPORT_DATE"))
        notice_date = _date_or_none(row.get("NOTICE_DATE"))
        event_date = _date_or_none(row.get("EX_DIVIDEND_DATE"))
        if (
            amount is None
            or report_date is None
            or notice_date is None
            or event_date is None
            or event_date <= start
            or event_date > fallback_available_at
        ):
            continue
        current = by_report_date.get(report_date)
        if current is None or notice_date > current[0]:
            by_report_date[report_date] = (notice_date, row, amount / 10)
    if not by_report_date:
        return None
    selected = sorted(
        by_report_date.values(),
        key=lambda item: (_date(item[1].get("REPORT_DATE")), item[0]),
    )
    total = sum(item[2] for item in selected)
    notice_dates = [item[0] for item in selected]
    available_at = max(notice_dates)
    components = [
        {
            "report_date": _date(item[1].get("REPORT_DATE")).isoformat(),
            "notice_date": item[0].isoformat(),
            "ex_dividend_date": (
                _date_or_none(item[1].get("EX_DIVIDEND_DATE")) or item[0]
            ).isoformat(),
            "cash_per_share": item[2],
        }
        for item in selected
    ]
    return FactDraft(
        instrument_id=instrument_id,
        provider="eastmoney",
        adapter_id="eastmoney.dividends",
        metric_code="dividend.cash_per_share_ttm",
        period_start=start,
        period_end=fallback_available_at,
        period_type="ttm",
        frequency="annual",
        basis="derived",
        currency="CNY",
        unit="CNY/share",
        numeric_value=total,
        text_value=None,
        observed_at=available_at,
        available_at=available_at,
        available_at_basis=(
            "notice_date"
            if all(item[1].get("NOTICE_DATE") for item in selected)
            else fallback_available_at_basis
        ),
        backtest_eligible=False,
        source_snapshot_id=source_snapshot_id,
        source_attempt_id=source_attempt_id,
        source_locator="derived.ttm.cash_dividends",
        parser_version=DIVIDEND_PARSER_VERSION,
        quality_status="single_source",
        metadata={
            "formula": (
                "sum of ex-dividend cash dividends in trailing 365 days"
            ),
            "components": components,
        },
    )


def _date(value: object) -> date:
    if not isinstance(value, str):
        raise ValueError("report date is missing")
    return date.fromisoformat(value[:10])


def _date_or_none(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)

