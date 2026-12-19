from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.v1.router import get_chat_executor
from app.core.config import Settings
from app.db.base import Base
from app.db.session import get_db
from app.llm.deepseek_chat import DeepSeekChatChunk
from app.llm.judgment import JudgmentCarryForwardError, carry_forward_judgment
from app.llm.usage import TokenUsage
from app.main import app as fastapi_app
from app.models import (
    Instrument,
    RankingEntry,
    SourceFetchAttempt,
    SourceSnapshot,
    ValuationReport,
    ValuationRun,
)
from app.services.importer import import_valuation_card
from app.services.run_details import get_valuation_run_detail
from app.services.run_diagnostics import explain_blocked_run
from app.services.valuation_runs import publish_valuation_run
from app.valuation.card_assembly import _global_range_result
from app.valuation.card_builder import (
    CardAssemblyBlocked,
    assemble_card,
    build_card_assembly_input,
    build_card_validation_report,
)
from app.valuation.contracts import ModelInputs
from app.valuation.engine import (
    build_calculation_trace,
    execute_models_cached,
    run_model,
    sha256_json,
)
from app.valuation.models.common import (
    EXPECTED_RETURN_DEFINITION,
    MAX_DRAWDOWN_DEFINITION,
    POSITION_PRICE_LADDER_DEFINITION,
    POSITION_TRANCHES_DEFINITION,
    SAFETY_MARGIN_DEFINITION,
)
from app.valuation.models.financial import PB_ROE_DEFINITION, PEV_DEFINITION
from app.valuation.publication import (
    BUNDLE_FILENAME,
    PublicationError,
    bundle_hash,
    canonical_json_bytes,
    publish_publication_bundle,
    verify_publication_bundle,
)
from app.valuation.registry import REGISTRY_VERSION
from app.valuation.replay import (
    diff_publication_bundles,
    read_context_budget,
    replay_publication,
    verify_trace,
)

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "apps" / "api" / "tests" / "fixtures" / "valuation"
RUN_ID = "run:financial-demo"
CREATED_AT = "2026-11-28T09:35:00+08:00"


def test_global_range_accepts_gordon_native_fair_value_outputs() -> None:
    assert _global_range_result(
        {
            "gordon_reverse": {
                "outputs": {
                    "fair_value_low": 1100.0,
                    "fair_value_mid": 1245.0,
                    "fair_value_high": 1400.0,
                }
            }
        },
        "gordon_reverse",
    ) == ("gordon_reverse", "fair_value")


def load_fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def _model_inputs(
    values: dict[str, Any],
    *,
    refs: dict[str, str] | None = None,
    parameters: dict[str, Any] | None = None,
) -> ModelInputs:
    return ModelInputs(
        values=values,
        refs=refs or {},
        parameters=parameters or {},
    )


def _model_results(
    *,
    current_price: float = 10.5,
    growth: float = 3.0,
    run_id: str = RUN_ID,
) -> list[dict[str, Any]]:
    pb_roe = run_model(
        PB_ROE_DEFINITION,
        _model_inputs(
            {
                "roe": 12.0,
                "growth": growth,
                "required_return": 11.5,
                "book_value_per_share": 24.5555555556,
            },
            refs={
                "roe": "metric:roe-normalized",
                "growth": "assumption:long_term_growth",
                "required_return": "assumption:required_return_a",
                "book_value_per_share": "fact:book-value",
            },
        ),
        run_id=run_id,
    )
    pev = run_model(
        PEV_DEFINITION,
        _model_inputs(
            {
                "ev_per_share": 20.0,
                "pev_low": 1.1,
                "pev_mid": 1.3,
                "pev_high": 1.5,
            },
            refs={
                "ev_per_share": "fact:book-value",
                "pev_low": "assumption:pev_low",
                "pev_mid": "assumption:pev_mid",
                "pev_high": "assumption:pev_high",
            },
        ),
        run_id=run_id,
    )
    safety = run_model(
        SAFETY_MARGIN_DEFINITION,
        _model_inputs(
            {"fair_value": 26.0, "current_price": current_price},
            refs={
                "fair_value": "model:pev_sensitivity.outputs.fair_price_mid",
                "current_price": "fact:quote-a",
            },
        ),
        run_id=run_id,
    )
    expected = run_model(
        EXPECTED_RETURN_DEFINITION,
        _model_inputs(
            {
                "dividend": 4.2,
                "growth": 4.0,
                "fx": 0.0,
                "valuation": 5.0,
            },
            refs={
                "dividend": "metric:dividend-yield",
                "growth": "assumption:long_term_growth",
                "fx": "macro:hkd_cny",
                "valuation": "model:pev_sensitivity.outputs.fair_price_mid",
            },
        ),
        run_id=run_id,
    )
    position = run_model(
        POSITION_TRANCHES_DEFINITION,
        _model_inputs({}),
        run_id=run_id,
    )
    ladder = run_model(
        POSITION_PRICE_LADDER_DEFINITION,
        _model_inputs(
            {"current_price": current_price, "fair_low": 22.0},
            refs={
                "current_price": "fact:quote-a",
                "fair_low": "model:pev_sensitivity.outputs.fair_price_low",
            },
        ),
        run_id=run_id,
    )
    drawdown = run_model(
        MAX_DRAWDOWN_DEFINITION,
        _model_inputs(
            {"stress_value": 7.9, "current_price": current_price},
            refs={
                "stress_value": "assumption:stress_value",
                "current_price": "fact:quote-a",
            },
        ),
        run_id=run_id,
    )
    return [pb_roe, pev, safety, expected, position, ladder, drawdown]


def _source_refs() -> list[dict[str, Any]]:
    return [
        {
            "market": "A",
            "code": "600000.SH",
            "currency": "CNY",
            "price_ref": "fact:quote-a",
            "fair_low_ref": "model:pev_sensitivity.outputs.fair_price_low",
            "fair_mid_ref": "model:pev_sensitivity.outputs.fair_price_mid",
            "fair_high_ref": "model:pev_sensitivity.outputs.fair_price_high",
            "pe_ref": "metric:pe",
            "pb_ref": "metric:pb",
            "dividend_yield_after_tax_ref": "metric:dividend-yield",
            "percentile_ref": "metric:valuation-percentile",
            "safety_margin_ref": "model:safety_margin.outputs.safety_margin",
            "downside_ref": "model:maximum_drawdown.outputs.max_drawdown_pct",
            "expected_return_refs": {
                "dividend": "model:expected_return_total.outputs.dividend",
                "growth": "model:expected_return_total.outputs.growth",
                "valuation": "model:expected_return_total.outputs.valuation",
                "fx": "model:expected_return_total.outputs.fx",
                "total": "model:expected_return_total.outputs.expected_return_total",
            },
            "tranche_refs": [
                {
                    "price_ref": "model:position_price_ladder.outputs.tranche_price_1",
                    "allocation_ref": (
                        "model:position_tranches.outputs.tranche_valuation"
                    ),
                },
                {
                    "price_ref": "model:position_price_ladder.outputs.tranche_price_2",
                    "allocation_ref": (
                        "model:position_tranches.outputs.tranche_evidence"
                    ),
                },
                {
                    "price_ref": "model:position_price_ladder.outputs.tranche_price_3",
                    "allocation_ref": (
                        "model:position_tranches.outputs.tranche_stabilization"
                    ),
                },
                {
                    "price_ref": "model:position_price_ladder.outputs.tranche_price_4",
                    "allocation_ref": (
                        "model:position_tranches.outputs.tranche_catalyst"
                    ),
                },
            ],
        }
    ]


