from __future__ import annotations

import pytest

from app.data.packet.contracts import validate_contract
from app.valuation.contracts import ModelInputs
from app.valuation.engine import (
    ModelExecutionError,
    build_calculation_trace,
    execute_models,
    registry_fingerprint,
    run_model,
)
from app.valuation.model_planner import (
    ModelPlanningError,
    plan_market_card_models,
    plan_selected_models,
)
from app.valuation.registry import MODEL_REGISTRY, REGISTRY_VERSION, get_model, models_for_path


def refs(*keys: str) -> dict[str, str]:
    return {key: f"metric:{key}" for key in keys}


def test_stable_path_can_fallback_to_pb_roe() -> None:
    stable_models = {
        definition.model_id for definition in models_for_path("stable")
    }
    assert {"gordon_reverse", "peg", "pb_roe"} <= stable_models


def test_common_outcome_models_are_deterministic() -> None:
    safety = run_model(
        get_model("safety_margin"),
        ModelInputs(
            values={"fair_value": 100, "current_price": 80},
            refs=refs("fair_value", "current_price"),
        ),
        run_id="run:models",
    )
    assert safety["outputs"]["safety_margin"] == pytest.approx(0.2)

    expected_return = run_model(
        get_model("expected_return_total"),
        ModelInputs(
            values={
                "dividend": 3.0,
                "growth": 4.0,
                "fx": 0.0,
                "valuation": 2.0,
            },
            refs=refs("dividend", "growth", "fx", "valuation"),
        ),
        run_id="run:models",
    )
    assert expected_return["outputs"]["expected_return_total"] == pytest.approx(9.0)

    positions = run_model(
        get_model("position_tranches"),
        ModelInputs(values={}),
        run_id="run:models",
    )
    assert positions["outputs"]["allocation_total"] == pytest.approx(1)


def test_cyclical_registry_exposes_pb_roe_for_brokers() -> None:
    assert "pb_roe" in {
        model.model_id for model in models_for_path("cyclical")
    }


def test_bank_pb_roe_matches_manual_calculation() -> None:
    result = run_model(
        get_model("pb_roe"),
        ModelInputs(
            values={
                "roe": 0.12,
                "growth": 0.03,
                "required_return": 0.09,
                "book_value_per_share": 46.87,
            },
            refs=refs(
                "roe",
                "growth",
                "required_return",
                "book_value_per_share",
            ),
        ),
        run_id="run:models",
    )
    assert result["outputs"]["fair_pb"] == pytest.approx(1.5)
    assert result["outputs"]["fair_price"] == pytest.approx(70.305)
    assert result["outputs"]["fair_price_low"] < result["outputs"]["fair_price"]
    assert result["outputs"]["fair_price_high"] > result["outputs"]["fair_price"]


def test_pb_roe_caps_historical_roe_with_current_ttm_roe() -> None:
    result = run_model(
        get_model("pb_roe"),
        ModelInputs(
            values={
                "roe": 14.7166666667,
                "roe_ttm": 11.4709547787,
                "growth": 4.0,
                "required_return": 11.5,
                "book_value_per_share": 46.87,
            },
            refs=refs(
                "roe",
                "roe_ttm",
                "growth",
                "required_return",
                "book_value_per_share",
            ),
            parameters={"use_ttm_cap": 1.0},
        ),
        run_id="run:roe-cap",
    )

    assert result["outputs"]["effective_roe"] == pytest.approx(11.4709547787)
    assert result["outputs"]["fair_pb"] == pytest.approx(0.9961273038)
    assert result["outputs"]["fair_price"] == pytest.approx(46.6884867303)


