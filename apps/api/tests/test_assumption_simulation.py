from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from app.services.assumption_simulation import (
    _apply_overrides,
    _backfill_packet_for_simulation,
    _normalize_frozen_judgment,
    simulation_controls,
)

FIXTURES = Path(__file__).parent / "fixtures" / "valuation"


def _judgment() -> dict:
    return json.loads((FIXTURES / "llm_judgment.json").read_text(encoding="utf-8"))


def _packet() -> dict:
    return json.loads(
        (FIXTURES / "financial_packet.json").read_text(encoding="utf-8")
    )


def test_simulation_controls_expose_editable_model_assumptions() -> None:
    controls = simulation_controls(_judgment())
    by_key = {item["key"]: item for item in controls}

    assert by_key["long_term_growth"]["value"] == pytest.approx(3.0)
    assert by_key["long_term_growth"]["label"] == "可持续增长率"
    assert by_key["long_term_growth"]["group"] == "model"
    assert by_key["long_term_growth"]["model_id"] == "pb_roe"
    assert by_key["required_return_a"]["maximum"] == pytest.approx(30.0)
    assert by_key["required_return_a"]["group"] == "model"
    assert by_key["expected_growth"]["group"] != "model"
    assert "pev_mid" not in by_key
    assert "h_share_premium" not in by_key
    assert "expected_fx" not in by_key


def test_h_share_controls_use_h_required_return_and_fx_only() -> None:
    by_key = {
        item["key"]: item
        for item in simulation_controls(_judgment(), market="H")
    }

    assert by_key["required_return_h"]["label"] == "H 股必要回报率"
    assert by_key["required_return_h"]["group"] == "model"
    assert by_key["expected_fx"]["group"] != "model"
    assert "required_return_a" not in by_key
    assert "h_share_premium" not in by_key


def test_h_share_controls_prefer_market_specific_valuation_and_stress() -> None:
    judgment = copy.deepcopy(_judgment())
    judgment["assumptions"].extend(
        [
            {
                "key": "expected_valuation_h",
                "value": 2.0,
                "unit": "%/年",
                "reason": "H 股估值修复",
                "evidence_refs": ["fact:price-h"],
            },
            {
                "key": "stress_price_h",
                "value": 14.68,
                "unit": "CNY/share",
                "reason": "H 股压力价格",
                "evidence_refs": ["fact:price-h"],
            },
        ]
    )

    by_key = {
        item["key"]: item
        for item in simulation_controls(judgment, market="H")
    }

    assert by_key["expected_valuation_h"]["value"] == pytest.approx(2.0)
    assert by_key["stress_price_h"]["value"] == pytest.approx(14.68)
    assert "expected_valuation" not in by_key
    assert "stress_price" not in by_key


def test_normalized_pe_exposes_only_its_model_inputs() -> None:
    judgment = copy.deepcopy(_judgment())
    judgment["model_selection"] = [
        {"model_id": "normalized_earnings_pe", "reason": "周期利润正常化"}
    ]
    for key, value in (
        ("fair_pe_low", 10.0),
        ("fair_pe_mid", 13.0),
        ("fair_pe_high", 16.0),
    ):
        judgment["assumptions"].append(
            {
                "key": key,
                "value": value,
                "unit": "x",
                "reason": "测试模型参数",
                "evidence_refs": ["fact:roe"],
            }
        )

    by_key = {
        item["key"]: item
        for item in simulation_controls(judgment)
    }

    assert {
        "fair_pe_low",
        "fair_pe_mid",
        "fair_pe_high",
    }.issubset(by_key)
    assert "long_term_growth" not in by_key
    assert "required_return_a" not in by_key


def test_override_derives_h_required_return() -> None:
    judgment = copy.deepcopy(_judgment())
    _apply_overrides(
        judgment,
        {
            "required_return_a": 9.5,
            "h_share_premium": 1.5,
        },
    )
    values = {
        item["key"]: item["value"]
        for item in judgment["assumptions"]
    }

    assert values["required_return_h"] == pytest.approx(11.0)


def test_frozen_judgment_normalizes_retired_quality_gate() -> None:
    judgment = copy.deepcopy(_judgment())
    judgment["model_selection"] = [
        {"model_id": "gordon_reverse", "reason": "test"},
        {"model_id": "peg", "reason": "test"},
    ]
    judgment["quality_judgment"]["gate_pass"] = True
    judgment["assumptions"] = [
        item
        for item in judgment.get("assumptions", [])
        if item.get("key") != "target_peg"
    ]

    normalized = _normalize_frozen_judgment(judgment, _packet())
    assumptions = {
        item["key"]: item
        for item in normalized["assumptions"]
    }

    assert "gate_pass" not in normalized["quality_judgment"]
    assert assumptions["target_peg"]["value"] == pytest.approx(1.0)
    assert assumptions["target_peg"]["unit"] == "x"


def test_frozen_packet_backfills_legacy_normalized_eps_fact() -> None:
    judgment = copy.deepcopy(_judgment())
    judgment["model_selection"] = [
        {
            "model_id": "normalized_earnings_pe",
            "reason": "历史周期利润正常化",
        }
    ]
    judgment["assumptions"].append(
        {
            "key": "normalized_eps",
            "value": 2.526,
            "unit": "CNY/share",
            "reason": "历史冻结运行已提供的正常化 EPS",
            "evidence_refs": ["fact:eps"],
        }
    )
    packet = _packet()
    packet["facts"] = [
        fact
        for fact in packet["facts"]
        if fact.get("metric_code") != "normalized_eps_cycle"
    ]

    backfilled = _backfill_packet_for_simulation(packet, judgment)
    facts = [
        fact
        for fact in backfilled["facts"]
        if fact.get("metric_code") == "normalized_eps_cycle"
    ]

    assert len(facts) == 1
    assert facts[0]["fact_id"] == "fact:simulation-normalized-eps"
    assert facts[0]["value"] == pytest.approx(2.526)