def _augmented_packet() -> tuple[dict[str, Any], dict[str, bytes]]:
    packet = load_fixture("financial_packet")
    snapshot_files = {
        "snap:quote-a": b'{"source":"tencent","price":10.5}\n',
        "snap:financials": b'{"source":"eastmoney","roe":12.0}\n',
    }
    for snapshot in packet["source_snapshots"]:
        snapshot_id = snapshot["snapshot_id"]
        snapshot["content_sha256"] = "sha256:" + hashlib.sha256(
            snapshot_files[snapshot_id]
        ).hexdigest()
    packet["facts"].extend(
        [
            _fact("fact:max-drawdown", "max_drawdown_pct", -25.0, "%"),
            _fact("fact:rf-cny", "macro.rf_cny", 1.65, "%"),
            _fact("fact:rf-usd", "macro.rf_usd", 4.2, "%"),
            _fact("fact:fx-usd-cny", "macro.usd_cny", 7.1, "CNY/USD"),
            _fact("fact:fx-hkd-cny", "macro.hkd_cny", 0.91, "CNY/HKD"),
        ]
    )
    packet["derived_metrics"].extend(
        [
            _metric("metric:pe", "pe", 5.5, "x"),
            _metric("metric:dividend-yield", "dividend_yield_after_tax", 4.2, "%"),
            _metric("metric:valuation-percentile", "valuation_percentile", 30.0, "%"),
        ]
    )
    packet["packet_sha256"] = sha256_json(
        {**packet, "packet_sha256": ""}
    )
    return packet, snapshot_files


def _fact(fact_id: str, code: str, value: float, unit: str) -> dict[str, Any]:
    return {
        "fact_id": fact_id,
        "metric_code": code,
        "period_start": None,
        "period_end": "2026-11-27",
        "period_type": "point_in_time",
        "value": value,
        "unit": unit,
        "observed_at": "2026-11-27",
        "available_at": "2026-11-27",
        "available_at_basis": "fetched_at",
        "backtest_eligible": True,
        "source_snapshot_id": "snap:quote-a",
        "source_attempt_id": "attempt:quote-a",
        "quality_status": "crosschecked",
    }


def _metric(metric_id: str, code: str, value: float, unit: str) -> dict[str, Any]:
    return {
        "metric_id": metric_id,
        "metric_code": code,
        "value": value,
        "unit": unit,
        "as_of": "2026-11-27",
        "formula_id": f"{code}.v1",
        "input_refs": ["fact:quote-a"],
        "parameters": {},
        "formula_version": "1.0.0",
        "output_hash": sha256_json({"metric_id": metric_id, "value": value}),
    }


def _judgment(packet: dict[str, Any]) -> dict[str, Any]:
    judgment = load_fixture("llm_judgment")
    judgment["packet_sha256"] = packet["packet_sha256"]
    return judgment


