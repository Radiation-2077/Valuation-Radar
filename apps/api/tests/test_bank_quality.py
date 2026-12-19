from __future__ import annotations

from datetime import date

import pytest

from app.data.normalizers.financials import normalize_financial_rows
from app.domain.bank_quality import score_bank_quality


def _fact(code: str, value: float, unit: str) -> dict[str, object]:
    return {
        "fact_id": f"fact:{code}",
        "metric_code": code,
        "value": value,
        "unit": unit,
        "period_end": "2026-09-30",
        "available_at": "2026-10-31",
    }


def test_bank_quality_scores_all_five_dimensions_from_bank_metrics() -> None:
    packet = {
        "facts": [
            _fact("npl_ratio", 0.94, "%"),
            _fact("provision_coverage_ratio", 389.39, "%"),
            _fact("loan_provision_ratio", 3.66, "%"),
            _fact("special_mention_ratio", 1.59, "%"),
            _fact("overdue_loan_ratio", 1.32, "%"),
            _fact("credit_cost", 0.72, "%"),
            _fact("capital_adequacy_ratio", 18.65, "%"),
            _fact("core_tier_1_capital_ratio", 14.39, "%"),
            _fact("roa", 0.8733, "%"),
            _fact("rorwa", 1.98, "%"),
            _fact("net_interest_margin", 1.82, "%"),
            _fact("cost_income_ratio", 48.09, "%"),
            _fact("roe_ttm", 11.47, "%"),
            _fact("loan_to_deposit_ratio", 72.65, "%"),
            _fact("deposit_cost", 0.97, "%"),
            _fact("demand_deposit_ratio", 48.76, "%"),
            _fact("liquidity_coverage_ratio", 201.23, "%"),
            _fact("net_stable_funding_ratio", 141.95, "%"),
            _fact("total_deposits", 10_258_911_000_000, "CNY"),
            _fact("total_liabilities", 12_369_990_000_000, "CNY"),
            _fact("fee_commission_income_ratio", 22.13, "%"),
            _fact("non_interest_income_ratio", 36.05, "%"),
            _fact("retail_customer_count", 236_000_000, "customers"),
            _fact("retail_aum", 18_707_931_000_000, "CNY"),
            _fact("msci_esg_rating_level", 3, "rating"),
        ]
    }

    result = score_bank_quality(packet)

    assert result["profile"] == "bank"
    assert result["status"] == "rated"
    assert result["score"] is not None
    assert result["score"] >= 80
    assert "gate_pass" not in result
    assert "银行五维" in result["summary"]
    assert [item["key"] for item in result["dimensions"]] == [
        "asset_quality",
        "capital_and_provisions",
        "profitability",
        "funding_and_liquidity",
        "franchise",
    ]
    assert all(item["score"] is not None for item in result["dimensions"])
    assert result["missing_inputs"] == []
    assert all(item["status"] == "rated" for item in result["dimensions"])


def test_bank_financial_normalizer_maps_core_bank_metrics() -> None:
    drafts = normalize_financial_rows(
        [
            {
                "REPORT_DATE": "2026-09-30 00:00:00",
                "NOTICE_DATE": "2026-10-31 00:00:00",
                "CURRENCY": "CNY",
                "NONPERLOAN": 0.94,
                "BLDKBBL": 389.39,
                "NEWCAPITALADER": 18.65,
                "HXYJBCZL": 14.39,
                "NET_INTEREST_MARGIN": 1.82,
                "LOAN_PROVISION_RATIO": 3.66,
                "LTDRR": 0.7265,
                "TOTALDEPOSITS": 10_000,
            }
        ],
        report_name="RPT_F10_FINANCE_MAINFINADATA",
        adapter_id="eastmoney.financials.indicators",
        instrument_id=2,
        source_snapshot_id=3,
        source_attempt_id=4,
        fallback_available_at=date(2026, 10, 31),
        fallback_available_at_basis="notice_date",
    )

    values = {draft.metric_code: draft.numeric_value for draft in drafts}
    assert values["npl_ratio"] == 0.94
    assert values["provision_coverage_ratio"] == 389.39
    assert values["capital_adequacy_ratio"] == 18.65
    assert values["core_tier_1_capital_ratio"] == 14.39
    assert values["net_interest_margin"] == 1.82
    assert values["loan_provision_ratio"] == 3.66
    assert values["loan_to_deposit_ratio"] == pytest.approx(72.65)


