from __future__ import annotations

import pytest

from app.domain.asset_classification import classify_asset_profile
from app.valuation.analysis_models import ANALYSIS_MODEL_IDS
from app.valuation.model_contract import analysis_models_for_packet
from app.valuation.model_planner import (
    _BUILDERS,
    _build_normalized_pe,
    _build_peg,
    _forward_peg_eps,
    _newest_fact,
    _pb_roe_facts,
    _required_return_for_market,
)
from app.valuation.type_defaults import apply_type_default_bounds


def test_analysis_model_catalog_matches_planner_builders() -> None:
    assert set(_BUILDERS) == ANALYSIS_MODEL_IDS


def test_normalized_pe_does_not_fall_back_to_current_eps() -> None:
    facts = {
        "eps_ttm_basic": {
            "fact_id": "fact:current",
            "metric_code": "eps_ttm_basic",
            "period_end": "2026-09-30",
            "value": 12.0,
        }
    }

    inputs, errors = _build_normalized_pe(
        packet={},
        facts=facts,
        assumptions={
            "fair_pe_low": {"value": 8},
            "fair_pe_mid": {"value": 10},
            "fair_pe_high": {"value": 12},
        },
        current_price=None,
    )

    assert errors == [
        {
            "model_id": "normalized_earnings_pe",
            "field": "normalized_eps",
            "message": "missing normalized_eps_cycle fact",
        }
    ]
    assert "normalized_eps" not in inputs.values


def test_peg_requires_forward_consensus_and_explicit_target() -> None:
    facts = {
        "eps_ttm_basic": {
            "fact_id": "fact:current",
            "metric_code": "eps_ttm_basic",
            "period_end": "2026-09-30",
            "value": 12.0,
        }
    }

    inputs, errors = _build_peg(
        packet={"analysis_date": "2026-12-19"},
        facts=facts,
        assumptions={
            "growth_pct": {"value": 15.0},
            "target_peg": {"value": 1.0},
        },
        current_price={
            "fact_id": "quote:a",
            "value": 40.0,
        },
    )

    assert errors == [
        {
            "model_id": "peg",
            "field": "eps",
            "message": "missing forward consensus EPS fact",
        }
    ]
    assert "eps" not in inputs.values


def test_expected_growth_is_not_clamped_to_terminal_growth() -> None:
    assumptions = [
        {"key": "long_term_growth", "value": 4.0, "unit": "%/年"},
        {"key": "expected_growth", "value": 25.0, "unit": "%/年"},
    ]

    apply_type_default_bounds(
        assumptions,
        packet_summary={
            "instrument": {
                "name": "高成长公司",
                "industry": "软件",
                "path": "stable",
            }
        },
        evidence_refs=["fact:growth"],
    )

    values = {item["key"]: item["value"] for item in assumptions}
    assert values["expected_growth"] == pytest.approx(25.0)


def test_sustainable_roe_caps_non_cyclicals_but_not_cyclicals() -> None:
    facts = {
        "normalized_roe_3y": {
            "fact_id": "fact:normalized",
            "value": 14.72,
        },
        "roe_ttm": {
            "fact_id": "fact:ttm",
            "value": 11.47,
        },
    }
    bank_packet = {
        "instrument": {
            "name": "招商银行",
            "industry": "银行",
            "path": "financial",
        },
        "path_candidates": [{"path": "financial"}],
    }
    cyclical_packet = {
        "instrument": {
            "name": "周期公司",
            "industry": "钢铁",
            "path": "cyclical",
        },
        "path_candidates": [{"path": "cyclical"}],
    }
    insurance_packet = {
        "instrument": {
            "name": "中国平安",
            "industry": "保险",
            "path": "financial",
        },
        "path_candidates": [{"path": "financial"}],
    }

    _, _, bank_caps = _pb_roe_facts(bank_packet, facts)
    _, _, cyclical_caps = _pb_roe_facts(cyclical_packet, facts)
    _, _, insurance_caps = _pb_roe_facts(insurance_packet, facts)

    assert bank_caps is True
    assert cyclical_caps is False
    assert insurance_caps is False


def test_model_candidates_follow_company_profile_not_only_path() -> None:
    bank = analysis_models_for_packet(
        {
            "instrument": {
                "name": "招商银行",
                "industry": "银行",
                "path": "financial",
            },
            "path_candidates": [{"path": "financial"}],
        }
    )
    broker = analysis_models_for_packet(
        {
            "instrument": {
                "name": "中信证券",
                "industry": "证券",
                "path": "financial",
            },
            "path_candidates": [{"path": "financial"}],
        }
    )
    insurer = analysis_models_for_packet(
        {
            "instrument": {
                "name": "中国平安",
                "industry": "保险",
                "path": "financial",
            },
            "path_candidates": [{"path": "financial"}],
        }
    )

    assert "pev_sensitivity" not in bank
    assert "pev_sensitivity" not in broker
    assert "pev_sensitivity" in insurer
    assert classify_asset_profile(
        path="financial",
        industry="证券",
        name="中信证券",
    ) == "broker"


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
