from __future__ import annotations

import copy
import json
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.data.artifacts import ArtifactStore
from app.data.packet.builder import summarize_packet
from app.data.packet.contracts import validate_contract
from app.db.base import Base
from app.llm.change_detector import (
    detect_packet_changes,
    detect_post_model_changes,
)
from app.llm.context import (
    ContextBudgetExceeded,
    build_judgment_context,
    write_context_bundle,
)
from app.llm.evidence import (
    EvidenceLookupError,
    get_fact,
    get_metric,
    get_snapshot_snippet,
)
from app.llm.executor import JudgmentExecutorResult
from app.llm.judgment import (
    InvalidPatch,
    JudgmentValidationError,
    PatchBaseMismatch,
    apply_judgment_patch,
    normalize_required_return_assumptions,
    validate_analysis_model_selection,
    validate_judgment,
    validate_patch_evidence,
)
from app.llm.section_cache import (
    get_reusable_section,
    invalidate_sections,
    put_section,
)
from app.llm.service import (
    JudgmentRunResult,
    _validation_packet_summary,
    run_judgment_task,
)
from app.llm.usage import TokenUsage, record_llm_usage
from app.models import AiRun, FactObservation, Instrument, SourceSnapshot
from app.valuation.engine import sha256_json

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "apps" / "api" / "tests" / "fixtures" / "valuation"


def load_fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def test_detects_price_only_as_non_llm_change() -> None:
    previous = load_fixture("financial_packet")
    current = copy.deepcopy(previous)
    current["packet_sha256"] = "sha256:packet-current"
    for fact in current["facts"]:
        if fact["metric_code"] == "quote.price_a":
            fact["value"] = 10.75

    change_set = detect_packet_changes(
        previous,
        current,
        previous_bundle_sha256="sha256:bundle-previous",
    )
    assert change_set["requires_judgment_llm"] is False
    assert change_set["requires_narrative_refresh"] is None
    assert [change["change_type"] for change in change_set["changes"]] == [
        "price_changed"
    ]
    validate_contract("change_set_v1", change_set)


def test_detects_new_financial_period_as_incremental_llm_change() -> None:
    previous = load_fixture("financial_packet")
    current = copy.deepcopy(previous)
    current["packet_sha256"] = "sha256:packet-new-period"
    for fact in current["facts"]:
        if fact["metric_code"] == "roe_weighted_ytd":
            fact["period_end"] = "2026-12-31"
            fact["available_at"] = "2027-03-20"
            fact["fact_id"] = "fact:roe-annual"
            fact["period_type"] = "annual"
    change_set = detect_packet_changes(previous, current)

    assert change_set["requires_judgment_llm"] is True
    new_period = next(
        change
        for change in change_set["changes"]
        if change["change_type"] == "new_financial_period"
    )
    assert new_period["materiality"] == "high"
    assert new_period["node_refs"] == ["fact:roe-annual"]


def test_new_ttm_financial_metric_requires_judgment_refresh() -> None:
    previous = load_fixture("financial_packet")
    current = copy.deepcopy(previous)
    current["packet_sha256"] = "sha256:packet-ttm"
    ttm = copy.deepcopy(current["facts"][0])
    ttm.update(
        {
            "fact_id": "fact:eps-ttm",
            "metric_code": "eps_ttm_basic",
            "period_end": "2026-09-30",
            "period_type": "ttm",
            "value": 5.84,
        }
    )
    current["facts"].append(ttm)
    change_set = detect_packet_changes(previous, current)

    assert change_set["requires_judgment_llm"] is True
    change = next(
        item
        for item in change_set["changes"]
        if item["change_type"] == "new_financial_period"
    )
    assert change["affected_metrics"] == ["eps_ttm_basic"]
    assert "market_valuation_metrics" in change["affected_models"]


def test_cycle_normalized_eps_change_requires_judgment_refresh() -> None:
    previous = load_fixture("financial_packet")
    current = copy.deepcopy(previous)
    current["packet_sha256"] = "sha256:packet-cycle-eps"
    normalized = copy.deepcopy(current["facts"][0])
    normalized.update(
        {
            "fact_id": "fact:normalized-eps-cycle",
            "metric_code": "normalized_eps_cycle",
            "period_end": "2026-09-30",
            "period_type": "annual",
            "value": 1.93,
        }
    )
    current["facts"].append(normalized)

    change_set = detect_packet_changes(previous, current)

    assert change_set["requires_judgment_llm"] is True
    change = next(
        item
        for item in change_set["changes"]
        if item["change_type"] == "new_financial_period"
    )
    assert "normalized_eps_cycle" in change["affected_metrics"]
    assert "normalized_earnings_pe" in change["affected_models"]


def test_initial_analysis_and_post_model_narrative_flags() -> None:
    packet = load_fixture("financial_packet")
    initial = detect_packet_changes(None, packet)
    assert initial["changes"][0]["change_type"] == "initial_analysis"
    assert initial["requires_judgment_llm"] is True

    previous_results = [
        {"model_id": "pb_roe", "outputs": {"fair_price": 20.0}}
    ]
    current_results = [
        {"model_id": "pb_roe", "outputs": {"fair_price": 26.0}}
    ]
    unchanged_conclusion = detect_post_model_changes(
        initial,
        previous_results=previous_results,
        current_results=current_results,
        conclusion_crossed=False,
        risk_logic_changed=False,
    )
    assert unchanged_conclusion["requires_narrative_refresh"] is False
    assert any(
        change["change_type"] == "model_output_changed"
        for change in unchanged_conclusion["changes"]
    )

    crossed = detect_post_model_changes(
        initial,
        previous_results=previous_results,
        current_results=current_results,
        conclusion_crossed=True,
        risk_logic_changed=True,
    )
    assert crossed["requires_narrative_refresh"] is True
    assert {
        "conclusion_threshold_crossed",
        "risk_logic_changed",
    }.issubset(
        {change["change_type"] for change in crossed["changes"]}
    )
    validate_contract("change_set_v1", crossed)