def _build_card(
    packet: dict[str, Any] | None = None,
    judgment: dict[str, Any] | None = None,
    model_results: list[dict[str, Any]] | None = None,
    reusable_sections: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    resolved_packet, _ = _augmented_packet() if packet is None else (packet, {})
    resolved_judgment = _judgment(resolved_packet) if judgment is None else judgment
    return assemble_card(
        packet=resolved_packet,
        judgment=resolved_judgment,
        model_results=_model_results() if model_results is None else model_results,
        market_sources=_source_refs(),
        macro_refs={
            "rf_cny": "fact:rf-cny",
            "rf_usd": "fact:rf-usd",
            "usd_cny": "fact:fx-usd-cny",
            "hkd_cny": "fact:fx-hkd-cny",
            "as_of": "fact:rf-cny",
        },
        generated_at=CREATED_AT,
        reusable_sections=reusable_sections,
    )


def test_deterministic_card_assembly_is_schema_1_2_and_reuses_section_bytes() -> None:
    packet, _ = _augmented_packet()
    judgment = _judgment(packet)
    model_results = _model_results()
    card = _build_card(packet, judgment, model_results)

    assert card["schema_version"] == "1.2"
    assert card["markets"][0]["fair_mid"] == 26.0
    assert card["markets"][0]["safety_margin_pct"] == pytest.approx(59.6153846)
    assert card["markets"][0]["position"]["tranches"][0]["allocation_pct"] == pytest.approx(30)

    quality = next(
        section
        for section in card["presentation"]["sections"]
        if section["role"] == "quality"
    )
    rebuilt = _build_card(
        packet,
        judgment,
        model_results,
        reusable_sections={"quality": quality},
    )
    rebuilt_quality = next(
        section
        for section in rebuilt["presentation"]["sections"]
        if section["role"] == "quality"
    )
    assert canonical_json_bytes(rebuilt_quality) == canonical_json_bytes(quality)


def test_single_market_card_does_not_require_unused_us_macro() -> None:
    packet, _ = _augmented_packet()
    judgment = _judgment(packet)
    card = assemble_card(
        packet=packet,
        judgment=judgment,
        model_results=_model_results(),
        market_sources=_source_refs(),
        macro_refs={
            "rf_cny": "fact:rf-cny",
            "as_of": "fact:rf-cny",
        },
        generated_at=CREATED_AT,
    )

    assert card["macro"]["rf_cny"] == pytest.approx(1.65)
    assert card["macro"]["as_of"] == "2026-11-27"
    assert "rf_usd" not in card["macro"]


def test_large_negative_safety_margin_ratio_is_converted_to_percent() -> None:
    packet, _ = _augmented_packet()
    judgment = _judgment(packet)
    next(
        fact
        for fact in packet["facts"]
        if fact["fact_id"] == "fact:quote-a"
    )["value"] = 260.0

    card = _build_card(
        packet,
        judgment,
        _model_results(current_price=260.0),
    )

    assert card["markets"][0]["fair_mid"] == 26.0
    assert card["markets"][0]["safety_margin_pct"] == pytest.approx(-900.0)


def test_zero_fair_value_uses_distress_safety_margin() -> None:
    packet, _ = _augmented_packet()
    judgment = _judgment(packet)
    model_results = _model_results()
    primary = next(
        result
        for result in model_results
        if result["model_id"] == "pev_sensitivity"
    )
    primary["outputs"].update(
        {
            "fair_price_low": 0.0,
            "fair_price_mid": 0.0,
            "fair_price_high": 0.0,
        }
    )
    safety = next(
        result
        for result in model_results
        if result["model_id"] == "safety_margin"
    )
    safety["outputs"]["safety_margin"] = -1.0

    card = _build_card(packet, judgment, model_results)

    assert card["markets"][0]["fair_mid"] == 0.0
    assert card["markets"][0]["safety_margin_pct"] == pytest.approx(-100.0)


def test_user_facing_narratives_strip_internal_evidence_refs() -> None:
    packet, _ = _augmented_packet()
    judgment = _judgment(packet)
    judgment["conclusion"]["thesis"] += "（fact:1、fact:2）。"
    judgment["risks"][0] += "（macro:1）。"
    judgment["market_assessments"][0]["downside_scenario"] += "（quote:a:1）。"

    card = _build_card(packet, judgment, _model_results())

    assert "fact:" not in card["conclusion"]["thesis"]
    assert all("macro:" not in risk for risk in card["risks"])
    assert "quote:" not in card["markets"][0]["downside"]["scenario"]


def test_missing_model_result_blocks_card_without_fabricating_values() -> None:
    packet, _ = _augmented_packet()
    judgment = _judgment(packet)
    model_results = [
        result for result in _model_results() if result["model_id"] != "pb_roe"
    ]

    with pytest.raises(CardAssemblyBlocked) as raised:
        _build_card(packet, judgment, model_results)
    assert raised.value.error_code == "missing_model_result"
    assert raised.value.as_error()["status"] == "blocked"


def test_unsourced_card_value_blocks_assembly() -> None:
    packet, _ = _augmented_packet()
    judgment = _judgment(packet)
    market_sources = _source_refs()
    market_sources[0]["pe_ref"] = "fact:missing-pe"

    with pytest.raises(CardAssemblyBlocked) as raised:
        assemble_card(
            packet=packet,
            judgment=judgment,
            model_results=_model_results(),
            market_sources=market_sources,
            macro_refs={
                "rf_cny": "fact:rf-cny",
                "rf_usd": "fact:rf-usd",
                "usd_cny": "fact:fx-usd-cny",
                "hkd_cny": "fact:fx-hkd-cny",
                "as_of": "fact:rf-cny",
            },
            generated_at=CREATED_AT,
        )
    assert raised.value.error_code == "unresolved_card_value_source"


def test_price_only_update_can_carry_judgment_without_llm() -> None:
    judgment = load_fixture("llm_judgment")
    carried = carry_forward_judgment(
        judgment,
        change_set={
            "requires_judgment_llm": False,
            "changes": [
                {"change_type": "price_changed", "requires_judgment_llm": False}
            ],
        },
        new_packet_sha256="sha256:new-price-packet",
    )
    assert carried["packet_sha256"] == "sha256:new-price-packet"
    assert carried["conclusion"] == judgment["conclusion"]

    with pytest.raises(JudgmentCarryForwardError):
        carry_forward_judgment(
            judgment,
            change_set={
                "requires_judgment_llm": True,
                "changes": [
                    {
                        "change_type": "new_financial_period",
                        "requires_judgment_llm": True,
                    }
                ],
            },
            new_packet_sha256="sha256:new-financial-packet",
        )


def test_publication_bundle_verification_and_ranking_update_are_atomic(
    tmp_path: Path,
) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'publication.db'}")
    Base.metadata.create_all(engine)
    settings = Settings(storage_root=tmp_path / "storage")
    packet, snapshot_files = _augmented_packet()
    judgment = _judgment(packet)
    model_results = _model_results()
    card = _build_card(packet, judgment, model_results)
    artifacts = _artifacts(packet, judgment, model_results, card)

    with Session(engine, autoflush=False) as session:
        instrument = Instrument(id=101, name="示例银行")
        session.add(instrument)
        session.flush()
        card_path = tmp_path / "card.json"
        card_path.write_text(json.dumps(card, ensure_ascii=False), encoding="utf-8")
        report = import_valuation_card(session, card_path)
        assert report.status == "published"

        run = publish_valuation_run(
            session,
            storage_root=settings.storage_root,
            report=report,
            run_id=RUN_ID,
            artifacts=artifacts,
            snapshot_files=snapshot_files,
            created_at=datetime(2026, 11, 28, 1, 35, tzinfo=UTC),
        )
        assert report.valuation_run_id == run.id
        assert report.status == "published"
        assert run.status == "published"
        assert session.query(RankingEntry).count() > 0
        verification = verify_publication_bundle(
            settings.storage_root / run.bundle_path,
            expected_sha256=run.bundle_sha256,
        )
        assert verification.artifacts["card"] == card

        card_file = verification.path / "card.json"
        card_file.write_bytes(card_file.read_bytes() + b" ")
        with pytest.raises(PublicationError):
            verify_publication_bundle(
                verification.path,
                expected_sha256=run.bundle_sha256,
            )


def test_bundle_rejects_path_traversal_and_tampering(tmp_path: Path) -> None:
    packet, snapshot_files = _augmented_packet()
    judgment = _judgment(packet)
    model_results = _model_results()
    card = _build_card(packet, judgment, model_results)
    artifacts = _artifacts(packet, judgment, model_results, card)
    publication = publish_publication_bundle(
        output_root=tmp_path / "runs",
        run_id=RUN_ID,
        instrument_id=101,
        analysis_date="2026-11-28",
        created_at=CREATED_AT,
        artifacts=artifacts,
        snapshot_files=snapshot_files,
    )
    manifest_path = publication.path / BUNDLE_FILENAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"]["card"]["path"] = "../escape.json"
    manifest["bundle_sha256"] = bundle_hash(manifest)
    manifest_path.write_bytes(canonical_json_bytes(manifest))

    with pytest.raises(PublicationError):
        verify_publication_bundle(publication.path)