def test_financial_pb_roe_uses_normalized_roe_and_market_return() -> None:
    packet = {
        "codes": {"A": "601318.SH", "H": "02318.HK"},
        "path_candidates": [{"path": "financial"}],
        "facts": [
            {
                "fact_id": "fact:normalized-roe",
                "metric_code": "normalized_roe_3y",
                "value": 12.5,
                "period_end": "2025-12-31",
                "available_at": "2026-03-27",
            },
            {
                "fact_id": "fact:bps",
                "metric_code": "book_value_per_share",
                "value": 57.674,
                "period_end": "2026-09-30",
                "available_at": "2026-10-29",
            },
            {
                "fact_id": "fact:eps",
                "metric_code": "eps_ttm_basic",
                "value": 5.67,
                "period_end": "2026-09-30",
                "available_at": "2026-10-29",
            },
            {
                "fact_id": "fact:dividend",
                "metric_code": "dividend.cash_per_share_ttm",
                "value": 2.73,
                "period_end": "2026-12-06",
                "available_at": "2026-12-06",
            },
            {
                "fact_id": "quote:a",
                "metric_code": "quote.price_a",
                "value": 55.13,
                "period_end": "2026-12-04",
                "available_at": "2026-12-04",
            },
            {
                "fact_id": "quote:h",
                "metric_code": "quote.price_h",
                "value": 51.45,
                "period_end": "2026-12-04",
                "available_at": "2026-12-04",
            },
            {
                "fact_id": "macro:fx",
                "metric_code": "macro.hkd_cny",
                "value": 0.8515,
                "period_end": "2026-12-06",
                "available_at": "2026-12-06",
            },
            {
                "fact_id": "macro:cn",
                "metric_code": "macro.rf_cny",
                "value": 1.558,
                "period_end": "2026-12-06",
                "available_at": "2026-12-06",
            },
        ],
    }
    judgment = {
        "assumptions": [
            {"key": "long_term_growth", "value": 3.0},
            {"key": "required_return_a", "value": 11.5},
            {"key": "required_return_h", "value": 15.0},
            {"key": "h_share_premium", "value": 3.5},
            {"key": "dividend_tax_rate_a", "value": 0.0},
            {"key": "dividend_tax_rate_h", "value": 20.0},
            {"key": "dividend_tax_rate", "value": 20.0},
            {"key": "expected_growth", "value": 3.0},
            {"key": "expected_fx", "value": 0.0},
            {"key": "expected_valuation", "value": 0.0},
            {"key": "expected_valuation_h", "value": 7.5},
            {"key": "stress_price", "value": 50.0},
            {"key": "stress_price_h", "value": 40.0},
        ],
        "model_selection": [{"model_id": "pb_roe"}],
    }

    primary = plan_selected_models(packet, judgment)
    assert primary[0].inputs.values["roe"] == pytest.approx(12.5)
    assert primary[0].inputs.refs["roe"] == "fact:normalized-roe"

    planned = plan_market_card_models(
        packet,
        judgment,
        [
            {
                "model_id": "pb_roe",
                "market": None,
                "outputs": {
                    "fair_price_low": 54.79,
                    "fair_price_mid": 64.459,
                    "fair_price_high": 74.128,
                },
            }
        ],
    )
    h_model = next(
        item
        for item in planned
        if item.definition.model_id == "pb_roe" and item.inputs.market == "H"
    )
    assert h_model.inputs.values["roe"] == pytest.approx(12.5)
    assert h_model.inputs.values["required_return"] == pytest.approx(15.0)
    assert h_model.inputs.refs["required_return"] == "assumption:required_return_h"
    market_h = next(
        item
        for item in planned
        if item.definition.model_id == "market_valuation_metrics"
        and item.inputs.market == "H"
    )
    assert market_h.inputs.values["tax_rate"] == pytest.approx(0.2)
    expected_h = next(
        item
        for item in planned
        if item.definition.model_id == "expected_return_total"
        and item.inputs.market == "H"
    )
    assert expected_h.inputs.values["valuation"] == pytest.approx(7.5)
    assert expected_h.inputs.refs["valuation"] == (
        "assumption:expected_valuation_h"
    )
    drawdown_h = next(
        item
        for item in planned
        if item.definition.model_id == "maximum_drawdown"
        and item.inputs.market == "H"
    )
    assert drawdown_h.inputs.values["stress_value"] == pytest.approx(
        40.0 / 0.8515
    )
    assert drawdown_h.inputs.refs["stress_value"] == (
        "assumption:stress_price_h"
    )


def _h_only_packet() -> dict:
    return {
        "codes": {"H": "00700.HK"},
        "analysis_date": "2026-12-06",
        "path_candidates": [{"path": "stable"}],
        "facts": [
            {
                "fact_id": "fact:bps",
                "metric_code": "book_value_per_share",
                "value": 20.0,
                "period_end": "2026-09-30",
                "available_at": "2026-10-29",
            },
            {
                "fact_id": "fact:eps",
                "metric_code": "eps_ttm_basic",
                "value": 5.0,
                "period_end": "2026-09-30",
                "available_at": "2026-10-29",
            },
            {
                "fact_id": "fact:consensus",
                "metric_code": "consensus.eps_forecast_1",
                "value": 5.5,
                "period_end": "2026-12-31",
                "available_at": "2026-11-30",
            },
            {
                "fact_id": "fact:dividend",
                "metric_code": "dividend.cash_per_share_ttm",
                "value": 2.0,
                "period_end": "2026-12-06",
                "available_at": "2026-12-06",
            },
            {
                "fact_id": "quote:h",
                "metric_code": "quote.price_h",
                "value": 100.0,
                "period_end": "2026-12-04",
                "available_at": "2026-12-04",
            },
            {
                "fact_id": "macro:fx",
                "metric_code": "macro.hkd_cny",
                "value": 0.8,
                "period_end": "2026-12-06",
                "available_at": "2026-12-06",
            },
            {
                "fact_id": "macro:cn",
                "metric_code": "macro.rf_cny",
                "value": 1.5,
                "period_end": "2026-12-06",
                "available_at": "2026-12-06",
            },
        ],
    }