def test_old_judgment_gets_conservative_market_required_return_defaults() -> None:
    judgment = copy.deepcopy(load_fixture("llm_judgment"))
    judgment["assumptions"] = [
        assumption
        for assumption in judgment["assumptions"]
        if assumption["key"]
        not in {
            "required_return_a",
            "required_return_h",
            "h_share_premium",
        }
    ]
    normalized = normalize_required_return_assumptions(
        judgment,
        packet_summary=summarize_packet(load_fixture("financial_packet")),
    )
    values = {
        item["key"]: item["value"]
        for item in normalized["assumptions"]
    }
    assert values["required_return_a"] == 11.5
    assert values["h_share_premium"] == 1.0
    assert values["required_return_h"] == 12.5


def test_required_return_cannot_fall_below_conservative_baseline() -> None:
    judgment = copy.deepcopy(load_fixture("llm_judgment"))
    by_key = {
        item["key"]: item
        for item in judgment["assumptions"]
    }
    by_key["required_return_a"]["value"] = 6.6
    by_key["h_share_premium"]["value"] = 1.0
    by_key["required_return_h"]["value"] = 7.6
    normalized = normalize_required_return_assumptions(
        judgment,
        packet_summary=summarize_packet(load_fixture("financial_packet")),
    )
    values = {
        item["key"]: item["value"]
        for item in normalized["assumptions"]
    }
    assert values["required_return_a"] == 11.5
    assert values["required_return_h"] == 12.5


def test_non_bank_required_return_uses_nine_percent_floor() -> None:
    judgment = copy.deepcopy(load_fixture("llm_judgment"))
    by_key = {
        item["key"]: item
        for item in judgment["assumptions"]
    }
    by_key["required_return_a"]["value"] = 6.6
    by_key["h_share_premium"]["value"] = 1.0
    by_key["required_return_h"]["value"] = 7.6
    summary = summarize_packet(load_fixture("financial_packet"))
    summary["instrument"]["name"] = "示例证券"
    summary["instrument"]["industry"] = "证券"
    normalized = normalize_required_return_assumptions(
        judgment,
        packet_summary=summary,
    )
    values = {
        item["key"]: item["value"]
        for item in normalized["assumptions"]
    }
    assert values["required_return_a"] == 9.0
    assert values["required_return_h"] == 10.0


def test_h_share_premium_is_clamped_to_documented_range() -> None:
    judgment = copy.deepcopy(load_fixture("llm_judgment"))
    by_key = {
        item["key"]: item
        for item in judgment["assumptions"]
    }
    by_key["required_return_a"]["value"] = 11.5
    by_key["h_share_premium"]["value"] = 0.5
    by_key["required_return_h"]["value"] = 12.0
    normalized = normalize_required_return_assumptions(
        judgment,
        packet_summary=summarize_packet(load_fixture("financial_packet")),
    )
    values = {
        item["key"]: item["value"]
        for item in normalized["assumptions"]
    }
    assert values["h_share_premium"] == 1.0
    assert values["required_return_h"] == 12.5


def test_analysis_model_validation_rejects_late_failure_inputs() -> None:
    judgment = copy.deepcopy(load_fixture("llm_judgment"))
    judgment["model_selection"] = [
        {"model_id": "peg", "reason": "test"}
    ]
    judgment["assumptions"].extend(
        [
            {
                "key": "growth_pct",
                "value": 0.0,
                "unit": "%/年",
                "reason": "test",
                "evidence_refs": ["fact:628"],
            },
            {
                "key": "target_peg",
                "value": 1.0,
                "unit": "x",
                "reason": "test",
                "evidence_refs": ["fact:628"],
            },
        ]
    )
    with pytest.raises(
        JudgmentValidationError,
        match="growth_pct to be greater than zero",
    ):
        validate_analysis_model_selection(judgment)

    judgment["model_selection"] = [
        {"model_id": "normalized_earnings_pe", "reason": "test"}
    ]
    judgment["assumptions"].extend(
        [
            {
                "key": "fair_pe_low",
                "value": 18.0,
                "unit": "x",
                "reason": "test",
                "evidence_refs": ["fact:628"],
            },
            {
                "key": "fair_pe_mid",
                "value": 12.0,
                "unit": "x",
                "reason": "test",
                "evidence_refs": ["fact:628"],
            },
            {
                "key": "fair_pe_high",
                "value": 15.0,
                "unit": "x",
                "reason": "test",
                "evidence_refs": ["fact:628"],
            },
        ]
    )
    with pytest.raises(
        JudgmentValidationError,
        match="fair_pe_low <= fair_pe_mid <= fair_pe_high",
    ):
        validate_analysis_model_selection(judgment)


def test_type_default_bounds_do_not_depend_on_instrument_identity() -> None:
    judgment = copy.deepcopy(load_fixture("llm_judgment"))
    by_key = {
        item["key"]: item
        for item in judgment["assumptions"]
    }
    by_key["long_term_growth"]["value"] = 2.0
    summaries = []
    for name in ("甲公司", "乙公司"):
        summary = summarize_packet(load_fixture("financial_packet"))
        summary["instrument"]["name"] = name
        summary["instrument"]["industry"] = "稳定制造业"
        summary["instrument"]["path"] = "stable"
        summaries.append(summary)
    normalized = [
        normalize_required_return_assumptions(
            copy.deepcopy(judgment),
            packet_summary=summary,
        )
        for summary in summaries
    ]
    values = [
        next(
            item["value"]
            for item in result["assumptions"]
            if item["key"] == "long_term_growth"
        )
        for result in normalized
    ]

    assert values == [3.0, 3.0]