def test_historical_bundle_verifies_integrity_without_current_contracts(
    tmp_path: Path,
) -> None:
    packet, snapshot_files = _augmented_packet()
    judgment = _judgment(packet)
    model_results = _model_results()
    card = _build_card(packet, judgment, model_results)
    artifacts = _artifacts(packet, judgment, model_results, card)
    publication = publish_publication_bundle(
        output_root=tmp_path / "runs",
        run_id=RUN_ID,
        instrument_id=101,
        analysis_date="2026-11-28",
        created_at=CREATED_AT,
        artifacts=artifacts,
        snapshot_files=snapshot_files,
    )

    judgment = json.loads(
        (publication.path / "llm_judgment.json").read_text(encoding="utf-8")
    )
    judgment["quality_judgment"]["gate_pass"] = True
    (publication.path / "llm_judgment.json").write_bytes(
        canonical_json_bytes(judgment)
    )
    card = json.loads(
        (publication.path / "card.json").read_text(encoding="utf-8")
    )
    card.pop("assessment_status", None)
    (publication.path / "card.json").write_bytes(canonical_json_bytes(card))

    manifest_path = publication.path / BUNDLE_FILENAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for key, filename in (
        ("llm_judgment", "llm_judgment.json"),
        ("card", "card.json"),
    ):
        content = (publication.path / filename).read_bytes()
        manifest["files"][key] = {
            "path": filename,
            "bytes": len(content),
            "sha256": "sha256:" + hashlib.sha256(content).hexdigest(),
        }
    manifest["bundle_sha256"] = bundle_hash(manifest)
    manifest_path.write_bytes(canonical_json_bytes(manifest))

    with pytest.raises(PublicationError, match="gate_pass"):
        verify_publication_bundle(publication.path)
    verification = verify_publication_bundle(
        publication.path,
        validate_current_contracts=False,
    )
    assert verification.artifacts["llm_judgment"]["quality_judgment"]["gate_pass"]
    assert "assessment_status" not in verification.artifacts["card"]


def test_bundle_rejects_missing_files_and_incomplete_snapshot_manifest(
    tmp_path: Path,
) -> None:
    packet, snapshot_files = _augmented_packet()
    judgment = _judgment(packet)
    model_results = _model_results()
    card = _build_card(packet, judgment, model_results)
    artifacts = _artifacts(packet, judgment, model_results, card)
    publication = publish_publication_bundle(
        output_root=tmp_path / "runs",
        run_id=RUN_ID,
        instrument_id=101,
        analysis_date="2026-11-28",
        created_at=CREATED_AT,
        artifacts=artifacts,
        snapshot_files=snapshot_files,
    )

    card_path = publication.path / "card.json"
    card_bytes = card_path.read_bytes()
    card_path.unlink()
    with pytest.raises(PublicationError, match="missing"):
        verify_publication_bundle(publication.path)
    card_path.write_bytes(card_bytes)

    snapshot_manifest_path = publication.path / "source_snapshot_manifest.json"
    snapshot_manifest = json.loads(snapshot_manifest_path.read_text(encoding="utf-8"))
    snapshot_manifest["snapshots"] = snapshot_manifest["snapshots"][:1]
    snapshot_manifest_path.write_bytes(canonical_json_bytes(snapshot_manifest))
    manifest_path = publication.path / BUNDLE_FILENAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    content = snapshot_manifest_path.read_bytes()
    manifest["files"]["source_snapshot_manifest"] = {
        "path": "source_snapshot_manifest.json",
        "bytes": len(content),
        "sha256": "sha256:" + hashlib.sha256(content).hexdigest(),
    }
    manifest["bundle_sha256"] = bundle_hash(manifest)
    manifest_path.write_bytes(canonical_json_bytes(manifest))
    with pytest.raises(PublicationError, match="snapshot"):
        verify_publication_bundle(publication.path)


def test_database_failure_marks_published_directory_as_orphan(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'orphan.db'}")
    Base.metadata.create_all(engine)
    settings = Settings(storage_root=tmp_path / "storage")
    packet, snapshot_files = _augmented_packet()
    judgment = _judgment(packet)
    model_results = _model_results()
    card = _build_card(packet, judgment, model_results)
    artifacts = _artifacts(packet, judgment, model_results, card)

    def fail_attach(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("simulated database failure")

    monkeypatch.setattr(
        "app.services.valuation_runs._attach_publication",
        fail_attach,
    )
    with Session(engine, autoflush=False) as session:
        session.add(Instrument(id=101, name="示例银行"))
        session.flush()
        card_path = tmp_path / "orphan-card.json"
        card_path.write_text(json.dumps(card, ensure_ascii=False), encoding="utf-8")
        report = import_valuation_card(session, card_path)
        session.commit()
        with pytest.raises(RuntimeError, match="database failure"):
            publish_valuation_run(
                session,
                storage_root=settings.storage_root,
                report=report,
                run_id=RUN_ID,
                artifacts=artifacts,
                snapshot_files=snapshot_files,
                created_at=datetime(2026, 11, 28, 1, 35, tzinfo=UTC),
            )
    assert list((settings.storage_root / "runs").glob("*/.orphan"))


def test_invalid_publication_bundle_does_not_change_rankings(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'invalid-bundle.db'}")
    Base.metadata.create_all(engine)
    settings = Settings(storage_root=tmp_path / "storage")
    packet, snapshot_files = _augmented_packet()
    judgment = _judgment(packet)
    model_results = _model_results()
    card = _build_card(packet, judgment, model_results)
    artifacts = _artifacts(packet, judgment, model_results, card)

    with Session(engine, autoflush=False) as session:
        session.add(Instrument(id=101, name="示例银行"))
        session.flush()
        card_path = tmp_path / "invalid-bundle-card.json"
        card_path.write_text(json.dumps(card, ensure_ascii=False), encoding="utf-8")
        report = import_valuation_card(session, card_path)
        artifacts["calculation_trace"] = {
            **artifacts["calculation_trace"],
            "run_id": "run:tampered",
        }
        with pytest.raises(PublicationError):
            publish_valuation_run(
                session,
                storage_root=settings.storage_root,
                report=report,
                run_id=RUN_ID,
                artifacts=artifacts,
                snapshot_files=snapshot_files,
                created_at=datetime(2026, 11, 28, 1, 35, tzinfo=UTC),
            )
        assert session.query(ValuationRun).count() == 0
        assert session.query(RankingEntry).count() == 0


def test_blocked_run_cannot_be_published(
    tmp_path: Path,
) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'blocked.db'}")
    Base.metadata.create_all(engine)
    settings = Settings(storage_root=tmp_path / "storage")
    packet, snapshot_files = _augmented_packet()
    judgment = _judgment(packet)
    model_results = _model_results()
    card = _build_card(packet, judgment, model_results)
    artifacts = _artifacts(packet, judgment, model_results, card)
    artifacts["run_manifest"] = {
        **artifacts["run_manifest"],
        "status": "blocked",
        "stage": "card_assembly",
        "blocking_error": {
            "error_code": "missing_model_result",
            "retryable": False,
            "message": "required model result is missing",
        },
    }

    with Session(engine, autoflush=False) as session:
        session.add(Instrument(id=101, name="示例银行"))
        session.flush()
        card_path = tmp_path / "blocked-card.json"
        card_path.write_text(json.dumps(card, ensure_ascii=False), encoding="utf-8")
        report = import_valuation_card(session, card_path)
        session.commit()
        with pytest.raises(ValueError, match="published status"):
            publish_valuation_run(
                session,
                storage_root=settings.storage_root,
                report=report,
                run_id=RUN_ID,
                artifacts=artifacts,
                snapshot_files=snapshot_files,
                created_at=datetime(2026, 11, 28, 1, 35, tzinfo=UTC),
            )


