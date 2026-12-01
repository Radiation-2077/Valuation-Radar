from __future__ import annotations

from datetime import date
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
    return drafts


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