def test_cyclical_pe_bounds_are_type_level() -> None:
    judgment = copy.deepcopy(load_fixture("llm_judgment"))
    for key, value in (
        ("fair_pe_low", 5.0),
        ("fair_pe_mid", 12.0),
        ("fair_pe_high", 18.0),
    ):
        judgment["assumptions"].append(
            {
                "key": key,
                "value": value,
                "unit": "x",
                "reason": "测试类型级 PE 边界",
                "evidence_refs": ["fact:roe"],
            }
        )
    summary = summarize_packet(load_fixture("financial_packet"))
    summary["instrument"]["name"] = "任意周期企业"
    summary["instrument"]["industry"] = "通用周期行业"
    summary["instrument"]["path"] = "cyclical"
    normalized = normalize_required_return_assumptions(
        judgment,
        packet_summary=summary,
    )
    values = {
        item["key"]: item["value"]
        for item in normalized["assumptions"]
    }

    assert values["fair_pe_low"] == 6.0


def test_decimal_percentage_assumptions_are_normalized_to_points() -> None:
    judgment = copy.deepcopy(load_fixture("llm_judgment"))
    by_key = {
        item["key"]: item
        for item in judgment["assumptions"]
    }
    by_key["long_term_growth"].update(
        {"value": 0.03, "unit": "decimal/year"}
    )
    by_key["expected_growth"].update(
        {"value": 0.03, "unit": "decimal/year"}
    )
    by_key["expected_valuation"].update(
        {"value": 0.02, "unit": "decimal/year"}
    )
    normalized = normalize_required_return_assumptions(
        judgment,
        packet_summary=summarize_packet(load_fixture("financial_packet")),
    )
    values = {
        item["key"]: item
        for item in normalized["assumptions"]
    }
    assert values["long_term_growth"]["value"] == pytest.approx(3.0)
    assert values["long_term_growth"]["unit"] == "%/年"
    assert values["expected_growth"]["value"] == pytest.approx(3.0)
    assert values["expected_growth"]["unit"] == "%/年"
    assert values["expected_valuation"]["value"] == pytest.approx(2.0)
    assert values["expected_valuation"]["unit"] == "%/年"


def test_expected_return_contribution_rejects_multiple_units() -> None:
    judgment = copy.deepcopy(load_fixture("llm_judgment"))
    by_key = {
        item["key"]: item
        for item in judgment["assumptions"]
    }
    by_key["expected_valuation"].update(
        {"value": 0.95, "unit": "倍PB"}
    )

    with pytest.raises(
        Exception,
        match="expected_valuation must use percentage-point unit",
    ):
        normalize_required_return_assumptions(
            judgment,
            packet_summary=summarize_packet(load_fixture("financial_packet")),
        )


def test_market_required_return_assumptions_must_be_consistent() -> None:
    packet = load_fixture("financial_packet")
    summary = summarize_packet(packet)
    judgment = copy.deepcopy(load_fixture("llm_judgment"))
    next(
        item
        for item in judgment["assumptions"]
        if item["key"] == "required_return_h"
    )["value"] = 13.5
    context = build_judgment_context(
        packet_summary=summary,
        pre_model_change_set=detect_packet_changes(None, packet),
    )
    with pytest.raises(
        Exception,
        match="required_return_h must equal",
    ):
        validate_judgment(
            judgment,
            packet_summary=summary,
            allowed_model_registry=context.allowed_model_registry,
        )


def test_individual_investor_dividend_tax_policy_is_normalized() -> None:
    packet = load_fixture("financial_packet")
    summary = summarize_packet(packet)
    judgment = copy.deepcopy(load_fixture("llm_judgment"))

    normalized = normalize_required_return_assumptions(
        judgment,
        packet_summary=summary,
    )
    tax_rates = {
        item["key"]: item["value"]
        for item in normalized["assumptions"]
        if item["key"].startswith("dividend_tax_rate")
    }

    assert tax_rates == {
        "dividend_tax_rate": 20.0,
        "dividend_tax_rate_a": 0.0,
        "dividend_tax_rate_h": 20.0,
    }


def test_judgment_context_excludes_deterministic_card_models() -> None:
    packet = load_fixture("financial_packet")
    evidence_by_ref = {
        str(fact["fact_id"]): fact
        for fact in packet["facts"]
    }
    context = build_judgment_context(
        packet_summary=summarize_packet(packet),
        pre_model_change_set=detect_packet_changes(None, packet),
        evidence_by_ref=evidence_by_ref,
    )
    assert "pb_roe" in context.allowed_model_registry
    assert "market_valuation_metrics" not in context.allowed_model_registry
    assert "position_tranches" not in context.allowed_model_registry
    assert context.affected_evidence
    assert all(value is not None for value in context.affected_evidence.values())


def test_judgment_context_compacts_evidence_storage_metadata() -> None:
    packet = load_fixture("financial_packet")
    fact = packet["facts"][0]
    ref = str(fact["fact_id"])
    evidence_by_ref = {
        ref: {
            **fact,
            "source_attempt_id": "attempt:1",
            "source_snapshot_id": "snap:1",
            "backtest_eligible": False,
        }
    }

    context = build_judgment_context(
        packet_summary=summarize_packet(packet),
        pre_model_change_set=detect_packet_changes(None, packet),
        evidence_by_ref=evidence_by_ref,
        max_input_tokens=8000,
    )

    assert '"source_attempt_id"' not in context.prompt
    assert '"source_snapshot_id"' not in context.prompt
    assert '"backtest_eligible"' not in context.prompt
    assert context.affected_evidence[ref]["source_attempt_id"] == "attempt:1"


