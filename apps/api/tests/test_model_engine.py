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
from app.valuation.registry import MODEL_REGISTRY, REGISTRY_VERSION, get_model, models_for_path


def refs(*keys: str) -> dict[str, str]:
    return {key: f"metric:{key}" for key in keys}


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
                "dividend": 0.03,
                "growth": 0.04,
                "fx": 0.0,
                "valuation": 0.02,
            },
            refs=refs("dividend", "growth", "fx", "valuation"),
        ),
        run_id="run:models",
    )
    assert expected_return["outputs"]["expected_return_total"] == pytest.approx(0.09)

    positions = run_model(
        get_model("position_tranches"),
        ModelInputs(values={}),
        run_id="run:models",
    )
    assert positions["outputs"]["allocation_total"] == pytest.approx(1)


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


def test_dividend_attractiveness_uses_payout_and_funding_quality() -> None:
    result = run_model(
        get_model("dividend_attractiveness"),
        ModelInputs(
            values={
                "dividend_yield": 4.0,
                "risk_free_rate": 2.0,
                "payout_ratio": 40.0,
                "funding_score": 70.0,
            },
            refs=refs(
                "dividend_yield",
                "risk_free_rate",
                "payout_ratio",
                "funding_score",
            ),
        ),
        run_id="run:dividend-score",
    )
    assert result["outputs"]["payout_score"] == pytest.approx(85.0)
    assert result["outputs"]["score"] == pytest.approx(68.5833333333)
    validate_contract("model_result_v1", result)


def test_stable_and_cyclical_models() -> None:
    gordon = run_model(
        get_model("gordon_reverse"),
        ModelInputs(
            values={
                "dividend_next": 1.0,
                "required_return": 0.08,
                "growth": 0.03,
                "current_price": 10.0,
            },
            refs=refs(
                "dividend_next",
                "required_return",
                "growth",
                "current_price",
            ),
        ),
        run_id="run:models",
    )
    assert gordon["outputs"]["fair_value"] == pytest.approx(20)
    assert gordon["outputs"]["implied_growth"] == pytest.approx(-0.02)

    peg = run_model(
        get_model("peg"),
        ModelInputs(
            values={"eps": 5, "growth_pct": 15, "current_price": 60},
            refs=refs("eps", "growth_pct", "current_price"),
            parameters={"target_peg": 1.0},
        ),
        run_id="run:models",
    )
    assert peg["outputs"]["fair_price"] == pytest.approx(75)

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

    ev_ebitda = run_model(
        get_model("ev_ebitda"),
        ModelInputs(
            values={
                "ebitda": 100,
                "debt": 200,
                "cash": 50,
                "shares": 100,
                "multiple_low": 7,
                "multiple_mid": 8,
                "multiple_high": 9,
            },
            refs=refs(
                "ebitda",
                "debt",
                "cash",
                "shares",
                "multiple_low",
                "multiple_mid",
                "multiple_high",
            ),
        ),
        run_id="run:models",
    )
    assert ev_ebitda["outputs"]["fair_price_mid"] == pytest.approx(6.5)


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
