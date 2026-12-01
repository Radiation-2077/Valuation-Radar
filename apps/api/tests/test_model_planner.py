from __future__ import annotations

from app.valuation.model_planner import _newest_fact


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