def test_selected_analysis_model_requires_its_own_assumptions() -> None:
    packet = load_fixture("financial_packet")
    summary = summarize_packet(packet)
    context = build_judgment_context(
        packet_summary=summary,
        pre_model_change_set=detect_packet_changes(None, packet),
    )
    judgment = copy.deepcopy(load_fixture("llm_judgment"))
    judgment["assumptions"] = [
        item
        for item in judgment["assumptions"]
        if not item["key"].startswith("pev_")
    ]
    judgment["model_selection"] = [
        {
            "model_id": "pev_sensitivity",
            "reason": "test model planning boundary",
        }
    ]
    with pytest.raises(
        Exception,
        match="pev_high, pev_low, pev_mid",
    ):
        validate_judgment(
            judgment,
            packet_summary=summary,
            allowed_model_registry=context.allowed_model_registry,
        )


def test_prompt_requires_dividend_anchor_before_using_gordon() -> None:
    packet = load_fixture("financial_packet")
    context = build_judgment_context(
        packet_summary=summarize_packet(packet),
        pre_model_change_set=detect_packet_changes(None, packet),
    )

    assert "股息锚" in context.prompt
    assert "分红率过低" in context.prompt
    assert "growth_pct" in context.prompt
    assert "target_peg" in context.prompt
    assert "consensus.eps_cagr_3y" in context.prompt


def test_context_is_filtered_deterministic_and_budgeted(tmp_path: Path) -> None:
    packet = load_fixture("financial_packet")
    summary = summarize_packet(packet)
    pre_model = detect_packet_changes(None, packet)
    pre_model["affected_sections"] = ["model_analysis"]
    for change in pre_model["changes"]:
        change["affected_sections"] = ["model_analysis"]
    previous_judgment = load_fixture("llm_judgment")
    evidence = {
        "fact:roe": {
            "metric_code": "roe_weighted",
            "value": 12.0,
            "source": "snap:financials",
        }
    }

    first = build_judgment_context(
        packet_summary=summary,
        pre_model_change_set=pre_model,
        previous_judgment=previous_judgment,
        evidence_by_ref=evidence,
        max_input_tokens=8000,
    )
    second = build_judgment_context(
        packet_summary=summary,
        pre_model_change_set=pre_model,
        previous_judgment=previous_judgment,
        evidence_by_ref=evidence,
        max_input_tokens=8000,
    )
    assert first.prompt == second.prompt
    assert first.manifest == second.manifest
    assert "示例客户基础形成护城河" not in first.prompt
    assert summary["summary_sha256"] == first.manifest["packet_summary_sha256"]

    output_dir = tmp_path / "llm-context"
    written = write_context_bundle(first, output_dir)
    assert {path.name for path in written} >= {
        "run_brief.json",
        "prompt.md",
        "valuation_packet_summary.json",
        "change_set.pre_model.json",
        "affected_evidence.json",
        "previous_judgment.json",
        "allowed_model_registry.json",
        "allowed_tools.json",
        "context_manifest.json",
        "llm_judgment.schema.json",
    }
    output_schema = json.loads(
        (output_dir / "llm_judgment.schema.json").read_text(encoding="utf-8")
    )
    assert [
        branch["properties"]["status"]["const"]
        for branch in output_schema["anyOf"]
    ] == ["completed", "blocked"]
    completed_payload = output_schema["anyOf"][0]["properties"]["payload"]
    assert "operations" in completed_payload["properties"]

    fresh_context = build_judgment_context(
        packet_summary=summary,
        pre_model_change_set=detect_packet_changes(None, packet),
    )
    fresh_dir = tmp_path / "llm-context-fresh"
    write_context_bundle(fresh_context, fresh_dir)
    fresh_schema = json.loads(
        (fresh_dir / "llm_judgment.schema.json").read_text(encoding="utf-8")
    )
    fresh_payload = fresh_schema["anyOf"][0]["properties"]["payload"]
    assert {
        "path_decision",
        "business_analysis",
        "quality_judgment",
        "instrument_profile",
        "market_assessments",
        "conclusion",
        "risks",
        "assumptions",
        "model_selection",
        "warnings",
    }.issubset(fresh_payload["required"])
    assert not (output_dir / "valuation_packet.json").exists()

    with pytest.raises(ContextBudgetExceeded):
        build_judgment_context(
            packet_summary=summary,
            pre_model_change_set=pre_model,
            previous_judgment=previous_judgment,
            evidence_by_ref=evidence,
            max_input_tokens=10,
        )