def test_h_only_gordon_uses_h_return_and_converted_price() -> None:
    packet = _h_only_packet()
    judgment = {
        "assumptions": [
            {"key": "long_term_growth", "value": 3.0},
            {"key": "required_return_a", "value": 9.0},
            {"key": "required_return_h", "value": 10.0},
            {"key": "h_share_premium", "value": 1.0},
            {"key": "dividend_tax_rate_a", "value": 0.0},
            {"key": "dividend_tax_rate_h", "value": 20.0},
            {"key": "dividend_tax_rate", "value": 20.0},
            {"key": "expected_growth", "value": 3.0},
            {"key": "expected_fx", "value": 0.0},
            {"key": "expected_valuation", "value": 0.0},
        ],
        "model_selection": [{"model_id": "gordon_reverse"}],
    }

    primary = plan_selected_models(packet, judgment)
    gordon = next(
        item for item in primary
        if item.definition.model_id == "gordon_reverse"
    )
    assert gordon.inputs.values["required_return"] == pytest.approx(0.1)
    assert gordon.inputs.values["current_price"] == pytest.approx(80.0)
    assert gordon.inputs.refs["required_return"] == "assumption:required_return_h"
    assert gordon.inputs.refs["current_price"] == (
        "model:local_currency_to_cny.outputs.value_cny"
    )

    planned = plan_market_card_models(
        packet,
        judgment,
        [
            {
                "model_id": "gordon_reverse",
                "market": None,
                "outputs": {
                    "fair_value_low": 24.0,
                    "fair_value_mid": 28.5714285714,
                    "fair_value_high": 34.0,
                },
            }
        ],
    )
    h_gordon = next(
        item
        for item in planned
        if item.definition.model_id == "gordon_reverse"
        and item.inputs.market == "H"
    )
    assert h_gordon.inputs.values["required_return"] == pytest.approx(0.1)
    assert h_gordon.inputs.values["current_price"] == pytest.approx(80.0)
    assert h_gordon.inputs.refs["current_price"] == (
        "model:local_currency_to_cny@H.outputs.value_cny"
    )
    h_conversion = next(
        item
        for item in planned
        if item.definition.model_id == "currency_convert_range"
        and item.inputs.market == "H"
    )
    assert h_conversion.inputs.refs["mid"] == (
        "model:gordon_reverse@H.outputs.fair_value_mid"
    )


def test_h_market_peg_uses_converted_current_price() -> None:
    packet = _h_only_packet()
    judgment = {
        "assumptions": [
            {"key": "growth_pct", "value": 10.0},
            {"key": "target_peg", "value": 1.0},
            {"key": "target_peg_h", "value": 1.0},
            {"key": "long_term_growth", "value": 3.0},
            {"key": "required_return_a", "value": 9.0},
            {"key": "required_return_h", "value": 10.0},
            {"key": "h_share_premium", "value": 1.0},
            {"key": "dividend_tax_rate_a", "value": 0.0},
            {"key": "dividend_tax_rate_h", "value": 20.0},
            {"key": "dividend_tax_rate", "value": 20.0},
            {"key": "expected_growth", "value": 3.0},
            {"key": "expected_fx", "value": 0.0},
            {"key": "expected_valuation", "value": 0.0},
        ],
        "model_selection": [{"model_id": "peg"}],
    }

    primary = plan_selected_models(packet, judgment)
    peg = next(
        item for item in primary
        if item.definition.model_id == "peg"
    )
    assert peg.inputs.values["current_price"] == pytest.approx(80.0)
    assert peg.inputs.refs["current_price"] == (
        "model:local_currency_to_cny.outputs.value_cny"
    )

    planned = plan_market_card_models(
        packet,
        judgment,
        [
            {
                "model_id": "peg",
                "market": None,
                "outputs": {
                    "fair_price_low": 44.0,
                    "fair_price_mid": 55.0,
                    "fair_price_high": 66.0,
                },
            }
        ],
    )
    h_peg = next(
        item
        for item in planned
        if item.definition.model_id == "peg"
        and item.inputs.market == "H"
    )
    assert h_peg.inputs.values["current_price"] == pytest.approx(80.0)
    assert h_peg.inputs.refs["current_price"] == (
        "model:local_currency_to_cny@H.outputs.value_cny"
    )


def test_market_card_without_dividend_does_not_block_pb_roe() -> None:
    packet = {
        "codes": {"A": "600001.SH"},
        "path_candidates": [{"path": "stable"}],
        "facts": [
            {
                "fact_id": "fact:price",
                "metric_code": "quote.price_a",
                "value": 40.0,
                "period_end": "2026-12-18",
            },
            {
                "fact_id": "fact:eps",
                "metric_code": "eps_ttm_basic",
                "value": 5.0,
                "period_end": "2026-09-30",
            },
            {
                "fact_id": "fact:bps",
                "metric_code": "book_value_per_share",
                "value": 50.0,
                "period_end": "2026-09-30",
            },
            {
                "fact_id": "fact:roe",
                "metric_code": "roe_ttm",
                "value": 15.0,
                "period_end": "2026-09-30",
            },
            {
                "fact_id": "macro:rf",
                "metric_code": "macro.rf_cny",
                "value": 2.0,
                "period_end": "2026-12-18",
            },
        ],
    }
    judgment = {
        "assumptions": [
            {"key": "long_term_growth", "value": 3.0},
            {"key": "required_return_a", "value": 9.0},
            {"key": "required_return_h", "value": 10.0},
            {"key": "h_share_premium", "value": 1.0},
            {"key": "expected_growth", "value": 3.0},
            {"key": "expected_fx", "value": 0.0},
            {"key": "expected_valuation", "value": 0.0},
            {"key": "stress_price", "value": 30.0},
        ],
        "model_selection": [{"model_id": "pb_roe"}],
    }

    planned = plan_market_card_models(
        packet,
        judgment,
        [
            {
                "model_id": "pb_roe",
                "market": None,
                "outputs": {
                    "fair_price_low": 50.0,
                    "fair_price_mid": 60.0,
                    "fair_price_high": 70.0,
                },
            }
        ],
    )

    market_metrics = next(
        item
        for item in planned
        if item.definition.model_id == "market_valuation_metrics"
    )
    assert "dividend_per_share" not in market_metrics.inputs.values
    assert not any(
        item.definition.model_id == "dividend_attractiveness"
        for item in planned
    )


