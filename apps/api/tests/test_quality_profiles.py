from __future__ import annotations

import pytest

from app.domain.quality_profiles import quality_profile_for, score_quality_profile


def _packet() -> dict:
    values = {
        "revenue": 100_000_000_000,
        "net_profit_parent": 12_000_000_000,
        "net_profit_ttm": 13_000_000_000,
        "operating_cash_flow": 16_000_000_000,
        "total_assets": 500_000_000_000,
        "total_liabilities": 260_000_000_000,
        "roe_ttm": 13.5,
        "roa": 2.4,
        "eps_ttm_basic": 3.6,
        "dividend.cash_per_share_ttm": 1.7,
        "fee_commission_income_ratio": 18.0,
    }
    return {
        "facts": [
            {
                "fact_id": f"fact:{index}",
                "metric_code": code,
                "value": value,
                "period_end": "2026-09-30",
            }
            for index, (code, value) in enumerate(values.items(), start=1)
        ]
    }


@pytest.mark.parametrize(
    ("path", "industry", "profile"),
    [
        ("stable", "食品饮料", "stable"),
        ("cyclical", "煤炭行业", "cyclical"),
        ("cyclical", "证券", "broker"),
        ("financial", "证券", "broker"),
        ("financial", "保险", "insurance"),
    ],
)
def test_non_bank_quality_profiles_have_five_deterministic_dimensions(
    path: str,
    industry: str,
    profile: str,
) -> None:
    result = score_quality_profile(
        _packet(),
        path=path,
        industry=industry,
    )

    assert result["profile"] == profile
    assert len(result["dimensions"]) == 5
    assert result["score"] is not None
    assert all("score" in dimension for dimension in result["dimensions"])
    assert all(dimension["metrics"] for dimension in result["dimensions"])
    assert all(
        all(metric["display"] for metric in dimension["metrics"])
        for dimension in result["dimensions"]
    )
    if profile == "cyclical":
        dimensions = {
            dimension["key"]: dimension
            for dimension in result["dimensions"]
        }
        cost_metric = dimensions["cost_and_resource"]["metrics"][0]
        safety_metric = dimensions["financial_safety"]["metrics"][0]
        assert cost_metric["display"] == "净利率 13.00%"
        assert safety_metric["display"] == "资产负债率 52.00%"
        assert safety_metric["score"] == pytest.approx(5.6)
    assert quality_profile_for(path, industry) == profile


def test_general_financial_path_is_not_assumed_to_be_bank() -> None:
    assert quality_profile_for("financial", "食品饮料") == "financial"
    assert quality_profile_for("financial", "银行") == "bank"


def test_quality_profile_uses_frozen_company_name() -> None:
    packet = _packet()
    packet["instrument"] = {
        "name": "中国平安",
        "industry": "综合金融",
    }

    result = score_quality_profile(
        packet,
        path="financial",
        industry="综合金融",
    )

    assert result["profile"] == "insurance"
    assert result["profile_label"] == "保险"


def test_low_quality_score_explains_lowest_dimensions_without_blocking() -> None:
    packet = _packet()
    next(
        fact
        for fact in packet["facts"]
        if fact["metric_code"] == "operating_cash_flow"
    )["value"] = -500_000_000

    result = score_quality_profile(
        packet,
        path="stable",
        industry="纺织制造",
    )

    assert "gate_pass" not in result
    assert result["score"] is not None
    assert result["score"] < 60
    assert "盈利质量" in result["summary"]


def test_insurance_quality_uses_disclosed_operating_metrics() -> None:
    packet = _packet()
    packet["facts"].extend(
        [
            {
                "fact_id": "fact:solvency",
                "metric_code": "solvency_adequacy_ratio",
                "value": 198.1,
                "unit": "%",
                "period_end": "2026-06-30",
            },
            {
                "fact_id": "fact:invest-yield",
                "metric_code": "net_investment_yield",
                "value": 3.33,
                "unit": "%",
                "period_end": "2026-09-30",
            },
            {
                "fact_id": "fact:surrender",
                "metric_code": "surrender_rate_life",
                "value": 0.64,
                "unit": "%",
                "period_end": "2026-06-30",
            },
            {
                "fact_id": "fact:nbv",
                "metric_code": "new_business_value",
                "value": 30_987_000_000,
                "unit": "CNY",
                "period_end": "2026-09-30",
            },
            {
                "fact_id": "fact:nbv-margin",
                "metric_code": "new_business_margin",
                "value": 24.0,
                "unit": "%",
                "period_end": "2026-09-30",
            },
            {
                "fact_id": "fact:normalized-roe",
                "metric_code": "normalized_roe_3y",
                "value": 12.5,
                "unit": "%",
                "period_end": "2025-12-31",
            },
            {
                "fact_id": "fact:premium",
                "metric_code": "earned_premium",
                "value": 422_944_000_000,
                "unit": "CNY",
                "period_end": "2026-09-30",
            },
            {
                "fact_id": "fact:cost-income",
                "metric_code": "cost_income_ratio",
                "value": 81.93,
                "unit": "%",
                "period_end": "2026-09-30",
            },
        ]
    )

    result = score_quality_profile(
        packet,
        path="financial",
        industry="保险",
    )
    dimensions = {
        dimension["key"]: dimension
        for dimension in result["dimensions"]
    }

    solvency = dimensions["solvency"]["metrics"][0]
    investment = dimensions["investment_asset_quality"]["metrics"]
    assert solvency["label"] == "综合偿付能力充足率"
    assert solvency["value"] == 198.1
    assert solvency["score"] > 6
    assert [item["label"] for item in investment] == [
        "净投资收益率",
        "退保率",
    ]
    assert all(item["label"] != "ROA" for item in investment)
    assert "综合偿付能力充足率 198.1%" in result["summary"]
    assert "净投资收益率 3.33%" in result["summary"]