def test_section_cache_reuse_and_invalidation(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'cache.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        instrument = Instrument(name="缓存测试")
        session.add(instrument)
        session.commit()
        row = put_section(
            session,
            instrument_id=instrument.id,
            section_key="quality",
            content={"text": "未变化的质地判断"},
            input_refs=["fact:roe"],
            input_hashes={"fact:roe": "sha256:a"},
            model_versions={"pb_roe": "1.0.0"},
            created_from_run_id="run:base",
        )
        session.commit()

        assert get_reusable_section(
            session,
            instrument_id=instrument.id,
            section_key="quality",
            input_hashes={"fact:roe": "sha256:a"},
            model_versions={"pb_roe": "1.0.0"},
        ) == row
        assert get_reusable_section(
            session,
            instrument_id=instrument.id,
            section_key="quality",
            input_hashes={"fact:roe": "sha256:b"},
            model_versions={"pb_roe": "1.0.0"},
        ) is None

        assert invalidate_sections(
            session,
            instrument_id=instrument.id,
            changed_refs={"fact:roe"},
            changed_models=set(),
            reason="ROE 更新",
        ) == 1
        session.commit()
        assert get_reusable_section(
            session,
            instrument_id=instrument.id,
            section_key="quality",
            input_hashes={"fact:roe": "sha256:a"},
            model_versions={"pb_roe": "1.0.0"},
        ) is None


def test_patch_application_checks_base_and_scope() -> None:
    judgment = load_fixture("llm_judgment")
    patch = load_fixture("llm_judgment_patch")
    base_hash = sha256_json(judgment)
    patch["base_judgment_sha256"] = base_hash

    updated, output_hash = apply_judgment_patch(
        judgment,
        patch,
        expected_base_sha256=base_hash,
        expected_packet_sha256=judgment["packet_sha256"],
    )
    assert updated["assumptions"][0]["value"] == 2.5
    assert output_hash == sha256_json(updated)
    validate_contract("llm_judgment_v1", updated)

    with pytest.raises(PatchBaseMismatch):
        apply_judgment_patch(
            judgment,
            patch,
            expected_base_sha256="sha256:wrong",
            expected_packet_sha256=judgment["packet_sha256"],
        )

    invalid = copy.deepcopy(patch)
    invalid["operations"][0]["path"] = "/schema_version"
    with pytest.raises(InvalidPatch):
        apply_judgment_patch(
            judgment,
            invalid,
            expected_base_sha256=base_hash,
            expected_packet_sha256=judgment["packet_sha256"],
        )

    unresolved_patch = copy.deepcopy(patch)
    unresolved_patch["operations"][0]["evidence_refs"] = ["fact:missing"]
    with pytest.raises(Exception, match="unresolved"):
        validate_patch_evidence(
            unresolved_patch,
            packet_summary=summarize_packet(load_fixture("financial_packet")),
        )


def test_patch_can_move_judgment_to_a_new_packet() -> None:
    judgment = load_fixture("llm_judgment")
    patch = load_fixture("llm_judgment_patch")
    patch["base_judgment_sha256"] = sha256_json(judgment)
    new_packet_sha256 = "sha256:new-packet"
    patch["packet_sha256"] = new_packet_sha256
    patch["operations"].append(
        {
            "op": "replace",
            "path": "/packet_sha256",
            "value": new_packet_sha256,
            "reason": "bind the updated judgment to the current packet",
            "evidence_refs": patch["operations"][0]["evidence_refs"],
        }
    )

    updated, _ = apply_judgment_patch(
        judgment,
        patch,
        expected_base_sha256=sha256_json(judgment),
        expected_packet_sha256=new_packet_sha256,
    )
    assert updated["packet_sha256"] == new_packet_sha256


def test_incremental_validation_accepts_refs_from_affected_evidence() -> None:
    context = SimpleNamespace(
        packet_summary={
            "evidence_index": [
                {
                    "ref": "fact:existing",
                    "label": "book_value_per_share",
                    "source_id": "snap:1",
                }
            ]
        },
        affected_evidence={
            "fact:new": {
                "metric_code": "equity_parent",
                "source_snapshot_id": 2,
            }
        },
    )

    summary = _validation_packet_summary(context)  # type: ignore[arg-type]

    assert {item["ref"] for item in summary["evidence_index"]} == {
        "fact:existing",
        "fact:new",
    }


def test_distress_assumption_aliases_are_normalized() -> None:
    judgment = copy.deepcopy(load_fixture("llm_judgment"))
    judgment["model_selection"] = [
        {"model_id": "distress_recovery", "reason": "test"}
    ]
    judgment["assumptions"].extend(
        [
            {
                "key": "survival_probability",
                "value": 45.0,
                "unit": "%",
                "reason": "test",
                "evidence_refs": ["fact:628"],
            },
            {
                "key": "going_concern_pb",
                "value": 0.4,
                "unit": "x",
                "reason": "test",
                "evidence_refs": ["fact:628"],
            },
            {
                "key": "liquidation_recovery_rate",
                "value": 30.0,
                "unit": "%",
                "reason": "test",
                "evidence_refs": ["fact:628"],
            },
        ]
    )

    normalized = normalize_required_return_assumptions(
        judgment,
        packet_summary=summarize_packet(load_fixture("financial_packet")),
    )
    values = {
        item["key"]: item["value"]
        for item in normalized["assumptions"]
    }
    units = {
        item["key"]: item["unit"]
        for item in normalized["assumptions"]
    }

    assert values["survival_probability_low"] == pytest.approx(0.30)
    assert values["survival_probability_mid"] == pytest.approx(0.45)
    assert values["survival_probability_high"] == pytest.approx(0.60)
    assert values["liquidation_recovery_pct"] == pytest.approx(0.30)
    assert units["liquidation_recovery_pct"] == "fraction"
    assert values["going_concern_pb"] == pytest.approx(0.40)


def test_distress_canonical_percentages_are_normalized() -> None:
    judgment = copy.deepcopy(load_fixture("llm_judgment"))
    judgment["model_selection"] = [
        {"model_id": "distress_recovery", "reason": "test"}
    ]
    judgment["assumptions"].extend(
        [
            {
                "key": "survival_probability_low",
                "value": 5.0,
                "unit": "%",
                "reason": "test",
                "evidence_refs": ["fact:628"],
            },
            {
                "key": "survival_probability_mid",
                "value": 20.0,
                "unit": "%",
                "reason": "test",
                "evidence_refs": ["fact:628"],
            },
            {
                "key": "survival_probability_high",
                "value": 40.0,
                "unit": "%",
                "reason": "test",
                "evidence_refs": ["fact:628"],
            },
            {
                "key": "going_concern_pb",
                "value": 0.4,
                "unit": "x",
                "reason": "test",
                "evidence_refs": ["fact:628"],
            },
            {
                "key": "liquidation_recovery_pct",
                "value": 0.0,
                "unit": "%",
                "reason": "test",
                "evidence_refs": ["fact:628"],
            },
        ]
    )

    normalized = normalize_required_return_assumptions(
        judgment,
        packet_summary=summarize_packet(load_fixture("financial_packet")),
    )
    assumptions = {
        item["key"]: item
        for item in normalized["assumptions"]
    }

    assert assumptions["survival_probability_low"]["value"] == pytest.approx(
        0.05
    )
    assert assumptions["survival_probability_mid"]["value"] == pytest.approx(
        0.20
    )
    assert assumptions["survival_probability_high"]["value"] == pytest.approx(
        0.40
    )
    assert assumptions["liquidation_recovery_pct"]["value"] == pytest.approx(
        0.0
    )
    assert assumptions["liquidation_recovery_pct"]["unit"] == "fraction"


def test_distress_canonical_fractions_are_preserved() -> None:
    judgment = copy.deepcopy(load_fixture("llm_judgment"))
    judgment["model_selection"] = [
        {"model_id": "distress_recovery", "reason": "test"}
    ]
    judgment["assumptions"].extend(
        [
            {
                "key": "survival_probability_low",
                "value": 0.05,
                "unit": "fraction",
                "reason": "test",
                "evidence_refs": ["fact:628"],
            },
            {
                "key": "survival_probability_mid",
                "value": 0.20,
                "unit": "fraction",
                "reason": "test",
                "evidence_refs": ["fact:628"],
            },
            {
                "key": "survival_probability_high",
                "value": 0.40,
                "unit": "fraction",
                "reason": "test",
                "evidence_refs": ["fact:628"],
            },
            {
                "key": "going_concern_pb",
                "value": 0.4,
                "unit": "x",
                "reason": "test",
                "evidence_refs": ["fact:628"],
            },
            {
                "key": "liquidation_recovery_pct",
                "value": 0.0,
                "unit": "fraction",
                "reason": "test",
                "evidence_refs": ["fact:628"],
            },
        ]
    )

    normalized = normalize_required_return_assumptions(
        judgment,
        packet_summary=summarize_packet(load_fixture("financial_packet")),
    )
    values = {
        item["key"]: item["value"]
        for item in normalized["assumptions"]
    }

    assert values["survival_probability_low"] == pytest.approx(0.05)
    assert values["survival_probability_mid"] == pytest.approx(0.20)
    assert values["survival_probability_high"] == pytest.approx(0.40)
    assert values["liquidation_recovery_pct"] == pytest.approx(0.0)


def test_judgment_validation_checks_path_models_ranges_and_refs() -> None:
    packet_summary = summarize_packet(load_fixture("financial_packet"))
    allowed_registry = {
        "pb_roe": {
            "version": "1.0.0",
            "paths": ["financial"],
            "required_inputs": ["roe"],
            "output_keys": ["fair_pb"],
            "formula_id": "pb_roe.v1",
            "latex": "$PB=ROE/r$",
        }
    }
    judgment = load_fixture("llm_judgment")
    validate_judgment(
        judgment,
        packet_summary=packet_summary,
        allowed_model_registry=allowed_registry,
    )

    wrong_path = copy.deepcopy(judgment)
    wrong_path["path_decision"]["path"] = "etf"
    with pytest.raises(Exception, match="not a packet candidate"):
        validate_judgment(
            wrong_path,
            packet_summary=packet_summary,
            allowed_model_registry=allowed_registry,
        )

    wrong_model = copy.deepcopy(judgment)
    wrong_model["model_selection"][0]["model_id"] = "unknown"
    with pytest.raises(Exception, match="not allowed"):
        validate_judgment(
            wrong_model,
            packet_summary=packet_summary,
            allowed_model_registry=allowed_registry,
        )

    out_of_range = copy.deepcopy(judgment)
    out_of_range["assumptions"][0]["value"] = 0.8
    with pytest.raises(Exception, match="outside"):
        validate_judgment(
            out_of_range,
            packet_summary=packet_summary,
            allowed_model_registry=allowed_registry,
            assumption_ranges={"long_term_growth": (-0.2, 0.3)},
        )

    unresolved = copy.deepcopy(judgment)
    unresolved["assumptions"][0]["evidence_refs"] = ["fact:missing"]
    with pytest.raises(Exception, match="unresolved"):
        validate_judgment(
            unresolved,
            packet_summary=packet_summary,
            allowed_model_registry=allowed_registry,
        )

    missing_assumption = copy.deepcopy(judgment)
    missing_assumption["assumptions"] = []
    with pytest.raises(Exception, match="missing required assumptions"):
        validate_judgment(
            missing_assumption,
            packet_summary=packet_summary,
            allowed_model_registry=allowed_registry,
        )


def test_high_roe_judgment_assumption_is_allowed() -> None:
    packet_summary = summarize_packet(load_fixture("financial_packet"))
    allowed_registry = {
        "pb_roe": {
            "version": "1.0.0",
            "paths": ["financial"],
            "required_inputs": ["roe"],
            "output_keys": ["fair_pb"],
            "formula_id": "pb_roe.v1",
            "latex": "$PB=ROE/r$",
        }
    }
    judgment = copy.deepcopy(load_fixture("llm_judgment"))
    judgment["assumptions"].append(
        {
            "key": "normalized_roe",
            "value": 30.09,
            "unit": "%",
            "reason": "test high-ROE company",
            "evidence_refs": judgment["assumptions"][0]["evidence_refs"],
        }
    )

    validate_judgment(
        judgment,
        packet_summary=packet_summary,
        allowed_model_registry=allowed_registry,
    )

    judgment["assumptions"][-1]["value"] = 100.01
    with pytest.raises(Exception, match="outside"):
        validate_judgment(
            judgment,
            packet_summary=packet_summary,
            allowed_model_registry=allowed_registry,
        )


class FakeJudgmentExecutor:
    def __init__(
        self,
        payload: dict[str, Any],
        *,
        status: str = "completed",
        exit_code: int = 0,
    ) -> None:
        self.payload = payload
        self.status = status
        self.exit_code = exit_code

    def run(
        self,
        *,
        cwd: Path,
        prompt: str,
        output_schema: Path,
        output_path: Path,
    ) -> JudgmentExecutorResult:
        del prompt
        assert output_schema.is_file()
        output_path.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "status": self.status,
                    "payload": self.payload,
                }
            ),
            encoding="utf-8",
        )
        stdout = cwd / "fake.stdout"
        stderr = cwd / "fake.stderr"
        stdout.write_text("", encoding="utf-8")
        stderr.write_text("", encoding="utf-8")
        return JudgmentExecutorResult(
            exit_code=self.exit_code,
            stdout_path=stdout,
            stderr_path=stderr,
            output_path=output_path,
            usage=None,
        )