def test_dividend_attractiveness_uses_actual_cash_coverage() -> None:
    packet = {
        "codes": {"A": "600001.SH"},
        "path_candidates": [{"path": "financial"}],
        "facts": [
            {
                "fact_id": "fact:price",
                "metric_code": "quote.price_a",
                "value": 40.0,
                "period_end": "2026-12-18",
            },
            {
                "fact_id": "fact:eps",
                "metric_code": "eps_ttm_basic",
                "value": 5.0,
                "period_end": "2026-09-30",
            },
            {
                "fact_id": "fact:bps",
                "metric_code": "book_value_per_share",
                "value": 50.0,
                "period_end": "2026-09-30",
            },
            {
                "fact_id": "fact:roe",
                "metric_code": "roe_ttm",
                "value": 12.0,
                "period_end": "2026-09-30",
            },
            {
                "fact_id": "fact:equity",
                "metric_code": "equity_parent",
                "value": 1_000.0,
                "period_end": "2026-09-30",
            },
            {
                "fact_id": "fact:dividend",
                "metric_code": "dividend.cash_per_share_ttm",
                "value": 2.0,
                "period_end": "2026-12-18",
            },
            {
                "fact_id": "fact:cfo",
                "metric_code": "operating_cash_flow_ttm",
                "value": 210.0,
                "period_end": "2026-09-30",
            },
            {
                "fact_id": "macro:rf",
                "metric_code": "macro.rf_cny",
                "value": 2.0,
                "period_end": "2026-12-18",
            },
        ],
    }
    judgment = {
        "assumptions": [
            {"key": "long_term_growth", "value": 3.0},
            {"key": "required_return_a", "value": 9.0},
            {"key": "required_return_h", "value": 10.0},
            {"key": "h_share_premium", "value": 1.0},
            {"key": "expected_growth", "value": 3.0},
            {"key": "expected_fx", "value": 0.0},
            {"key": "expected_valuation", "value": 0.0},
            {"key": "stress_price", "value": 30.0},
        ],
        "model_selection": [{"model_id": "pb_roe"}],
    }

    planned = plan_market_card_models(
        packet,
        judgment,
        [
            {
                "model_id": "pb_roe",
                "market": None,
                "outputs": {
                    "fair_price_low": 50.0,
                    "fair_price_mid": 60.0,
                    "fair_price_high": 70.0,
                },
            }
        ],
    )

    dividend = next(
        item
        for item in planned
        if item.definition.model_id == "dividend_attractiveness"
    )
    assert dividend.inputs.values["operating_cash_flow"] == pytest.approx(210.0)
    assert dividend.inputs.values["dividend_per_share"] == pytest.approx(2.0)


def test_loss_making_growth_company_can_use_growth_scenario() -> None:
    packet = {
        "codes": {"A": "688001.SH"},
        "analysis_date": "2026-12-19",
        "path_candidates": [{"path": "stable"}],
        "facts": [
            {
                "fact_id": "fact:price",
                "metric_code": "quote.price_a",
                "value": 40.0,
                "period_end": "2026-12-18",
            },
            {
                "fact_id": "fact:eps",
                "metric_code": "eps_ttm_basic",
                "value": -1.5,
                "period_end": "2026-09-30",
            },
            {
                "fact_id": "fact:bps",
                "metric_code": "book_value_per_share",
                "value": 20.0,
                "period_end": "2026-09-30",
            },
            {
                "fact_id": "fact:equity",
                "metric_code": "equity_parent",
                "value": 1_000.0,
                "period_end": "2026-09-30",
            },
            {
                "fact_id": "fact:revenue-ttm",
                "metric_code": "revenue_ttm",
                "value": 2_000.0,
                "period_end": "2026-09-30",
            },
            {
                "fact_id": "macro:rf",
                "metric_code": "macro.rf_cny",
                "value": 2.0,
                "period_end": "2026-12-18",
            },
        ],
    }
    judgment = {
        "assumptions": [
            {"key": "long_term_growth", "value": 12.0},
            {"key": "required_return_a", "value": 9.0},
            {"key": "required_return_h", "value": 10.0},
            {"key": "h_share_premium", "value": 1.0},
            {"key": "fair_ps_low", "value": 2.0},
            {"key": "fair_ps_mid", "value": 3.0},
            {"key": "fair_ps_high", "value": 4.0},
            {"key": "expected_growth", "value": 18.0},
            {"key": "expected_fx", "value": 0.0},
            {"key": "expected_valuation", "value": 0.0},
            {"key": "stress_price", "value": 20.0},
        ],
        "model_selection": [{"model_id": "growth_scenario"}],
    }

    planned = plan_market_card_models(
        packet,
        judgment,
        [
            {
                "model_id": "growth_scenario",
                "market": None,
                "outputs": {
                    "fair_price_low": 40.0,
                    "fair_price_mid": 60.0,
                    "fair_price_high": 80.0,
                },
            }
        ],
    )

    safety = next(
        item
        for item in planned
        if item.definition.model_id == "safety_margin"
    )
    assert safety.inputs.values["fair_value"] == pytest.approx(60.0)
    metrics = next(
        item
        for item in planned
        if item.definition.model_id == "market_valuation_metrics"
    )
    assert metrics.inputs.values["eps"] == pytest.approx(-1.5)