def _artifacts(
    packet: dict[str, Any],
    judgment: dict[str, Any],
    model_results: list[dict[str, Any]],
    card: dict[str, Any],
    *,
    run_id: str = RUN_ID,
) -> dict[str, Any]:
    collection = copy.deepcopy(load_fixture("collection_accepted_fallback"))
    collection["run_id"] = run_id
    collection["as_of"] = "2026-11-28"
    collection["accepted_fact_ids"] = [
        fact["fact_id"] for fact in packet["facts"]
    ]
    collection["snapshot_ids"] = [
        snapshot["snapshot_id"] for snapshot in packet["source_snapshots"]
    ]
    from app.data.packet.builder import sha256_without, summarize_packet

    collection["collection_result_sha256"] = sha256_without(
        collection,
        "collection_result_sha256",
    )
    summary = summarize_packet(packet)
    trace = build_calculation_trace(
        run_id=run_id,
        model_results=model_results,
        registry_version=REGISTRY_VERSION,
    )
    run_manifest = copy.deepcopy(load_fixture("run_manifest_accepted"))
    run_manifest.update(
        {
            "run_id": run_id,
            "instrument_id": 101,
            "analysis_date": "2026-11-28",
            "as_of": "2026-11-28",
            "status": "published",
            "stage": "published",
            "collection_result_sha256": collection["collection_result_sha256"],
            "packet_sha256": packet["packet_sha256"],
            "bundle_sha256": None,
            "registry_version": REGISTRY_VERSION,
            "blocking_error": None,
        }
    )
    validation_report = build_card_validation_report(
        run_id=run_id,
        card=card,
        packet=packet,
        judgment=judgment,
        model_results=model_results,
    )
    assembly_input = build_card_assembly_input(
        market_sources=_source_refs(),
        macro_refs={
            "rf_cny": "fact:rf-cny",
            "rf_usd": "fact:rf-usd",
            "usd_cny": "fact:fx-usd-cny",
            "hkd_cny": "fact:fx-hkd-cny",
            "as_of": "fact:rf-cny",
        },
        generated_at=card["generated_at"],
    )
    return {
        "run_manifest": run_manifest,
        "collection_result": collection,
        "source_attempts": [],
        "valuation_packet": packet,
        "valuation_packet_summary": summary,
        "change_set_pre_model": load_fixture("change_set_pre_model"),
        "change_set": load_fixture("change_set_final"),
        "context_manifest": load_fixture("context_manifest"),
        "assembly_input": assembly_input,
        "llm_judgment": judgment,
        "llm_usage": {
            "schema_version": "1.0",
            "run_id": run_id,
            "calls": [
                {
                    "call_type": "judgment",
                    "model_name": "deepseek-flash",
                    "model_version": "test",
                    "prompt_sha256": "sha256:test-prompt",
                    "input_tokens": 120,
                    "cached_input_tokens": 20,
                    "output_tokens": 30,
                    "affected_sections": ["quality", "valuation"],
                }
            ],
        },
        "model_results": model_results,
        "calculation_trace": trace,
        "card": card,
        "validation_report": validation_report,
    }


def _publish_fixture_bundle(
    tmp_path: Path,
    *,
    run_id: str = RUN_ID,
    current_price: float = 10.5,
    growth: float = 3.0,
    llm_calls: bool = True,
):
    packet, snapshot_files = _augmented_packet()
    packet["run_id"] = run_id
    next(
        fact
        for fact in packet["facts"]
        if fact["fact_id"] == "fact:quote-a"
    )["value"] = current_price
    packet["packet_sha256"] = sha256_json(
        {**packet, "packet_sha256": ""}
    )
    judgment = _judgment(packet)
    next(
        assumption
        for assumption in judgment["assumptions"]
        if assumption["key"] == "long_term_growth"
    )["value"] = growth
    model_results = _model_results(
        current_price=current_price,
        growth=growth,
        run_id=run_id,
    )
    card = _build_card(packet, judgment, model_results)
    artifacts = _artifacts(
        packet,
        judgment,
        model_results,
        card,
        run_id=run_id,
    )
    if not llm_calls:
        artifacts["llm_usage"]["calls"] = []
        artifacts["change_set"] = _price_only_change_set(packet)
    publication = publish_publication_bundle(
        output_root=tmp_path / "runs",
        run_id=run_id,
        instrument_id=101,
        analysis_date="2026-11-28",
        created_at=CREATED_AT,
        artifacts=artifacts,
        snapshot_files=snapshot_files,
    )
    return publication, artifacts


def _price_only_change_set(packet: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "phase": "final",
        "base_bundle_sha256": "sha256:previous",
        "current_packet_sha256": packet["packet_sha256"],
        "changes": [
            {
                "change_type": "price_changed",
                "node_refs": ["fact:quote-a"],
                "affected_metrics": ["current_price", "safety_margin"],
                "affected_models": ["safety_margin", "position_price_ladder"],
                "affected_sections": ["dashboard-a", "valuation-a"],
                "materiality": "low",
                "requires_judgment_llm": False,
                "requires_narrative_refresh": False,
                "reason": "仅现价变化，结论未跨档",
            }
        ],
        "affected_sections": ["dashboard-a", "valuation-a"],
        "requires_judgment_llm": False,
        "requires_narrative_refresh": False,
    }


def test_trace_verification_replay_and_context_budget(tmp_path: Path) -> None:
    publication, artifacts = _publish_fixture_bundle(tmp_path)
    report = verify_trace(publication.path)
    assert report["status"] == "passed"
    assert report["model_cache_keys"]["pb_roe"].startswith("sha256:")

    replay = replay_publication(publication.path, output_dir=tmp_path / "replay")
    assert replay.card == artifacts["card"]
    assert replay.trace == artifacts["calculation_trace"]
    assert replay.source_hashes["card"] == sha256_json(artifacts["card"])
    assert (tmp_path / "replay" / "card.json").is_file()

    budget = read_context_budget(publication.path)
    assert budget["usage"] == {
        "available": True,
        "calls": 1,
        "input_tokens": 120,
        "cached_input_tokens": 20,
        "output_tokens": 30,
    }


def test_valuation_cli_verify_trace_and_replay(tmp_path: Path) -> None:
    publication, _ = _publish_fixture_bundle(tmp_path)
    environment = {
        **os.environ,
        "PYTHONPATH": str(ROOT / "apps" / "api"),
    }
    verified = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.cli",
            "valuation",
            "verify-trace",
            "--bundle",
            str(publication.path),
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert verified.returncode == 0, verified.stderr
    assert json.loads(verified.stdout)["status"] == "passed"

    replay_dir = tmp_path / "cli-replay"
    replayed = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.cli",
            "valuation",
            "replay",
            "--bundle",
            str(publication.path),
            "--out",
            str(replay_dir),
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert replayed.returncode == 0, replayed.stderr
    assert json.loads(replayed.stdout)["status"] == "passed"
    assert (replay_dir / "card.json").is_file()


