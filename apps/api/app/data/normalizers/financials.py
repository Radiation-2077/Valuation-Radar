from __future__ import annotations

from datetime import date, timedelta
from statistics import median
from typing import Any

from app.data.facts import FactDraft

FINANCIAL_PARSER_VERSION = "eastmoney.financials.1.1.1"

INDICATOR_METRICS = (
    ("TOTALOPERATEREVE", "revenue", "CNY", 1.0),
    ("PARENTNETPROFIT", "net_profit_parent", "CNY", 1.0),
    ("KCFJCXSYJLR", "net_profit_deduct_parent", "CNY", 1.0),
    ("NETCASH_OPERATE_PK", "operating_cash_flow", "CNY", 1.0),
    ("TOTAL_EQUITY_PK", "equity_parent", "CNY", 1.0),
    ("TOTAL_ASSETS_PK", "total_assets", "CNY", 1.0),
    ("LIABILITY", "total_liabilities", "CNY", 1.0),
    ("EPSJB", "eps_basic", "CNY/share", 1.0),
    ("EPSKCJB", "eps_deduct_basic", "CNY/share", 1.0),
    ("BPS", "book_value_per_share", "CNY/share", 1.0),
    ("ROEJQ", "roe_weighted", "%", 1.0),
    ("ZZCJLL", "roa", "%", 1.0),
    ("NEWCAPITALADER", "capital_adequacy_ratio", "%", 1.0),
    ("HXYJBCZL", "core_tier_1_capital_ratio", "%", 1.0),
    ("NONPERLOAN", "npl_ratio", "%", 1.0),
    ("BLDKBBL", "provision_coverage_ratio", "%", 1.0),
    ("LOAN_PROVISION_RATIO", "loan_provision_ratio", "%", 1.0),
    ("NET_INTEREST_MARGIN", "net_interest_margin", "%", 1.0),
    ("NET_INTEREST_SPREAD", "net_interest_spread", "%", 1.0),
    ("LTDRR", "loan_to_deposit_ratio", "%", 100.0),
    ("TOTALDEPOSITS", "total_deposits", "CNY", 1.0),
    ("GROSSLOANS", "gross_loans", "CNY", 1.0),
    ("LOAN_ADVANCES", "loan_advances", "CNY", 1.0),
    ("NON_PERFORMING_LOAN", "non_performing_loans", "CNY", 1.0),
    ("OVERDUE_LOANS", "overdue_loans", "CNY", 1.0),
    ("LIQUIDITY_COVERAGE_RATIO", "liquidity_coverage_ratio", "%", 1.0),
    ("NET_FUNDING_RATIO", "net_stable_funding_ratio", "%", 1.0),
    ("CAPITAL_LEVERAGE_RATIO", "capital_leverage_ratio", "%", 1.0),
    ("TOTAL_ROI", "total_investment_yield", "%", 1.0),
    ("NET_ROI", "net_investment_yield", "%", 1.0),
    ("SOLVENCY_AR", "solvency_adequacy_ratio", "%", 1.0),
    ("EARNED_PREMIUM", "earned_premium", "CNY", 1.0),
    ("SURRENDER_RATE_LIFE", "surrender_rate_life", "%", 1.0),
    ("NBV_LIFE", "new_business_value", "CNY", 1.0),
    ("NBV_RATE", "new_business_margin", "%", 1.0),
)

INCOME_METRICS = (
    ("TOTAL_OPERATE_INCOME", "revenue", "CNY", 1.0),
    ("PARENT_NETPROFIT", "net_profit_parent", "CNY", 1.0),
    ("DEDUCT_PARENT_NETPROFIT", "net_profit_deduct_parent", "CNY", 1.0),
)