def test_primary_model_controls_range_when_cross_check_also_has_one() -> None:
    packet = {
        "codes": {"A": "600001.SH"},
        "path_candidates": [{"path": "financial"}],
        "facts": [
            {
                "fact_id": "fact:price",
                "metric_code": "quote.price_a",
                "value": 40.0,
                "period_end": "2026-12-18",
            },
            {
                "fact_id": "fact:eps",
                "metric_code": "eps_ttm_basic",
                "value": 5.0,
                "period_end": "2026-09-30",
            },
            {
                "fact_id": "fact:bps",
                "metric_code": "book_value_per_share",
                "value": 50.0,
                "period_end": "2026-09-30",
            },
            {
                "fact_id": "fact:roe",
                "metric_code": "roe_ttm",
                "value": 15.0,
                "period_end": "2026-09-30",
            },
        ],
    }
    judgment = {
        "assumptions": [
            {"key": "long_term_growth", "value": 3.0},
            {"key": "required_return_a", "value": 9.0},
            {"key": "required_return_h", "value": 10.0},
            {"key": "h_share_premium", "value": 1.0},
            {"key": "expected_growth", "value": 3.0},
            {"key": "expected_fx", "value": 0.0},
            {"key": "expected_valuation", "value": 0.0},
            {"key": "stress_price", "value": 30.0},
        ],
        "model_selection": [
            {"model_id": "pb_roe"},
            {"model_id": "pev_sensitivity"},
        ],
    }

    planned = plan_market_card_models(
        packet,
        judgment,
        [
            {
                "model_id": "pb_roe",
                "market": None,
                "outputs": {
                    "fair_price_low": 85.0,
                    "fair_price_mid": 100.0,
                    "fair_price_high": 115.0,
                },
            },
            {
                "model_id": "pev_sensitivity",
                "market": None,
                "outputs": {
                    "fair_price_low": 50.0,
                    "fair_price_mid": 60.0,
                    "fair_price_high": 70.0,
                },
            },
        ],
    )

    safety = next(
        item
        for item in planned
        if item.definition.model_id == "safety_margin"
    )
    assert safety.inputs.values["fair_value"] == pytest.approx(100.0)
    assert safety.inputs.refs["fair_value"] == (
        "model:pb_roe.outputs.fair_price_mid"
    )


def test_a_h_pev_uses_independent_h_multiples_and_never_reuses_a_range() -> None:
    packet = {
        "codes": {"A": "601318.SH", "H": "02318.HK"},
        "path_candidates": [{"path": "financial"}],
        "facts": [
            {
                "fact_id": "fact:price-a",
                "metric_code": "quote.price_a",
                "value": 50.0,
                "period_end": "2026-12-18",
            },
            {
                "fact_id": "fact:price-h",
                "metric_code": "quote.price_h",
                "value": 60.0,
                "period_end": "2026-12-18",
            },
            {
                "fact_id": "macro:fx",
                "metric_code": "macro.hkd_cny",
                "value": 0.9,
                "period_end": "2026-12-18",
            },
            {
                "fact_id": "fact:eps",
                "metric_code": "eps_ttm_basic",
                "value": 5.0,
                "period_end": "2026-09-30",
            },
            {
                "fact_id": "fact:bps",
                "metric_code": "book_value_per_share",
                "value": 30.0,
                "period_end": "2026-09-30",
            },
            {
                "fact_id": "fact:ev",
                "metric_code": "ev_per_share",
                "value": 80.0,
                "period_end": "2026-09-30",
            },
        ],
    }
    judgment = {
        "assumptions": [
            {"key": "long_term_growth", "value": 3.0},
            {"key": "required_return_a", "value": 9.0},
            {"key": "required_return_h", "value": 10.0},
            {"key": "h_share_premium", "value": 1.0},
            {"key": "pev_low", "value": 0.8},
            {"key": "pev_mid", "value": 1.0},
            {"key": "pev_high", "value": 1.2},
            {"key": "pev_h_low", "value": 0.6},
            {"key": "pev_h_mid", "value": 0.8},
            {"key": "pev_h_high", "value": 1.0},
            {"key": "expected_growth", "value": 3.0},
            {"key": "expected_fx", "value": 0.0},
            {"key": "expected_valuation", "value": 0.0},
            {"key": "stress_price", "value": 30.0},
        ],
        "model_selection": [{"model_id": "pev_sensitivity"}],
    }

    planned = plan_market_card_models(
        packet,
        judgment,
        [
            {
                "model_id": "pev_sensitivity",
                "market": None,
                "outputs": {
                    "fair_price_low": 64.0,
                    "fair_price_mid": 80.0,
                    "fair_price_high": 96.0,
                },
            }
        ],
    )

    h_pev = next(
        item
        for item in planned
        if item.definition.model_id == "pev_sensitivity"
        and item.inputs.market == "H"
    )
    assert h_pev.inputs.values["pev_mid"] == pytest.approx(0.8)
    h_conversion = next(
        item
        for item in planned
        if item.definition.model_id == "currency_convert_range"
        and item.inputs.market == "H"
    )
    assert h_conversion.inputs.refs["mid"] == (
        "model:pev_sensitivity@H.outputs.fair_price_mid"
    )