def test_trace_verification_detects_model_input_tampering(tmp_path: Path) -> None:
    publication, _ = _publish_fixture_bundle(tmp_path)
    model_results_path = publication.path / "model_results.json"
    model_results = json.loads(model_results_path.read_text(encoding="utf-8"))
    model_results[0]["input_values"]["roe"] = 13.0
    model_results_path.write_bytes(canonical_json_bytes(model_results))

    manifest_path = publication.path / BUNDLE_FILENAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    content = model_results_path.read_bytes()
    manifest["files"]["model_results"] = {
        "path": "model_results.json",
        "bytes": len(content),
        "sha256": "sha256:" + hashlib.sha256(content).hexdigest(),
    }
    manifest["bundle_sha256"] = bundle_hash(manifest)
    manifest_path.write_bytes(canonical_json_bytes(manifest))

    report = verify_trace(publication.path)
    assert report["status"] == "failed"
    assert any(
        failure["code"] == "model:pb_roe:input_hash"
        for failure in report["failures"]
    )


def test_model_cache_only_recomputes_affected_model() -> None:
    jobs = [
        (
            PB_ROE_DEFINITION,
            _model_inputs(
                {
                    "roe": 12.0,
                    "growth": 3.0,
                    "required_return": 11.5,
                    "book_value_per_share": 24.5555555556,
                }
            ),
        ),
        (
            SAFETY_MARGIN_DEFINITION,
            _model_inputs({"fair_value": 26.0, "current_price": 10.5}),
        ),
    ]
    cache: dict[str, dict[str, Any]] = {}
    _, _, first = execute_models_cached(
        run_id="run:cache-1",
        jobs=jobs,
        registry_version=REGISTRY_VERSION,
        cache=cache,
    )
    assert first.computed == ("pb_roe", "safety_margin")

    changed_jobs = [
        (
            PB_ROE_DEFINITION,
            _model_inputs(
                {
                    "roe": 12.0,
                    "growth": 3.2,
                    "required_return": 11.5,
                    "book_value_per_share": 24.5555555556,
                }
            ),
        ),
        jobs[1],
    ]
    results, _, second = execute_models_cached(
        run_id="run:cache-2",
        jobs=changed_jobs,
        registry_version=REGISTRY_VERSION,
        cache=cache,
    )
    assert second.computed == ("pb_roe",)
    assert second.reused == ("safety_margin",)
    assert {result["run_id"] for result in results} == {"run:cache-2"}


def test_run_diff_lists_fact_assumption_model_and_text_changes(
    tmp_path: Path,
) -> None:
    previous, _ = _publish_fixture_bundle(tmp_path)
    current, _ = _publish_fixture_bundle(
        tmp_path,
        run_id="run:financial-next",
        current_price=10.0,
        growth=3.2,
    )
    report = diff_publication_bundles(previous.path, current.path)
    assert report["summary"]["facts"] >= 1
    assert report["summary"]["assumptions"] >= 1
    assert report["summary"]["model_outputs"] >= 1
    assert report["summary"]["card_text"] >= 1
    assert any(item["id"] == "fact:quote-a" for item in report["facts"])
    assert any(
        item["id"] == "long_term_growth"
        for item in report["assumptions"]
    )
    assert any(
        item["section"] == "dashboard:A"
        for item in report["card_text"]
    )
    assert report["section_lineage"]["invalidated"]


def test_price_only_run_diff_proves_zero_llm_calls(tmp_path: Path) -> None:
    previous, _ = _publish_fixture_bundle(tmp_path)
    current, _ = _publish_fixture_bundle(
        tmp_path,
        run_id="run:financial-price-only",
        current_price=10.0,
        llm_calls=False,
    )
    report = diff_publication_bundles(previous.path, current.path)
    assert report["llm_usage"]["to"]["calls"] == 0
    assert report["llm_usage"]["price_only_zero_llm_calls"] is True


def test_blocked_diagnosis_exposes_attempt_and_snapshot_chains(
    tmp_path: Path,
) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'blocked-diagnosis.db'}")
    Base.metadata.create_all(engine)
    storage = tmp_path / "storage"
    run_dir = storage / "runs" / "blocked"
    run_dir.mkdir(parents=True)
    collection = copy.deepcopy(load_fixture("collection_blocked_parse_failures"))
    collection["run_id"] = "run:blocked-diagnosis"
    collection["blocking_errors"][0]["attempt_ids"] = ["attempt:1"]
    collection["blocking_errors"][0]["snapshot_ids"] = ["snap:1"]
    collection["blocking_errors"][1]["attempt_ids"] = ["attempt:1"]
    collection["blocking_errors"][1]["snapshot_ids"] = ["snap:1"]
    collection["blocking_errors"][2]["attempt_ids"] = ["attempt:1"]
    collection["blocking_errors"][2]["snapshot_ids"] = ["snap:1"]
    (run_dir / "collection_result.json").write_bytes(
        canonical_json_bytes(collection)
    )
    (run_dir / "validation_report.json").write_bytes(
        canonical_json_bytes(load_fixture("validation_report_failed"))
    )

    with Session(engine, autoflush=False) as session:
        session.add(Instrument(id=101, name="示例银行"))
        session.add(
            SourceSnapshot(
                id=1,
                instrument_id=101,
                provider="tencent",
                adapter_id="quote",
                adapter_version="1.0.0",
                retrieved_at=datetime(2026, 11, 28, 1, 30),
                observed_at=date(2026, 11, 27),
                available_at=date(2026, 11, 27),
                available_at_basis="fetched_at",
                content_type="application/json",
                content_encoding="utf-8",
                content_bytes=10,
                content_complete=True,
                content_sha256="a" * 64,
                storage_path="source_snapshots/a.json",
                validation_passed=False,
                parser_version="quote.1.0.0",
            )
        )
        session.flush()
        session.add(
            SourceFetchAttempt(
                run_id="run:blocked-diagnosis",
                instrument_id=101,
                metric_group="quote",
                market="A",
                provider="tencent",
                adapter_id="quote",
                adapter_version="1.0.0",
                request_fingerprint="b" * 64,
                request_json={},
                attempt_number=1,
                started_at=datetime(2026, 11, 28, 1, 30),
                finished_at=datetime(2026, 11, 28, 1, 30, 1),
                http_status=200,
                outcome="failed",
                error_code="empty_response",
                error_message="HTTP 200 但响应为空",
                retryable=True,
                snapshot_id=1,
            )
        )
        session.add(
            ValuationRun(
                run_id="run:blocked-diagnosis",
                instrument_id=101,
                analysis_date=date(2026, 11, 28),
                as_of=date(2026, 11, 28),
                status="blocked",
                stage="collecting",
                registry_version=REGISTRY_VERSION,
                collection_result_path="runs/blocked/collection_result.json",
                blocked_stage="collect",
                blocking_error_code="empty_response",
                blocking_errors_json=[],
                retryable=True,
                error="HTTP 200 但响应为空",
            )
        )
        session.commit()
        report = explain_blocked_run(
            session,
            run_id="run:blocked-diagnosis",
            storage_root=storage,
        )

    assert report["replayable"] is False
    assert report["error_code"] == "empty_response"
    assert report["attempt_chain"][0]["attempt_id"] == "attempt:1"
    assert report["snapshot_chain"][0]["exists"] is True
    assert report["repair_suggestions"]


