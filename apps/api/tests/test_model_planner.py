from __future__ import annotations

from app.valuation.analysis_models import ANALYSIS_MODEL_IDS
from app.valuation.model_planner import (
    _BUILDERS,
    _forward_peg_eps,
    _newest_fact,
    _required_return_for_market,
)


def test_analysis_model_catalog_matches_planner_builders() -> None:
    assert set(_BUILDERS) == ANALYSIS_MODEL_IDS


def test_newest_fact_prefers_latest_period_across_eps_aliases() -> None:
    facts = {
        "eps_ttm_deduct_basic": {
            "fact_id": "fact:deduct",
            "metric_code": "eps_ttm_deduct_basic",
            "period_end": "2026-06-30",
            "available_at": "2026-08-29",
            "value": 5.79,
        },
        "eps_ttm_basic": {
            "fact_id": "fact:basic",
            "metric_code": "eps_ttm_basic",
            "period_end": "2026-09-30",
            "available_at": "2026-10-31",
            "value": 5.84,
        },
    }
    selected = _newest_fact(
        facts,
        ("eps_ttm_deduct_basic", "eps_ttm_basic"),
    )
    assert selected is facts["eps_ttm_basic"]


def test_newest_fact_uses_alias_priority_for_same_period() -> None:
    facts = {
        "eps_ttm_deduct_basic": {
            "fact_id": "fact:deduct",
            "period_end": "2026-09-30",
            "value": 5.0,
        },
        "eps_ttm_basic": {
            "fact_id": "fact:basic",
            "period_end": "2026-09-30",
            "value": 5.84,
        },
    }
    selected = _newest_fact(
        facts,
        ("eps_ttm_deduct_basic", "eps_ttm_basic"),
    )
    assert selected is facts["eps_ttm_deduct_basic"]


def test_peg_uses_nearest_visible_forward_eps() -> None:
    facts = {
        "consensus.eps_forecast_1": {
            "fact_id": "fact:fy2026",
            "metric_code": "consensus.eps_forecast_1",
            "period_end": "2026-12-31",
            "value": 4.012,
        },
        "consensus.eps_forecast_2": {
            "fact_id": "fact:fy2027",
            "metric_code": "consensus.eps_forecast_2",
            "period_end": "2027-12-31",
            "value": 5.3481,
        },
    }

    selected = _forward_peg_eps(
        {"analysis_date": "2026-12-07"},
        facts,
    )

    assert selected is facts["consensus.eps_forecast_1"]


def test_market_required_returns_use_recorded_a_and_h_values() -> None:
    assumptions = {
        "required_return_a": {"value": 11.5},
        "h_share_premium": {"value": 1.0},
        "required_return_h": {"value": 12.5},
    }
    assert _required_return_for_market(assumptions, "A") == 11.5
    assert _required_return_for_market(assumptions, "H") == 12.5


def test_market_required_return_uses_neutral_baseline_when_missing() -> None:
    assumptions = {
        "h_share_premium": {"value": 1.0},
    }
    assert _required_return_for_market(assumptions, "A") == 9.0
    assert _required_return_for_market(assumptions, "H") == 10.0
