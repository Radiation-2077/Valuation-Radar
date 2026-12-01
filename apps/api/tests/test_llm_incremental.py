from __future__ import annotations

import copy
import json
from datetime import UTC, date, datetime
from pathlib import Path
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
from app.llm.judgment import (
    InvalidPatch,
    PatchBaseMismatch,
    apply_judgment_patch,
)
from app.llm.section_cache import (
    get_reusable_section,
    invalidate_sections,
    put_section,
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


def test_context_is_filtered_deterministic_and_budgeted(tmp_path: Path) -> None:
    packet = load_fixture("financial_packet")
    summary = summarize_packet(packet)
    pre_model = detect_packet_changes(None, packet)
    previous_judgment = load_fixture("llm_judgment")
    previous_judgment["presentation"] = "DO_NOT_SEND"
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
    assert "presentation" not in first.prompt
    assert "DO_NOT_SEND" not in first.prompt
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
        "llm_judgment_patch_v1.schema.json",
    }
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
        model_name="codex",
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

        metric = get_metric(
            load_fixture("financial_packet"),
            "metric:pb",
        )
        assert metric["value"] == 0.92
        with pytest.raises(EvidenceLookupError):
            get_metric(load_fixture("financial_packet"), "metric:missing")