def test_run_detail_service_and_api_expose_filtered_lineage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'run-detail.db'}")
    Base.metadata.create_all(engine)
    settings = Settings(storage_root=tmp_path / "storage")
    packet, snapshot_files = _augmented_packet()
    judgment = _judgment(packet)
    model_results = _model_results()
    card = _build_card(packet, judgment, model_results)
    artifacts = _artifacts(packet, judgment, model_results, card)
    with Session(engine, autoflush=False) as session:
        session.add(Instrument(id=101, name="示例银行"))
        session.flush()
        card_path = tmp_path / "detail-card.json"
        card_path.write_text(json.dumps(card, ensure_ascii=False), encoding="utf-8")
        report = import_valuation_card(session, card_path)
        session.commit()
        publish_valuation_run(
            session,
            storage_root=settings.storage_root,
            report=report,
            run_id=RUN_ID,
            artifacts=artifacts,
            snapshot_files=snapshot_files,
            created_at=datetime(2026, 11, 28, 1, 35, tzinfo=UTC),
        )
        detail = get_valuation_run_detail(
            session,
            run_id=RUN_ID,
            storage_root=settings.storage_root,
            fact_filter="book-value",
            model_filter="pb_roe",
        )
        assert detail["replayable"] is True
        assert [fact["fact_id"] for fact in detail["facts"]] == ["fact:book-value"]
        assert [model["model_id"] for model in detail["model_results"]] == ["pb_roe"]
        assert detail["formula_cards"][0]["formula_version"] == "1.2.0"
        assert detail["formula_cards"][0]["latex"]

    def override_db():
        with Session(engine) as probe:
            yield probe

    fastapi_app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr(
        "app.api.v1.router.get_settings",
        lambda: settings,
    )
    try:
        client = TestClient(fastapi_app)
        response = client.get(
            f"/api/v1/valuation-runs/{RUN_ID}",
            params={"metric_id": "roe-normalized"},
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["run_id"] == RUN_ID
        assert [item["metric_id"] for item in payload["metrics"]] == [
            "metric:roe-normalized"
        ]
    finally:
        fastapi_app.dependency_overrides.clear()


class FakeDeepSeekChatExecutor:
    model = "deepseek-flash"

    def __init__(self) -> None:
        self.messages: list[dict[str, str]] = []

    def stream_chat(self, *, messages, deep_thinking=False, web_search=False):
        self.messages = list(messages)
        yield DeepSeekChatChunk(reasoning=True)
        if "改问长期增长假设" in messages[-1]["content"]:
            yield DeepSeekChatChunk(content="长期增长假设来自成熟银行基线。")
        else:
            yield DeepSeekChatChunk(content="合理价格由 PB-ROE 公式计算。")
            yield DeepSeekChatChunk(content="输入来自每股净资产和长期增长假设。")
        yield DeepSeekChatChunk(
            usage=TokenUsage(
                input_tokens=300,
                cached_input_tokens=100,
                output_tokens=28,
            ),
            finish_reason="stop",
        )


def test_ask_ai_binds_conversation_messages_and_context_to_instrument_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'ask-ai.db'}")
    Base.metadata.create_all(engine)
    settings = Settings(storage_root=tmp_path / "storage")
    packet, snapshot_files = _augmented_packet()
    judgment = _judgment(packet)
    model_results = _model_results()
    card = _build_card(packet, judgment, model_results)
    artifacts = _artifacts(packet, judgment, model_results, card)
    with Session(engine, autoflush=False) as session:
        session.add(Instrument(id=101, name="示例银行"))
        session.flush()
        card_path = tmp_path / "ask-card.json"
        card_path.write_text(json.dumps(card, ensure_ascii=False), encoding="utf-8")
        report = import_valuation_card(session, card_path)
        session.commit()
        run = publish_valuation_run(
            session,
            storage_root=settings.storage_root,
            report=report,
            run_id=RUN_ID,
            artifacts=artifacts,
            snapshot_files=snapshot_files,
            created_at=datetime(2026, 11, 28, 1, 35, tzinfo=UTC),
        )
        assert run.status == "published"

    def override_db():
        with Session(engine) as probe:
            yield probe

    chat_executor = FakeDeepSeekChatExecutor()
    fastapi_app.dependency_overrides[get_db] = override_db
    fastapi_app.dependency_overrides[get_chat_executor] = lambda: chat_executor
    monkeypatch.setattr(
        "app.api.v1.router.get_settings",
        lambda: settings,
    )
    try:
        client = TestClient(fastapi_app)
        created = client.post(
            "/api/v1/instruments/101/ask-ai/conversations",
            json={
                "title": "合理价格解释",
                "valuation_run_id": RUN_ID,
            },
        )
        assert created.status_code == 201
        conversation = created.json()
        conversation_id = conversation["id"]

        asked = client.post(
            f"/api/v1/instruments/101/ask-ai/conversations/{conversation_id}/messages",
            json={
                "question": "这个合理价格怎么来的？",
                "valuation_run_id": RUN_ID,
                "selected_refs": [
                    "node:pb_roe.fair_price_mid",
                    "fact:book-value",
                ],
                "mode_hint": "result_trace",
            },
        )
        assert asked.status_code == 200
        detail = asked.json()
        assert [message["role"] for message in detail["messages"]] == [
            "user",
            "assistant",
        ]
        assert detail["messages"][1]["context_manifest_sha256"].startswith("sha256:")
        assert "PB-ROE" in detail["messages"][1]["content_blocks"][0]["text"]
        context_dirs = list((settings.storage_root / "explain_runs").iterdir())
        assert len(context_dirs) == 1

        with Session(engine) as probe:
            newer_run = ValuationRun(
                run_id="run:financial-newer",
                instrument_id=101,
                analysis_date=date(2026, 11, 29),
                as_of=date(2026, 11, 29),
                status="published",
                stage="published",
                registry_version=REGISTRY_VERSION,
            )
            probe.add(newer_run)
            probe.flush()
            probe.add(
                ValuationReport(
                    instrument_id=101,
                    valuation_run_id=newer_run.id,
                    analysis_date=date(2026, 11, 29),
                    revision=1,
                    schema_version="1.2",
                    source="pipeline",
                    raw_card={},
                    detail_json={},
                    card_sha256="c" * 64,
                    status="published",
                )
            )
            probe.commit()
        conversations = client.get(
            "/api/v1/instruments/101/ask-ai/conversations"
        ).json()
        assert conversations[0]["version_outdated"] is True
        assert conversations[0]["latest_published_run_id"] == "run:financial-newer"
        assert conversations[0]["latest_run_id"] == RUN_ID

        with Session(engine) as probe:
            probe.add(Instrument(id=102, name="另一家公司"))
            probe.commit()
        cross_instrument = client.get(
            f"/api/v1/instruments/102/ask-ai/conversations/{conversation_id}"
        )
        assert cross_instrument.status_code == 404

        deleted = client.delete(
            f"/api/v1/instruments/101/ask-ai/conversations/{conversation_id}"
        )
        assert deleted.status_code == 200
        assert deleted.json()["status"] == "deleted"
        assert client.get(
            "/api/v1/instruments/101/ask-ai/conversations"
        ).json() == []
    finally:
        fastapi_app.dependency_overrides.clear()