def test_insurance_financial_normalizer_maps_operating_metrics() -> None:
    drafts = normalize_financial_rows(
        [
            {
                "REPORT_DATE": "2026-09-30 00:00:00",
                "NOTICE_DATE": "2026-10-29 00:00:00",
                "CURRENCY": "CNY",
                "ROEJQ": 9.4,
                "SOLVENCY_AR": 198.1,
                "NET_ROI": 3.33,
                "NBV_LIFE": 30_987_000_000,
                "NBV_RATE": 24.0,
                "EARNED_PREMIUM": 422_944_000_000,
                "SURRENDER_RATE_LIFE": 0.64,
            },
            {
                "REPORT_DATE": "2025-12-31 00:00:00",
                "NOTICE_DATE": "2026-03-20 00:00:00",
                "CURRENCY": "CNY",
                "ROEJQ": 14.0,
                "SOLVENCY_AR": 193.3,
            },
            {
                "REPORT_DATE": "2024-12-31 00:00:00",
                "NOTICE_DATE": "2025-03-20 00:00:00",
                "CURRENCY": "CNY",
                "ROEJQ": 13.8,
            },
        ],
        report_name="RPT_F10_FINANCE_MAINFINADATA",
        adapter_id="eastmoney.financials.indicators",
        instrument_id=2,
        source_snapshot_id=3,
        source_attempt_id=4,
        fallback_available_at=date(2026, 10, 29),
        fallback_available_at_basis="notice_date",
    )

    values = {
        (draft.metric_code, draft.period_end): draft
        for draft in drafts
    }
    latest = date(2026, 9, 30)
    assert values[("solvency_adequacy_ratio", latest)].numeric_value == 198.1
    assert values[("net_investment_yield", latest)].numeric_value == 3.33
    assert values[("new_business_value", latest)].numeric_value == 30_987_000_000
    assert values[("new_business_margin", latest)].numeric_value == 24.0
    normalized = values[("normalized_roe_3y", date(2025, 12, 31))]
    assert normalized.numeric_value == pytest.approx((14.0 + 13.8) / 2)
    assert normalized.metadata["formula"] == (
        "mean of latest three annual ROEJQ values"
    )


def test_cyclical_normalized_eps_applies_cycle_roe_to_latest_book_value() -> None:
    drafts = normalize_financial_rows(
        [
            {
                "REPORT_DATE": "2025-12-31 00:00:00",
                "NOTICE_DATE": "2026-03-20 00:00:00",
                "CURRENCY": "CNY",
                "ROEKCJQ": 9.0,
                "ROEJQ": 10.0,
                "EPSKCJB": 9.0,
                "EPSJB": 10.0,
            },
            {
                "REPORT_DATE": "2024-12-31 00:00:00",
                "NOTICE_DATE": "2025-03-20 00:00:00",
                "CURRENCY": "CNY",
                "ROEKCJQ": 2.0,
                "ROEJQ": 3.0,
                "EPSKCJB": 2.0,
                "EPSJB": 2.5,
            },
            {
                "REPORT_DATE": "2023-12-31 00:00:00",
                "NOTICE_DATE": "2024-03-20 00:00:00",
                "CURRENCY": "CNY",
                "ROEKCJQ": 1.0,
                "ROEJQ": 2.0,
                "EPSKCJB": 1.0,
                "EPSJB": 1.2,
            },
            {
                "REPORT_DATE": "2026-09-30 00:00:00",
                "NOTICE_DATE": "2026-10-31 00:00:00",
                "CURRENCY": "CNY",
                "BPS": 10.0,
                "EPSKCJB": 12.0,
            },
        ],
        report_name="RPT_F10_FINANCE_MAINFINADATA",
        adapter_id="eastmoney.financials.indicators",
        instrument_id=2,
        source_snapshot_id=3,
        source_attempt_id=4,
        fallback_available_at=date(2026, 10, 31),
        fallback_available_at_basis="notice_date",
    )

    normalized = next(
        draft
        for draft in drafts
        if draft.metric_code == "normalized_eps_cycle"
    )
    assert normalized.numeric_value == pytest.approx(0.2)
    assert normalized.period_end == date(2026, 9, 30)
    assert normalized.metadata["roe_sample_size"] == 3
    assert normalized.metadata["cycle_roe_pct"] == pytest.approx(2.0)
    assert normalized.metadata["latest_bps"] == pytest.approx(10.0)


def test_financial_normalizer_derives_revenue_ttm_from_ytd_series() -> None:
    drafts = normalize_financial_rows(
        [
            {
                "REPORT_DATE": "2026-09-30 00:00:00",
                "NOTICE_DATE": "2026-10-31 00:00:00",
                "CURRENCY": "CNY",
                "TOTALOPERATEREVE": 300.0,
                "NETCASH_OPERATE_PK": 400.0,
            },
            {
                "REPORT_DATE": "2025-09-30 00:00:00",
                "NOTICE_DATE": "2025-10-31 00:00:00",
                "CURRENCY": "CNY",
                "TOTALOPERATEREVE": 200.0,
                "NETCASH_OPERATE_PK": 300.0,
            },
            {
                "REPORT_DATE": "2025-12-31 00:00:00",
                "NOTICE_DATE": "2026-03-20 00:00:00",
                "CURRENCY": "CNY",
                "TOTALOPERATEREVE": 800.0,
                "NETCASH_OPERATE_PK": 1000.0,
            },
        ],
        report_name="RPT_F10_FINANCE_MAINFINADATA",
        adapter_id="eastmoney.financials.indicators",
        instrument_id=2,
        source_snapshot_id=3,
        source_attempt_id=4,
        fallback_available_at=date(2026, 10, 31),
        fallback_available_at_basis="notice_date",
    )

    revenue_ttm = next(
        draft for draft in drafts if draft.metric_code == "revenue_ttm"
    )
    assert revenue_ttm.numeric_value == pytest.approx(900.0)
    assert revenue_ttm.metadata["formula"] == (
        "prior_annual - prior_ytd + current_ytd"
    )
    operating_cash_ttm = next(
        draft
        for draft in drafts
        if draft.metric_code == "operating_cash_flow_ttm"
    )
    assert operating_cash_ttm.numeric_value == pytest.approx(1100.0)