def test_fake_judgment_service_writes_first_and_incremental_results(
    tmp_path: Path,
) -> None:
    packet = load_fixture("financial_packet")
    summary = summarize_packet(packet)
    initial = detect_packet_changes(None, packet)
    first_context = build_judgment_context(
        packet_summary=summary,
        pre_model_change_set=initial,
    )
    first = run_judgment_task(
        context=first_context,
        base_judgment=None,
        output_dir=tmp_path / "first",
        executor=FakeJudgmentExecutor(load_fixture("llm_judgment")),
    )
    assert first.status == "completed"
    assert (tmp_path / "first" / "llm_judgment.json").is_file()
    assert isinstance(first, JudgmentRunResult)

    judgment = load_fixture("llm_judgment")
    patch = load_fixture("llm_judgment_patch")
    patch["base_judgment_sha256"] = sha256_json(judgment)
    incremental_context = build_judgment_context(
        packet_summary=summary,
        pre_model_change_set=initial,
        previous_judgment=judgment,
    )
    incremental = run_judgment_task(
        context=incremental_context,
        base_judgment=judgment,
        output_dir=tmp_path / "incremental",
        executor=FakeJudgmentExecutor(patch),
    )
    assert incremental.judgment is not None
    assert incremental.judgment["assumptions"][0]["value"] == 3.0
    assert incremental.patch == patch
    assert (tmp_path / "incremental" / "llm_judgment_patch.json").is_file()