def test_a_h_growth_scenario_uses_independent_h_multiples() -> None:
    packet = {
        "codes": {"A": "688001.SH", "H": "09988.HK"},
        "analysis_date": "2026-12-19",
        "path_candidates": [{"path": "stable"}],
        "facts": [
            {
                "fact_id": "fact:price-a",
                "metric_code": "quote.price_a",
                "value": 50.0,
                "period_end": "2026-12-18",
            },
            {
                "fact_id": "fact:price-h",
                "metric_code": "quote.price_h",
                "value": 55.0,
                "period_end": "2026-12-18",
            },
            {
                "fact_id": "macro:fx",
                "metric_code": "macro.hkd_cny",
                "value": 0.9,
                "period_end": "2026-12-18",
            },
            {
                "fact_id": "fact:bps",
                "metric_code": "book_value_per_share",
                "value": 10.0,
                "period_end": "2026-09-30",
            },
            {
                "fact_id": "fact:equity",
                "metric_code": "equity_parent",
                "value": 1_000.0,
                "period_end": "2026-09-30",
            },
            {
                "fact_id": "fact:revenue",
                "metric_code": "revenue_ttm",
                "value": 2_000.0,
                "period_end": "2026-09-30",
            },
        ],
    }
    judgment = {
        "assumptions": [
            {"key": "long_term_growth", "value": 12.0},
            {"key": "required_return_a", "value": 9.0},
            {"key": "required_return_h", "value": 10.0},
            {"key": "h_share_premium", "value": 1.0},
            {"key": "fair_ps_low", "value": 2.0},
            {"key": "fair_ps_mid", "value": 3.0},
            {"key": "fair_ps_high", "value": 4.0},
            {"key": "fair_ps_h_low", "value": 1.5},
            {"key": "fair_ps_h_mid", "value": 2.5},
            {"key": "fair_ps_h_high", "value": 3.5},
            {"key": "expected_growth", "value": 18.0},
            {"key": "expected_fx", "value": 0.0},
            {"key": "expected_valuation", "value": 0.0},
            {"key": "stress_price", "value": 20.0},
        ],
        "model_selection": [{"model_id": "growth_scenario"}],
    }

    planned = plan_market_card_models(
        packet,
        judgment,
        [
            {
                "model_id": "growth_scenario",
                "market": None,
                "outputs": {
                    "fair_price_low": 40.0,
                    "fair_price_mid": 60.0,
                    "fair_price_high": 80.0,
                },
            }
        ],
    )

    h_growth = next(
        item
        for item in planned
        if item.definition.model_id == "growth_scenario"
        and item.inputs.market == "H"
    )
    assert h_growth.inputs.values["fair_ps_mid"] == pytest.approx(2.5)
    assert h_growth.inputs.refs["fair_ps_mid"] == "assumption:fair_ps_h_mid"


def test_a_h_model_without_h_assumptions_does_not_copy_a_values() -> None:
    packet = {
        "codes": {"A": "601318.SH", "H": "02318.HK"},
        "path_candidates": [{"path": "financial"}],
        "facts": [
            {
                "fact_id": "fact:price-a",
                "metric_code": "quote.price_a",
                "value": 50.0,
                "period_end": "2026-12-18",
            },
            {
                "fact_id": "fact:price-h",
                "metric_code": "quote.price_h",
                "value": 60.0,
                "period_end": "2026-12-18",
            },
            {
                "fact_id": "macro:fx",
                "metric_code": "macro.hkd_cny",
                "value": 0.9,
                "period_end": "2026-12-18",
            },
            {
                "fact_id": "fact:eps",
                "metric_code": "eps_ttm_basic",
                "value": 5.0,
                "period_end": "2026-09-30",
            },
            {
                "fact_id": "fact:bps",
                "metric_code": "book_value_per_share",
                "value": 30.0,
                "period_end": "2026-09-30",
            },
            {
                "fact_id": "fact:ev",
                "metric_code": "ev_per_share",
                "value": 80.0,
                "period_end": "2026-09-30",
            },
        ],
    }
    judgment = {
        "assumptions": [
            {"key": "long_term_growth", "value": 3.0},
            {"key": "required_return_a", "value": 9.0},
            {"key": "required_return_h", "value": 10.0},
            {"key": "h_share_premium", "value": 1.0},
            {"key": "pev_low", "value": 0.8},
            {"key": "pev_mid", "value": 1.0},
            {"key": "pev_high", "value": 1.2},
            {"key": "expected_growth", "value": 3.0},
            {"key": "expected_fx", "value": 0.0},
            {"key": "expected_valuation", "value": 0.0},
        ],
        "model_selection": [{"model_id": "pev_sensitivity"}],
    }

    with pytest.raises(
        ModelPlanningError,
        match="H market requires an independently planned valuation model",
    ):
        plan_market_card_models(
            packet,
            judgment,
            [
                {
                    "model_id": "pev_sensitivity",
                    "market": None,
                    "outputs": {
                        "fair_price_low": 64.0,
                        "fair_price_mid": 80.0,
                        "fair_price_high": 96.0,
                    },
                }
            ],
        )