BALANCE_METRICS = (
    ("TOTAL_ASSETS", "total_assets", "CNY", 1.0),
    ("TOTAL_LIABILITIES", "total_liabilities", "CNY", 1.0),
    ("TOTAL_EQUITY", "equity_parent", "CNY", 1.0),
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
        for field_name, metric_code, unit, scale in fields:
            value = _number(row.get(field_name))
            if value is None:
                continue
            value *= scale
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
        drafts.extend(
            _normalized_roe_drafts(
                rows_by_date,
                instrument_id=instrument_id,
                adapter_id=adapter_id,
                source_snapshot_id=source_snapshot_id,
                source_attempt_id=source_attempt_id,
                fallback_available_at=fallback_available_at,
                fallback_available_at_basis=fallback_available_at_basis,
            )
        )
        drafts.extend(
            _normalized_eps_cycle_drafts(
                rows_by_date,
                instrument_id=instrument_id,
                adapter_id=adapter_id,
                source_snapshot_id=source_snapshot_id,
                source_attempt_id=source_attempt_id,
                fallback_available_at=fallback_available_at,
                fallback_available_at_basis=fallback_available_at_basis,
            )
        )
    if report_name == "RPT_DMSK_FN_INCOME":
        drafts.extend(
            _bank_income_ratio_drafts(
                rows,
                instrument_id=instrument_id,
                adapter_id=adapter_id,
                source_snapshot_id=source_snapshot_id,
                source_attempt_id=source_attempt_id,
                fallback_available_at=fallback_available_at,
                fallback_available_at_basis=fallback_available_at_basis,
            )
        )
    return drafts


def _normalized_roe_drafts(
    rows_by_date: dict[date, dict[str, Any]],
    *,
    instrument_id: int,
    adapter_id: str,
    source_snapshot_id: int,
    source_attempt_id: int | None,
    fallback_available_at: date,
    fallback_available_at_basis: str,
) -> list[FactDraft]:
    annual_rows = sorted(
        (
            (report_date, row, value)
            for report_date, row in rows_by_date.items()
            if report_date.month == 12
            and (value := _number(row.get("ROEJQ"))) is not None
        ),
        reverse=True,
    )[:3]
    if len(annual_rows) < 2:
        return []
    latest_date, latest_row, _ = annual_rows[0]
    notice_date = _date_or_none(latest_row.get("NOTICE_DATE"))
    values = [value for _, _, value in annual_rows]
    return [
        FactDraft(
            instrument_id=instrument_id,
            provider="eastmoney",
            adapter_id=adapter_id,
            metric_code="normalized_roe_3y",
            period_start=date(min(item[0].year for item in annual_rows), 1, 1),
            period_end=latest_date,
            period_type="annual",
            frequency="annual",
            basis="derived",
            currency=str(latest_row.get("CURRENCY") or "CNY"),
            unit="%",
            numeric_value=sum(values) / len(values),
            text_value=None,
            observed_at=latest_date,
            available_at=notice_date or fallback_available_at,
            available_at_basis=(
                "notice_date"
                if notice_date is not None
                else fallback_available_at_basis
            ),
            backtest_eligible=notice_date is not None,
            source_snapshot_id=source_snapshot_id,
            source_attempt_id=source_attempt_id,
            source_locator="derived.normalized_roe_3y",
            parser_version=FINANCIAL_PARSER_VERSION,
            quality_status="single_source",
            metadata={
                "formula": "mean of latest three annual ROEJQ values",
                "report_name": "RPT_F10_FINANCE_MAINFINADATA",
                "raw_field": "ROEJQ",
                "components": [
                    {"period_end": report_date.isoformat(), "value": value}
                    for report_date, _, value in annual_rows
                ],
            },
        )
    ]


def _normalized_eps_cycle_drafts(
    rows_by_date: dict[date, dict[str, Any]],
    *,
    instrument_id: int,
    adapter_id: str,
    source_snapshot_id: int,
    source_attempt_id: int | None,
    fallback_available_at: date,
    fallback_available_at_basis: str,
) -> list[FactDraft]:
    annual_rows = sorted(
        (
            (report_date, row)
            for report_date, row in rows_by_date.items()
            if report_date.month == 12
        ),
        reverse=True,
    )
    selected_roe: list[tuple[date, dict[str, Any], str, float]] = []
    for field_name in ("ROEKCJQ", "ROEJQ"):
        selected_roe = [
            (report_date, row, field_name, float(value))
            for report_date, row in annual_rows
            if (value := _number(row.get(field_name))) is not None
        ][:5]
        if len(selected_roe) >= 3:
            break
    latest_bps = max(
        (
            (report_date, row, float(value))
            for report_date, row in rows_by_date.items()
            if (value := _number(row.get("BPS"))) is not None
            and value > 0
        ),
        key=lambda item: item[0],
        default=None,
    )
    if len(selected_roe) < 3 or latest_bps is None:
        return []
    bps_date, bps_row, bps_value = latest_bps
    latest_roe_date, _, roe_field, _ = selected_roe[0]
    roe_values = [item[3] for item in selected_roe]
    normalized_eps = (median(roe_values) / 100) * bps_value
    notice_date = _date_or_none(bps_row.get("NOTICE_DATE"))
    return [
        FactDraft(
            instrument_id=instrument_id,
            provider="eastmoney",
            adapter_id=adapter_id,
            metric_code="normalized_eps_cycle",
            period_start=date(min(item[0].year for item in selected_roe), 1, 1),
            period_end=bps_date,
            period_type="annual",
            frequency="annual",
            basis="derived",
            currency=str(bps_row.get("CURRENCY") or "CNY"),
            unit="CNY/share",
            numeric_value=normalized_eps,
            text_value=None,
            observed_at=bps_date,
            available_at=notice_date or fallback_available_at,
            available_at_basis=(
                "notice_date"
                if notice_date is not None
                else fallback_available_at_basis
            ),
            backtest_eligible=notice_date is not None,
            source_snapshot_id=source_snapshot_id,
            source_attempt_id=source_attempt_id,
            source_locator="derived.normalized_eps_cycle",
            parser_version=FINANCIAL_PARSER_VERSION,
            quality_status="single_source",
            metadata={
                "formula": (
                    "median through-cycle ROE × latest book value per share"
                ),
                "report_name": "RPT_F10_FINANCE_MAINFINADATA",
                "roe_field": roe_field,
                "roe_sample_size": len(roe_values),
                "cycle_roe_pct": median(roe_values),
                "latest_bps": bps_value,
                "latest_bps_period_end": bps_date.isoformat(),
                "latest_roe_period_end": latest_roe_date.isoformat(),
                "components": [
                    {
                        "period_end": report_date.isoformat(),
                        "roe_pct": value,
                    }
                    for report_date, _, _, value in selected_roe
                ],
            },
        )
    ]


def _bank_income_ratio_drafts(
    rows: list[dict[str, Any]],
    *,
    instrument_id: int,
    adapter_id: str,
    source_snapshot_id: int,
    source_attempt_id: int | None,
    fallback_available_at: date,
    fallback_available_at_basis: str,
) -> list[FactDraft]:
    drafts: list[FactDraft] = []
    for index, row in enumerate(rows):
        report_date = _date(row.get("REPORT_DATE"))
        operating_income = _number(row.get("TOTAL_OPERATE_INCOME"))
        if operating_income is None or operating_income <= 0:
            continue
        notice_date = _date_or_none(row.get("NOTICE_DATE"))
        available_at = notice_date or fallback_available_at
        available_at_basis = (
            "notice_date"
            if notice_date is not None
            else fallback_available_at_basis
        )
        period_start, period_type, frequency = period_for_report_date(report_date)
        for metric_code, value, field_name in (
            (
                "cost_income_ratio",
                _ratio(
                    row.get("TOTAL_OPERATE_COST"),
                    operating_income,
                ),
                "TOTAL_OPERATE_COST",
            ),
            (
                "fee_commission_income_ratio",
                _ratio(
                    row.get("FEE_COMMISSION_NI"),
                    operating_income,
                ),
                "FEE_COMMISSION_NI",
            ),
            (
                "non_interest_income_ratio",
                _ratio(
                    operating_income - (_number(row.get("INTEREST_NI")) or 0.0),
                    operating_income,
                ),
                "INTEREST_NI",
            ),
        ):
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
                    basis="derived",
                    currency=str(row.get("CURRENCY") or "CNY"),
                    unit="%",
                    numeric_value=value,
                    text_value=None,
                    observed_at=report_date,
                    available_at=available_at,
                    available_at_basis=available_at_basis,
                    backtest_eligible=available_at_basis == "notice_date",
                    source_snapshot_id=source_snapshot_id,
                    source_attempt_id=source_attempt_id,
                    source_locator=(
                        f"derived.result.data[{index}].{field_name}"
                    ),
                    parser_version=FINANCIAL_PARSER_VERSION,
                    quality_status="single_source",
                    metadata={
                        "report_name": "RPT_DMSK_FN_INCOME",
                        "formula": metric_code,
                    },
                )
            )
    return drafts


