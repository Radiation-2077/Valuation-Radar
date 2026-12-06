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
    assert quality_profile_for(path, industry) == profile