def test_dividend_attractiveness_uses_payout_and_funding_quality() -> None:
    result = run_model(
        get_model("dividend_attractiveness"),
        ModelInputs(
            values={
                "dividend_yield": 4.0,
                "risk_free_rate": 2.0,
                "payout_ratio": 40.0,
                "dividend_per_share": 1.0,
                "equity_parent": 1000.0,
                "book_value_per_share": 10.0,
                "operating_cash_flow": 105.0,
            },
            refs=refs(
                "dividend_yield",
                "risk_free_rate",
                "payout_ratio",
                "dividend_per_share",
                "equity_parent",
                "book_value_per_share",
                "operating_cash_flow",
            ),
        ),
        run_id="run:dividend-score",
    )
    assert result["outputs"]["payout_score"] == pytest.approx(85.0)
    assert result["outputs"]["cash_dividend_coverage"] == pytest.approx(1.05)
    assert result["outputs"]["score"] == pytest.approx(68.5833333333)
    validate_contract("model_result_v1", result)


def test_stable_and_cyclical_models() -> None:
    gordon = run_model(
        get_model("gordon_reverse"),
        ModelInputs(
            values={
                "dividend_current": 1.0,
                "dividend_tax_rate": 0.0,
                "required_return": 0.08,
                "growth": 0.03,
                "current_price": 10.0,
            },
            refs=refs(
                "dividend_current",
                "dividend_tax_rate",
                "required_return",
                "growth",
                "current_price",
            ),
        ),
        run_id="run:models",
    )
    assert gordon["outputs"]["fair_value"] == pytest.approx(20.6)
    assert gordon["outputs"]["implied_growth"] == pytest.approx(-0.0181818182)
    assert gordon["outputs"]["fair_value_low"] < 20.6
    assert gordon["outputs"]["fair_value_high"] > 20.6

    peg = run_model(
        get_model("peg"),
        ModelInputs(
            values={
                "eps": 5,
                "growth_pct": 15,
                "target_peg": 1.0,
                "current_price": 60,
            },
            refs=refs("eps", "growth_pct", "target_peg", "current_price"),
        ),
        run_id="run:models",
    )
    assert peg["outputs"]["fair_price"] == pytest.approx(75)
    assert peg["outputs"]["fair_price_low"] < 75
    assert peg["outputs"]["fair_price_high"] > 75

    normalized = run_model(
        get_model("normalized_earnings_pe"),
        ModelInputs(
            values={
                "normalized_eps": 5,
                "fair_pe_low": 12,
                "fair_pe_mid": 15,
                "fair_pe_high": 18,
            },
            refs=refs(
                "normalized_eps",
                "fair_pe_low",
                "fair_pe_mid",
                "fair_pe_high",
            ),
        ),
        run_id="run:models",
    )
    assert normalized["outputs"]["fair_price_mid"] == pytest.approx(75)


def test_growth_and_distress_scenario_models() -> None:
    growth = run_model(
        get_model("growth_scenario"),
        ModelInputs(
            values={
                "revenue": 1000.0,
                "equity_parent": 500.0,
                "book_value_per_share": 10.0,
                "fair_ps_low": 2.0,
                "fair_ps_mid": 3.0,
                "fair_ps_high": 4.0,
            },
            refs=refs(
                "revenue",
                "equity_parent",
                "book_value_per_share",
                "fair_ps_low",
                "fair_ps_mid",
                "fair_ps_high",
            ),
        ),
        run_id="run:scenario",
    )
    assert growth["outputs"]["fair_price_low"] == pytest.approx(40.0)
    assert growth["outputs"]["fair_price_mid"] == pytest.approx(60.0)
    assert growth["outputs"]["fair_price_high"] == pytest.approx(80.0)

    distress = run_model(
        get_model("distress_recovery"),
        ModelInputs(
            values={
                "book_value_per_share": 10.0,
                "going_concern_pb": 1.0,
                "liquidation_recovery_pct": 0.2,
                "market_discount": 0.1,
                "survival_probability_low": 0.2,
                "survival_probability_mid": 0.5,
                "survival_probability_high": 0.8,
            },
            refs=refs(
                "book_value_per_share",
                "going_concern_pb",
                "liquidation_recovery_pct",
                "market_discount",
                "survival_probability_low",
                "survival_probability_mid",
                "survival_probability_high",
            ),
        ),
        run_id="run:scenario",
    )
    assert distress["outputs"]["fair_price_low"] == pytest.approx(3.24)
    assert distress["outputs"]["fair_price_mid"] == pytest.approx(5.4)
    assert distress["outputs"]["fair_price_high"] == pytest.approx(7.56)