def test_judgment_service_binds_patch_hashes_on_the_server(
    tmp_path: Path,
) -> None:
    packet = load_fixture("financial_packet")
    summary = summarize_packet(packet)
    change_set = detect_packet_changes(None, packet)
    judgment = load_fixture("llm_judgment")
    patch = load_fixture("llm_judgment_patch")
    patch.pop("base_judgment_sha256")
    patch.pop("packet_sha256")
    context = build_judgment_context(
        packet_summary=summary,
        pre_model_change_set=change_set,
        previous_judgment=judgment,
    )

    result = run_judgment_task(
        context=context,
        base_judgment=judgment,
        output_dir=tmp_path / "server-bound",
        executor=FakeJudgmentExecutor(patch),
    )

    assert result.patch is not None
    assert result.patch["base_judgment_sha256"] == sha256_json(judgment)
    assert result.patch["packet_sha256"] == summary["packet_sha256"]


def test_judgment_response_usage_survives_validation_failure(
    tmp_path: Path,
) -> None:
    packet = load_fixture("financial_packet")
    summary = summarize_packet(packet)
    change_set = detect_packet_changes(None, packet)
    judgment = load_fixture("llm_judgment")
    patch = load_fixture("llm_judgment_patch")
    patch["operations"][0]["evidence_refs"] = ["fact:not-owned"]
    context = build_judgment_context(
        packet_summary=summary,
        pre_model_change_set=change_set,
        previous_judgment=judgment,
    )
    ai_run = AiRun(
        job_id=1,
        instrument_id=1,
        status="running",
        model_name="deepseek-flash",
        call_type="judgment",
        metadata_json={},
    )

    with pytest.raises(JudgmentValidationError):
        run_judgment_task(
            context=context,
            base_judgment=judgment,
            output_dir=tmp_path / "invalid-patch",
            executor=FakeJudgmentExecutor(patch),
            ai_run=ai_run,
            model_name="deepseek-flash",
            model_version="deepseek-flash",
        )

    assert ai_run.call_type == "judgment_response"
    assert ai_run.input_tokens is not None
    assert ai_run.input_tokens > 0
    assert ai_run.output_tokens is not None
    assert ai_run.output_tokens > 0


def test_fake_judgment_service_preserves_blocked_result(tmp_path: Path) -> None:
    packet = load_fixture("financial_packet")
    summary = summarize_packet(packet)
    change_set = detect_packet_changes(None, packet)
    context = build_judgment_context(
        packet_summary=summary,
        pre_model_change_set=change_set,
    )
    with pytest.raises(Exception, match="审计证据"):
        run_judgment_task(
            context=context,
            base_judgment=None,
            output_dir=tmp_path / "blocked",
            executor=FakeJudgmentExecutor(
                load_fixture("llm_task_blocked"),
                status="blocked",
                exit_code=0,
            ),
        )
    assert (tmp_path / "blocked" / "llm_task_blocked.json").is_file()
    assert not (tmp_path / "blocked" / "llm_judgment.json").exists()


def test_invalid_llm_output_does_not_create_judgment(tmp_path: Path) -> None:
    packet = load_fixture("financial_packet")
    summary = summarize_packet(packet)
    change_set = detect_packet_changes(None, packet)
    context = build_judgment_context(
        packet_summary=summary,
        pre_model_change_set=change_set,
    )
    invalid = load_fixture("llm_judgment")
    invalid["model_selection"][0]["model_id"] = "not_registered"
    with pytest.raises(Exception, match="not allowed"):
        run_judgment_task(
            context=context,
            base_judgment=None,
            output_dir=tmp_path / "invalid",
            executor=FakeJudgmentExecutor(invalid),
        )
    assert not (tmp_path / "invalid" / "llm_judgment.json").exists()