def test_ask_ai_streams_direct_deepseek_chat_with_frozen_context(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'ask-deepseek.db'}")
    Base.metadata.create_all(engine)
    settings = Settings(_env_file=None, storage_root=tmp_path / "storage")
    packet, snapshot_files = _augmented_packet()
    judgment = _judgment(packet)
    model_results = _model_results()
    card = _build_card(packet, judgment, model_results)
    artifacts = _artifacts(packet, judgment, model_results, card)
    with Session(engine, autoflush=False) as session:
        session.add(Instrument(id=101, name="示例银行"))
        session.flush()
        card_path = tmp_path / "ask-deepseek-card.json"
        card_path.write_text(json.dumps(card, ensure_ascii=False), encoding="utf-8")
        report = import_valuation_card(session, card_path)
        session.commit()
        publish_valuation_run(
            session,
            storage_root=settings.storage_root,
            report=report,
            run_id=RUN_ID,
            artifacts=artifacts,
            snapshot_files=snapshot_files,
            created_at=datetime(2026, 11, 28, 1, 35, tzinfo=UTC),
        )

    def override_db():
        with Session(engine) as probe:
            yield probe

    chat_executor = FakeDeepSeekChatExecutor()
    fastapi_app.dependency_overrides[get_db] = override_db
    fastapi_app.dependency_overrides[get_chat_executor] = lambda: chat_executor
    monkeypatch.setattr(
        "app.api.v1.router.get_settings",
        lambda: settings,
    )
    try:
        client = TestClient(fastapi_app)
        created = client.post(
            "/api/v1/instruments/101/ask-ai/conversations",
            json={"title": "API 直连", "valuation_run_id": RUN_ID},
        )
        conversation_id = created.json()["id"]
        with client.stream(
            "POST",
            f"/api/v1/instruments/101/ask-ai/conversations/{conversation_id}/messages/stream",
            json={
                "question": "合理价格怎么来的？",
                "valuation_run_id": RUN_ID,
                "selected_refs": ["node:pb_roe.fair_price_mid", "fact:book-value"],
            },
        ) as response:
            body = response.read().decode()
        assert response.status_code == 200
        assert "event: delta" in body
        assert "合理价格由 PB-ROE 公式计算。" in body
        assert "event: done" in body

        system_prompt = chat_executor.messages[0]["content"]
        assert "formula_definitions" in system_prompt
        assert "long_term_growth" in system_prompt
        assert "book_value_per_share" in system_prompt

        detail = client.get(
            f"/api/v1/instruments/101/ask-ai/conversations/{conversation_id}"
        ).json()
        assistant = detail["messages"][-1]
        assert assistant["status"] == "completed"
        assert assistant["model_name"] == "deepseek-flash"
        assert assistant["input_tokens"] == 300
        assert "PB-ROE" in assistant["content_blocks"][0]["text"]

        old_user_id = detail["messages"][0]["id"]
        with client.stream(
            "POST",
            f"/api/v1/instruments/101/ask-ai/conversations/{conversation_id}/messages/stream",
            json={
                "question": "改问长期增长假设。",
                "valuation_run_id": RUN_ID,
                "retry_from_message_id": old_user_id,
            },
        ) as response:
            retried_body = response.read().decode()
        assert response.status_code == 200
        assert "event: done" in retried_body
        retried = client.get(
            f"/api/v1/instruments/101/ask-ai/conversations/{conversation_id}"
        ).json()
        assert len(retried["messages"]) == 2
        assert retried["messages"][0]["content_blocks"][0]["text"] == (
            "改问长期增长假设。"
        )
        assert all(
            "合理价格由 PB-ROE 公式计算。" not in block["text"]
            for message in retried["messages"]
            for block in message["content_blocks"]
        )
        assert retried["messages"][-1]["content_blocks"][0]["text"] == (
            "长期增长假设来自成熟银行基线。"
        )
    finally:
        fastapi_app.dependency_overrides.clear()


def test_ask_ai_requires_deepseek_token(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'ask-no-token.db'}")
    Base.metadata.create_all(engine)
    settings = Settings(
        _env_file=None,
        storage_root=tmp_path / "storage",
        deepseek_api_key=None,
    )
    packet, snapshot_files = _augmented_packet()
    judgment = _judgment(packet)
    model_results = _model_results()
    card = _build_card(packet, judgment, model_results)
    artifacts = _artifacts(packet, judgment, model_results, card)
    with Session(engine, autoflush=False) as session:
        session.add(Instrument(id=101, name="示例银行"))
        session.flush()
        card_path = tmp_path / "ask-no-token-card.json"
        card_path.write_text(json.dumps(card, ensure_ascii=False), encoding="utf-8")
        report = import_valuation_card(session, card_path)
        session.commit()
        publish_valuation_run(
            session,
            storage_root=settings.storage_root,
            report=report,
            run_id=RUN_ID,
            artifacts=artifacts,
            snapshot_files=snapshot_files,
            created_at=datetime(2026, 11, 28, 1, 35, tzinfo=UTC),
        )

    def override_db():
        with Session(engine) as probe:
            yield probe

    fastapi_app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr(
        "app.api.v1.router.get_settings",
        lambda: settings,
    )
    try:
        client = TestClient(fastapi_app)
        created = client.post(
            "/api/v1/instruments/101/ask-ai/conversations",
            json={"title": "无 Token", "valuation_run_id": RUN_ID},
        )
        conversation_id = created.json()["id"]
        response = client.post(
            f"/api/v1/instruments/101/ask-ai/conversations/{conversation_id}/messages",
            json={
                "question": "合理价格怎么来的？",
                "valuation_run_id": RUN_ID,
            },
        )
        assert response.status_code == 503
        assert "DeepSeek API Token" in response.text
    finally:
        fastapi_app.dependency_overrides.clear()