def test_zero_recovery_value_produces_full_downside_margin() -> None:
    result = run_model(
        get_model("safety_margin"),
        ModelInputs(
            values={"fair_value": 0.0, "current_price": 5.0},
            refs=refs("fair_value", "current_price"),
        ),
        run_id="run:distress",
    )
    assert result["outputs"]["safety_margin"] == pytest.approx(-1.0)


def test_zero_stress_value_produces_full_drawdown() -> None:
    result = run_model(
        get_model("maximum_drawdown"),
        ModelInputs(
            values={"stress_value": 0.0, "current_price": 5.0},
            refs=refs("stress_value", "current_price"),
        ),
        run_id="run:distress",
    )
    assert result["outputs"]["max_drawdown_pct"] == pytest.approx(-100.0)


def test_financial_etf_and_cross_market_models() -> None:
    pev = run_model(
        get_model("pev_sensitivity"),
        ModelInputs(
            values={"ev_per_share": 50, "pev_low": 1.0, "pev_mid": 1.1, "pev_high": 1.2},
            refs=refs("ev_per_share", "pev_low", "pev_mid", "pev_high"),
        ),
        run_id="run:models",
    )
    assert pev["outputs"]["fair_price_mid"] == pytest.approx(55)

    harmonic = run_model(
        get_model("constituent_pb_harmonic"),
        ModelInputs(
            values={
                "components": [
                    {"weight_pct": 50, "pb": 1},
                    {"weight_pct": 30, "pb": 2},
                    {"weight_pct": 20, "pb": 4},
                ]
            },
            refs={"components": "fact:index-weights"},
        ),
        run_id="run:models",
    )
    assert harmonic["outputs"]["representative_pb"] == pytest.approx(100 / 70)

    nav = run_model(
        get_model("nav_premium_discount"),
        ModelInputs(
            values={"price": 1.02, "nav": 1.0},
            refs=refs("price", "nav"),
        ),
        run_id="run:models",
    )
    assert nav["outputs"]["premium_discount_pct"] == pytest.approx(0.02)

    percentile = run_model(
        get_model("index_percentile"),
        ModelInputs(
            values={"current_value": 2.0, "history": [1, 2, 3, 4]},
            refs=refs("current_value", "history"),
        ),
        run_id="run:models",
    )
    assert percentile["outputs"]["percentile"] == pytest.approx(0.5)

    premium = run_model(
        get_model("nominal_premium"),
        ModelInputs(
            values={"price_a": 20, "price_h": 21, "hkd_cny": 0.91},
            refs=refs("price_a", "price_h", "hkd_cny"),
        ),
        run_id="run:models",
    )
    assert premium["outputs"]["nominal_premium_pct"] == pytest.approx(
        20 / (21 * 0.91) - 1
    )


def test_trace_is_stable_and_contract_valid() -> None:
    inputs = ModelInputs(
        values={"fair_value": 100, "current_price": 80},
        refs=refs("fair_value", "current_price"),
    )
    first = run_model(get_model("safety_margin"), inputs, run_id="run:trace")
    second = run_model(get_model("safety_margin"), inputs, run_id="run:trace")
    trace = build_calculation_trace(
        run_id="run:trace",
        model_results=[first, second],
        registry_version=REGISTRY_VERSION,
    )

    assert first == second
    validate_contract("calculation_trace_v1", trace)
    assert trace["trace_sha256"].startswith("sha256:")

    results, executed_trace = execute_models(
        run_id="run:execute",
        jobs=[(get_model("safety_margin"), inputs)],
        registry_version=REGISTRY_VERSION,
    )
    assert results[0]["model_id"] == "safety_margin"
    assert executed_trace["run_id"] == "run:execute"


def test_registry_metadata_is_complete_and_paths_resolve() -> None:
    assert len(MODEL_REGISTRY) == len(MODEL_REGISTRY.values())
    formula_ids = {
        definition.formula.formula_id for definition in MODEL_REGISTRY.values()
    }
    assert len(formula_ids) == len(MODEL_REGISTRY)
    for model_id, definition in MODEL_REGISTRY.items():
        assert definition.model_id == model_id
        assert definition.formula.formula_id
        assert definition.formula.version
        assert definition.formula.latex
        assert definition.formula.latex.startswith("$")
        assert not any(ord(char) < 32 for char in definition.formula.latex)
        assert definition.output_keys
    assert "pb_roe" in {
        definition.model_id for definition in models_for_path("financial")
    }
    assert "constituent_pb_harmonic" in {
        definition.model_id for definition in models_for_path("etf")
    }
    assert registry_fingerprint(list(MODEL_REGISTRY.values())).startswith("sha256:")


def test_bad_inputs_fail_explicitly() -> None:
    with pytest.raises(ModelExecutionError, match="missing inputs"):
        run_model(
            get_model("pb_roe"),
            ModelInputs(values={"roe": 0.1}),
            run_id="run:bad",
        )
    with pytest.raises(ValueError, match="cannot be negative"):
        run_model(
            get_model("position_tranches"),
            ModelInputs(
                values={},
                parameters={
                    "tranche_valuation": -0.1,
                    "tranche_evidence": 0.4,
                    "tranche_stabilization": 0.4,
                    "tranche_catalyst": 0.3,
                },
            ),
            run_id="run:bad",
        )