def test_structurally_invalid_llm_output_fails_before_normalization(
    tmp_path: Path,
) -> None:
    packet = load_fixture("financial_packet")
    summary = summarize_packet(packet)
    change_set = detect_packet_changes(None, packet)
    context = build_judgment_context(
        packet_summary=summary,
        pre_model_change_set=change_set,
    )
    invalid = load_fixture("llm_judgment")
    invalid["business_analysis"]["business"] = {
        "summary": "业务概述写成了错误的对象结构。"
    }
    with pytest.raises(Exception, match=r"business_analysis\.business"):
        run_judgment_task(
            context=context,
            base_judgment=None,
            output_dir=tmp_path / "invalid-shape",
            executor=FakeJudgmentExecutor(invalid),
        )
    assert not (
        tmp_path / "invalid-shape" / "llm_judgment.json"
    ).exists()


def test_judgment_service_rejects_nonaccepted_packet_summary(tmp_path: Path) -> None:
    packet = load_fixture("financial_packet")
    summary = summarize_packet(packet)
    summary["data_quality"]["status"] = "blocked"
    change_set = detect_packet_changes(None, packet)
    with pytest.raises(ValueError, match="data_quality"):
        build_judgment_context(
            packet_summary=summary,
            pre_model_change_set=change_set,
        )


def test_llm_usage_is_persisted_on_ai_run() -> None:
    run = AiRun(job_id=1, instrument_id=1)
    context = load_fixture("context_manifest")
    record_llm_usage(
        run,
        packet_sha256="sha256:packet",
        prompt="prompt",
        output={"status": "ok"},
        context_manifest=context,
        context_manifest_path="/tmp/context_manifest.json",
        token_usage=TokenUsage(
            input_tokens=100,
            cached_input_tokens=40,
            output_tokens=20,
        ),
        model_name="deepseek-flash",
        model_version="test",
        call_type="judgment",
        affected_sections=["quality", "valuation"],
    )
    assert run.input_packet_sha256 == "sha256:packet"
    assert run.context_manifest_sha256 == sha256_json(context)
    assert run.input_tokens == 100
    assert run.cached_input_tokens == 40
    assert run.output_tokens == 20
    assert run.affected_sections_json == ["quality", "valuation"]


def test_evidence_queries_facts_metrics_and_snippets(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'evidence.db'}")
    Base.metadata.create_all(engine)
    raw = json.dumps(
        {
            "result": {
                "data": [
                    {
                        "TOTALOPERATEREVE": 264852000000,
                        "PARENTNETPROFIT": 116476000000,
                    }
                ]
            }
        }
    ).encode()
    store = ArtifactStore(tmp_path / "source_snapshots")
    artifact = store.store_bytes(raw, max_bytes=10000, suffix=".json")

    with Session(engine) as session:
        instrument = Instrument(name="证据测试")
        session.add(instrument)
        session.flush()
        snapshot = SourceSnapshot(
            instrument_id=instrument.id,
            provider="eastmoney",
            adapter_id="eastmoney.financials",
            adapter_version="1.0.0",
            retrieved_at=datetime.now(UTC).replace(tzinfo=None),
            observed_at=date(2026, 9, 30),
            available_at=date(2026, 10, 31),
            available_at_basis="notice_date",
            content_type="application/json",
            content_encoding="utf-8",
            content_bytes=artifact.bytes,
            content_complete=True,
            content_sha256=artifact.sha256,
            storage_path=artifact.storage_path,
            validation_passed=True,
            validation_errors_json=[],
            parser_version="test",
        )
        session.add(snapshot)
        session.flush()
        fact = FactObservation(
            fact_key="fact-key",
            instrument_id=instrument.id,
            provider="eastmoney",
            adapter_id="eastmoney.financials",
            metric_code="revenue",
            period_start=date(2026, 1, 1),
            period_end=date(2026, 9, 30),
            period_type="ytd",
            frequency="quarterly",
            basis="consolidated",
            currency="CNY",
            unit="CNY",
            numeric_value=264852000000,
            text_value=None,
            observed_at=date(2026, 9, 30),
            available_at=date(2026, 10, 31),
            available_at_basis="notice_date",
            backtest_eligible=True,
            source_snapshot_id=snapshot.id,
            source_attempt_id=None,
            source_locator="result.data[0].TOTALOPERATEREVE",
            parser_version="test",
            quality_status="crosschecked",
            metadata_json={},
        )
        session.add(fact)
        session.commit()

        asserted = get_fact(session, f"fact:{fact.id}")
        assert asserted["numeric_value"] == 264852000000
        snippet = get_snapshot_snippet(
            session,
            storage_root=tmp_path,
            snapshot_ref=f"snap:{snapshot.id}",
            locator="result.data[0].PARENTNETPROFIT",
            max_chars=100,
        )
        assert snippet["content"].strip() == "116476000000"
        snapshot.content_encoding = "gzip"
        session.commit()
        snippet = get_snapshot_snippet(
            session,
            storage_root=tmp_path,
            snapshot_ref=f"snap:{snapshot.id}",
            locator="result.data[0].PARENTNETPROFIT",
            max_chars=100,
        )
        assert snippet["content"].strip() == "116476000000"

        metric = get_metric(
            load_fixture("financial_packet"),
            "metric:pb",
        )
        assert metric["value"] == 0.92
        summary_metric = get_metric(
            summarize_packet(load_fixture("financial_packet")),
            "metric:pb",
        )
        assert summary_metric["value"] == 0.92
        with pytest.raises(EvidenceLookupError):
            get_metric(load_fixture("financial_packet"), "metric:missing")