def _ratio(numerator: object, denominator: float) -> float | None:
    value = _number(numerator)
    return value / denominator * 100 if value is not None else None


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
        revenue = _ttm_value_for_field(
            row=row,
            prior_annual=prior_annual,
            prior_same=prior_same,
            field_name="TOTALOPERATEREVE",
            report_date=report_date,
        )
        if revenue is not None:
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
                    metric_code="revenue_ttm",
                    unit="CNY",
                    value=revenue,
                    source_locator=(
                        f"derived.ttm.{report_date.isoformat()}.TOTALOPERATEREVE"
                    ),
                    metadata={
                        "formula": "prior_annual - prior_ytd + current_ytd",
                        "report_name": "RPT_F10_FINANCE_MAINFINADATA",
                        "raw_field": "TOTALOPERATEREVE",
                        "prior_annual_date": prior_annual_date.isoformat(),
                        "prior_same_date": (
                            _previous_year_date(report_date).isoformat()
                            if prior_same is not None
                            else None
                        ),
                    },
                )
            )
        operating_cash = _ttm_value_for_field(
            row=row,
            prior_annual=prior_annual,
            prior_same=prior_same,
            field_name="NETCASH_OPERATE_PK",
            report_date=report_date,
        )
        if operating_cash is not None:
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
                    metric_code="operating_cash_flow_ttm",
                    unit="CNY",
                    value=operating_cash,
                    source_locator=(
                        f"derived.ttm.{report_date.isoformat()}.NETCASH_OPERATE_PK"
                    ),
                    metadata={
                        "formula": "prior_annual - prior_ytd + current_ytd",
                        "report_name": "RPT_F10_FINANCE_MAINFINADATA",
                        "raw_field": "NETCASH_OPERATE_PK",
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
) -> tuple[tuple[str, str, str, float], ...]:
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
