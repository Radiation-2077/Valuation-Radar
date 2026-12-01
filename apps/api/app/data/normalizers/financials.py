from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.data.facts import FactDraft

FINANCIAL_PARSER_VERSION = "eastmoney.financials.1.0.0"

INDICATOR_METRICS = (
    ("TOTALOPERATEREVE", "revenue", "CNY"),
    ("PARENTNETPROFIT", "net_profit_parent", "CNY"),
    ("KCFJCXSYJLR", "net_profit_deduct_parent", "CNY"),
    ("NETCASH_OPERATE_PK", "operating_cash_flow", "CNY"),
    ("TOTAL_EQUITY_PK", "equity_parent", "CNY"),
    ("TOTAL_ASSETS_PK", "total_assets", "CNY"),
    ("LIABILITY", "total_liabilities", "CNY"),
    ("EPSJB", "eps_basic", "CNY/share"),
    ("EPSKCJB", "eps_deduct_basic", "CNY/share"),
    ("BPS", "book_value_per_share", "CNY/share"),
    ("ROEJQ", "roe_weighted", "%"),
)

INCOME_METRICS = (
    ("TOTAL_OPERATE_INCOME", "revenue", "CNY"),
    ("PARENT_NETPROFIT", "net_profit_parent", "CNY"),
    ("DEDUCT_PARENT_NETPROFIT", "net_profit_deduct_parent", "CNY"),
)

BALANCE_METRICS = (
    ("TOTAL_ASSETS", "total_assets", "CNY"),
    ("TOTAL_LIABILITIES", "total_liabilities", "CNY"),
    ("TOTAL_EQUITY", "equity_parent", "CNY"),
)


def normalize_financial_rows(
    rows: list[dict[str, Any]],
    *,
    report_name: str,
    adapter_id: str,
    instrument_id: int,
    source_snapshot_id: int,
    source_attempt_id: int | None,
    fallback_available_at: date,
    fallback_available_at_basis: str,
) -> list[FactDraft]:
    fields = _fields_for_report(report_name)
    drafts: list[FactDraft] = []
    rows_by_date = {
        _date(row.get("REPORT_DATE")): row
        for row in rows
    }
    for index, row in enumerate(rows):
        report_date = _date(row.get("REPORT_DATE"))
        notice_date = _date_or_none(row.get("NOTICE_DATE"))
        available_at = notice_date or fallback_available_at
        available_at_basis = (
            "notice_date"
            if notice_date is not None
            else fallback_available_at_basis
        )
        period_start, period_type, frequency = period_for_report_date(report_date)
        currency = str(row.get("CURRENCY") or "CNY")
        for field_name, metric_code, unit in fields:
            value = _number(row.get(field_name))
            if value is None:
                continue
            drafts.append(
                FactDraft(
                    instrument_id=instrument_id,
                    provider="eastmoney",
                    adapter_id=adapter_id,
                    metric_code=metric_code,
                    period_start=period_start,
                    period_end=report_date,
                    period_type=period_type,
                    frequency=frequency,
                    basis="consolidated",
                    currency=currency,
                    unit=unit,
                    numeric_value=value,
                    text_value=None,
                    observed_at=report_date,
                    available_at=available_at,
                    available_at_basis=available_at_basis,
                    backtest_eligible=available_at_basis == "notice_date",
                    source_snapshot_id=source_snapshot_id,
                    source_attempt_id=source_attempt_id,
                    source_locator=f"result.data[{index}].{field_name}",
                    parser_version=FINANCIAL_PARSER_VERSION,
                    quality_status="single_source",
                    metadata={
                        "report_name": report_name,
                        "raw_field": field_name,
                    },
                )
            )
    if report_name == "RPT_F10_FINANCE_MAINFINADATA":
        drafts.extend(
            _ttm_indicator_drafts(
                rows_by_date,
                instrument_id=instrument_id,
                adapter_id=adapter_id,
                source_snapshot_id=source_snapshot_id,
                source_attempt_id=source_attempt_id,
                fallback_available_at=fallback_available_at,
                fallback_available_at_basis=fallback_available_at_basis,
            )
        )
    return drafts


