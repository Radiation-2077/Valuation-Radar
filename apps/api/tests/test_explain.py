from __future__ import annotations

import json
from pathlib import Path

from jsonschema import Draft202012Validator

from app.services.explain import (
    _default_refs,
    _expand_refs,
    _public_text,
    _selected_evidence,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def test_default_reasoning_context_includes_model_assumptions_and_sources() -> None:
    packet = {
        "facts": [
            {
                "fact_id": "fact:628",
                "metric_code": "roe_ttm",
                "value": 11.47,
                "unit": "%",
            },
            {
                "fact_id": "fact:9",
                "metric_code": "book_value_per_share",
                "value": 46.87,
                "unit": "CNY/share",
            },
        ],
        "derived_metrics": [],
        "source_snapshots": [],
    }
    judgment = {
        "assumptions": [
            {
                "key": "required_return_a",
                "value": 11.5,
                "unit": "%",
                "reason": "保守 A 股股权必要回报率基线",
                "evidence_refs": ["macro:1"],
            },
            {
                "key": "long_term_growth",
                "value": 3.0,
                "unit": "%",
                "reason": "成熟银行长期增长假设",
                "evidence_refs": ["fact:628"],
            },
        ]
    }
    model_results = [
        {
            "model_id": "pb_roe",
            "model_version": "1.0.0",
            "market": None,
            "input_refs": {
                "roe": "fact:628",
                "book_value_per_share": "fact:9",
                "growth": "assumption:long_term_growth",
                "required_return": "assumption:required_return_a",
            },
            "outputs": {"fair_pb": 1.0},
            "nodes": [{"node_id": "pb_roe.fair_pb"}],
        }
    ]

    refs = _default_refs(packet, judgment, model_results)
    refs = _expand_refs(
        refs,
        judgment=judgment,
        model_results=model_results,
    )
    evidence = _selected_evidence(
        refs,
        packet=packet,
        judgment=judgment,
        model_results=model_results,
        artifacts={},
    )

    assert "assumption:required_return_a" in refs
    assert "assumption:long_term_growth" in refs
    assert "fact:628" in refs
    assert "fact:9" in refs
    assert "macro:1" in refs
    assert evidence["assumptions"][0]["value"] == 11.5
    assert "保守" in evidence["assumptions"][0]["reason"]


def test_public_explanation_hides_internal_refs_and_context_fields() -> None:
    text = (
        "11.5% 是本次估值采用的必要回报率假设，"
        "依据为 assumption:required_return_a；"
        "selected_evidence.context 显示 fact:628。"
    )

    result = _public_text(text)

    assert "fact:" not in result
    assert "assumption:" not in result
    assert "selected_evidence" not in result
    assert "context" not in result


def test_simple_answer_allows_direct_answer_without_report_sections() -> None:
    schema = json.loads(
        (
            PROJECT_ROOT
            / "schemas"
            / "valuation"
            / "explanation_v1.json"
        ).read_text(encoding="utf-8")
    )
    explanation = {
        "schema_version": "1.0",
        "status": "completed",
        "instrument_id": 2,
        "valuation_run_id": "run:test",
        "selected_refs": ["assumption:required_return_a"],
        "modes": ["assumption_review"],
        "direct_answer": "11.5% 是保守基线假设，不是财报计算结果。",
        "sections": [],
        "reasonableness_checks": [],
        "uncertainties": [],
        "suggested_followups": [],
        "grounding_status": "fully_grounded",
    }

    Draft202012Validator(schema).validate(explanation)