def _ttm_indicator_drafts(
    rows_by_date: dict[date, dict[str, Any]],
    *,
    instrument_id: int,
    adapter_id: str,
    source_snapshot_id: int,
    source_attempt_id: int | None,
    fallback_available_at: date,
    fallback_available_at_basis: str,
) -> list[FactDraft]:
    drafts: list[FactDraft] = []
    for report_date in sorted(rows_by_date):
        row = rows_by_date[report_date]
        prior_annual_date = date(report_date.year - 1, 12, 31)
        prior_annual = rows_by_date.get(prior_annual_date)
        prior_same = rows_by_date.get(_previous_year_date(report_date))
        if prior_annual is None:
            continue
        notice_date = _date_or_none(row.get("NOTICE_DATE"))
        available_at = notice_date or fallback_available_at
        available_at_basis = (
            "notice_date"
            if notice_date is not None
            else fallback_available_at_basis
        )
        for field_name, metric_code in (
            ("EPSJB", "eps_ttm_basic"),
            ("EPSKCJB", "eps_ttm_deduct_basic"),
        ):
            value = _ttm_value_for_field(
                row=row,
                prior_annual=prior_annual,
                prior_same=prior_same,
                field_name=field_name,
                report_date=report_date,
            )
            if value is not None:
                drafts.append(
                    _ttm_indicator_draft(
                        row=row,
                        report_date=report_date,
                        available_at=available_at,
                        available_at_basis=available_at_basis,
                        instrument_id=instrument_id,
                        adapter_id=adapter_id,
                        source_snapshot_id=source_snapshot_id,
                        source_attempt_id=source_attempt_id,
                        metric_code=metric_code,
                        unit="CNY/share",
                        value=value,
                        source_locator=(
                            f"derived.ttm.{report_date.isoformat()}.{field_name}"
                        ),
                        metadata={
                            "formula": "prior_annual - prior_ytd + current_ytd",
                            "report_name": "RPT_F10_FINANCE_MAINFINADATA",
                            "raw_field": field_name,
                            "prior_annual_date": prior_annual_date.isoformat(),
                            "prior_same_date": (
                                _previous_year_date(report_date).isoformat()
                                if prior_same is not None
                                else None
                            ),
                        },
                    )
                )
        net_profit = _ttm_value_for_field(
            row=row,
            prior_annual=prior_annual,
            prior_same=prior_same,
            field_name="PARENTNETPROFIT",
            report_date=report_date,
        )
        if net_profit is not None:
            drafts.append(
                _ttm_indicator_draft(
                    row=row,
                    report_date=report_date,
                    available_at=available_at,
                    available_at_basis=available_at_basis,
                    instrument_id=instrument_id,
                    adapter_id=adapter_id,
                    source_snapshot_id=source_snapshot_id,
                    source_attempt_id=source_attempt_id,
                    metric_code="net_profit_ttm",
                    unit="CNY",
                    value=net_profit,
                    source_locator=(
                        f"derived.ttm.{report_date.isoformat()}.PARENTNETPROFIT"
                    ),
                    metadata={
                        "formula": "prior_annual - prior_ytd + current_ytd",
                        "report_name": "RPT_F10_FINANCE_MAINFINADATA",
                        "raw_field": "PARENTNETPROFIT",
                        "prior_annual_date": prior_annual_date.isoformat(),
                        "prior_same_date": (
                            _previous_year_date(report_date).isoformat()
                            if prior_same is not None
                            else None
                        ),
                    },
                )
            )
        current_equity = _number(row.get("TOTAL_EQUITY_PK"))
        prior_equity_row = (
            prior_same
            if prior_same is not None
            else prior_annual
            if report_date.month == 12
            else None
        )
        prior_equity = (
            _number(prior_equity_row.get("TOTAL_EQUITY_PK"))
            if prior_equity_row is not None
            else None
        )
        if (
            net_profit is not None
            and current_equity is not None
            and prior_equity is not None
            and current_equity + prior_equity > 0
        ):
            roe = net_profit / ((current_equity + prior_equity) / 2) * 100
            drafts.append(
                _ttm_indicator_draft(
                    row=row,
                    report_date=report_date,
                    available_at=available_at,
                    available_at_basis=available_at_basis,
                    instrument_id=instrument_id,
                    adapter_id=adapter_id,
                    source_snapshot_id=source_snapshot_id,
                    source_attempt_id=source_attempt_id,
                    metric_code="roe_ttm",
                    unit="%",
                    value=roe,
                    source_locator=(
                        f"derived.ttm.{report_date.isoformat()}.ROE"
                    ),
                    metadata={
                        "formula": "ttm_net_profit / average_parent_equity",
                        "report_name": "RPT_F10_FINANCE_MAINFINADATA",
                        "net_profit_ttm": net_profit,
                        "current_equity": current_equity,
                        "prior_equity": prior_equity,
                    },
                )
            )
    return drafts


def _ttm_indicator_draft(
    *,
    row: dict[str, Any],
    report_date: date,
    available_at: date,
    available_at_basis: str,
    instrument_id: int,
    adapter_id: str,
    source_snapshot_id: int,
    source_attempt_id: int | None,
    metric_code: str,
    unit: str,
    value: float,
    source_locator: str,
    metadata: dict[str, Any],
) -> FactDraft:
    return FactDraft(
        instrument_id=instrument_id,
        provider="eastmoney",
        adapter_id=adapter_id,
        metric_code=metric_code,
        period_start=_ttm_period_start(report_date),
        period_end=report_date,
        period_type="ttm",
        frequency="quarterly",
        basis="derived",
        currency=str(row.get("CURRENCY") or "CNY"),
        unit=unit,
        numeric_value=value,
        text_value=None,
        observed_at=report_date,
        available_at=available_at,
        available_at_basis=available_at_basis,
        backtest_eligible=available_at_basis == "notice_date",
        source_snapshot_id=source_snapshot_id,
        source_attempt_id=source_attempt_id,
        source_locator=source_locator,
        parser_version=FINANCIAL_PARSER_VERSION,
        quality_status="single_source",
        metadata=metadata,
    )


def _ttm_value_for_field(
    *,
    row: dict[str, Any],
    prior_annual: dict[str, Any],
    prior_same: dict[str, Any] | None,
    field_name: str,
    report_date: date,
) -> float | None:
    current = _number(row.get(field_name))
    annual = _number(prior_annual.get(field_name))
    if report_date.month == 12:
        return current if current is not None else annual
    prior = _number(prior_same.get(field_name)) if prior_same is not None else None
    return ttm_value(
        previous_annual=annual,
        previous_ytd=prior,
        current_ytd=current,
    )


def _previous_year_date(value: date) -> date:
    try:
        return value.replace(year=value.year - 1)
    except ValueError:
        return date(value.year - 1, 2, 28)


def _ttm_period_start(report_date: date) -> date:
    if report_date.month == 12:
        return date(report_date.year, 1, 1)
    return _previous_year_date(report_date) + timedelta(days=1)


def period_for_report_date(value: date) -> tuple[date, str, str]:
    year = value.year
    if value.month == 12:
        return date(year, 1, 1), "annual", "annual"
    return date(year, 1, 1), "ytd", "quarterly"


def quarter_single_value(
    *,
    year: int,
    quarter: int,
    ytd_by_quarter: dict[int, float],
) -> float | None:
    current = ytd_by_quarter.get(quarter)
    if current is None:
        return None
    if quarter == 1:
        return current
    previous = ytd_by_quarter.get(quarter - 1)
    if previous is None:
        return None
    return current - previous


def ttm_value(
    *,
    previous_annual: float | None,
    previous_ytd: float | None,
    current_ytd: float | None,
) -> float | None:
    if previous_annual is None or previous_ytd is None or current_ytd is None:
        return None
    return previous_annual - previous_ytd + current_ytd


def _fields_for_report(
    report_name: str,
) -> tuple[tuple[str, str, str], ...]:
    if report_name == "RPT_F10_FINANCE_MAINFINADATA":
        return INDICATOR_METRICS
    if report_name == "RPT_DMSK_FN_INCOME":
        return INCOME_METRICS
    if report_name == "RPT_DMSK_FN_BALANCE":
        return BALANCE_METRICS
    raise ValueError(f"unsupported Eastmoney financial report: {report_name}")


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

