from __future__ import annotations

import copy
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.base import Base
from app.llm.judgment import JudgmentCarryForwardError, carry_forward_judgment
from app.models import Instrument
from app.services.importer import import_candidate_card
from app.services.reviews import approve_review, reject_review
from app.services.valuation_runs import publish_candidate_run
from app.valuation.card_builder import (
    CardAssemblyBlocked,
    assemble_card,
    build_card_validation_report,
)
from app.valuation.contracts import ModelInputs
from app.valuation.engine import (
    build_calculation_trace,
    run_model,
    sha256_json,
)
from app.valuation.models.common import (
    EXPECTED_RETURN_DEFINITION,
    POSITION_TRANCHES_DEFINITION,
    SAFETY_MARGIN_DEFINITION,
)
from app.valuation.models.financial import PB_ROE_DEFINITION
from app.valuation.publication import (
    BUNDLE_FILENAME,
    PublicationError,
    bundle_hash,
    canonical_json_bytes,
    publish_publication_bundle,
    verify_publication_bundle,
)

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "apps" / "api" / "tests" / "fixtures" / "valuation"
RUN_ID = "run:financial-demo"
CREATED_AT = "2026-11-28T09:35:00+08:00"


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


def _add_model_node(
    result: dict[str, Any],
    node_id: str,
    output: float,
) -> None:
    result["outputs"][node_id.rsplit(".", 1)[-1]] = output
    result["nodes"].append(
        {
            "node_id": node_id,
            "kind": "result",
            "formula_id": None,
            "inputs": {
                "source": "fact:quote-a",
            },
            "output": output,
            "output_hash": sha256_json(
                {
                    "node_id": node_id,
                    "formula_id": None,
                    "inputs": {"source": "fact:quote-a"},
                    "output": output,
                }
            ),
        }
    )


def _model_results() -> list[dict[str, Any]]:
    pb_roe = run_model(
        PB_ROE_DEFINITION,
        _model_inputs(
            {
                "roe": 12.0,
                "growth": 3.0,
                "required_return": 9.0,
                "book_value_per_share": 17.3333333333,
            },
            refs={
                "roe": "metric:roe-normalized",
                "growth": "assumption:long_term_growth",
                "required_return": "assumption:required_return",
                "book_value_per_share": "fact:book-value",
            },
        ),
        run_id=RUN_ID,
    )
    _add_model_node(pb_roe, "pb_roe.fair_price_low", 22.0)
    _add_model_node(pb_roe, "pb_roe.fair_price_mid", 26.0)
    _add_model_node(pb_roe, "pb_roe.fair_price_high", 30.0)
    _add_model_node(pb_roe, "pb_roe.tranche_price_valuation", 10.5)
    _add_model_node(pb_roe, "pb_roe.tranche_price_evidence", 20.0)
    _add_model_node(pb_roe, "pb_roe.tranche_price_stabilization", 18.0)
    _add_model_node(pb_roe, "pb_roe.tranche_price_catalyst", 16.0)
    _add_model_node(pb_roe, "pb_roe.max_drawdown_pct", -25.0)
    safety = run_model(
        SAFETY_MARGIN_DEFINITION,
        _model_inputs(
            {"fair_value": 26.0, "current_price": 10.5},
            refs={
                "fair_value": "model:pb_roe.outputs.fair_price_mid",
                "current_price": "fact:quote-a",
            },
        ),
        run_id=RUN_ID,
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
                "valuation": "model:pb_roe.outputs.fair_price_mid",
            },
        ),
        run_id=RUN_ID,
    )
    position = run_model(
        POSITION_TRANCHES_DEFINITION,
        _model_inputs({}),
        run_id=RUN_ID,
    )
    return [pb_roe, safety, expected, position]


def _source_refs() -> list[dict[str, Any]]:
    return [
        {
            "market": "A",
            "code": "600000.SH",
            "currency": "CNY",
            "price_ref": "fact:quote-a",
            "fair_low_ref": "model:pb_roe.outputs.fair_price_low",
            "fair_mid_ref": "model:pb_roe.outputs.fair_price_mid",
            "fair_high_ref": "model:pb_roe.outputs.fair_price_high",
            "pe_ref": "metric:pe",
            "pb_ref": "metric:pb",
            "dividend_yield_after_tax_ref": "metric:dividend-yield",
            "percentile_ref": "metric:valuation-percentile",
            "safety_margin_ref": "model:safety_margin.outputs.safety_margin",
            "downside_ref": "model:pb_roe.outputs.max_drawdown_pct",
            "expected_return_refs": {
                "dividend": "model:expected_return_total.outputs.dividend",
                "growth": "model:expected_return_total.outputs.growth",
                "valuation": "model:expected_return_total.outputs.valuation",
                "fx": "model:expected_return_total.outputs.fx",
                "total": "model:expected_return_total.outputs.expected_return_total",
            },
            "tranche_refs": [
                {
                    "price_ref": "model:pb_roe.outputs.tranche_price_valuation",
                    "allocation_ref": (
                        "model:position_tranches.outputs.tranche_valuation"
                    ),
                },
                {
                    "price_ref": "model:pb_roe.outputs.tranche_price_evidence",
                    "allocation_ref": (
                        "model:position_tranches.outputs.tranche_evidence"
                    ),
                },
                {
                    "price_ref": (
                        "model:pb_roe.outputs.tranche_price_stabilization"
                    ),
                    "allocation_ref": (
                        "model:position_tranches.outputs.tranche_stabilization"
                    ),
                },
                {
                    "price_ref": "model:pb_roe.outputs.tranche_price_catalyst",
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


def test_publication_bundle_verification_and_approval_are_atomic(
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
        report = import_candidate_card(session, card_path)
        session.commit()

        run = publish_candidate_run(
            session,
            storage_root=settings.storage_root,
            report=report,
            run_id=RUN_ID,
            artifacts=artifacts,
            snapshot_files=snapshot_files,
            created_at=datetime(2026, 11, 28, 1, 35, tzinfo=UTC),
        )
        assert report.valuation_run_id == run.id
        assert run.status == "awaiting_review"
        verification = verify_publication_bundle(
            settings.storage_root / run.bundle_path,
            expected_sha256=run.bundle_sha256,
        )
        assert verification.artifacts["card"] == card

        approved = approve_review(
            session,
            report.id,
            storage_root=settings.storage_root,
        )
        assert approved.status == "published"
        assert run.status == "published"

        card_file = verification.path / "card.json"
        card_file.write_bytes(card_file.read_bytes() + b" ")
        report.status = "needs_review"
        session.commit()
        with pytest.raises(PublicationError):
            approve_review(
                session,
                report.id,
                storage_root=settings.storage_root,
            )
        session.refresh(report)
        assert report.status == "needs_review"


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
        report = import_candidate_card(session, card_path)
        session.commit()
        with pytest.raises(RuntimeError, match="database failure"):
            publish_candidate_run(
                session,
                storage_root=settings.storage_root,
                report=report,
                run_id=RUN_ID,
                artifacts=artifacts,
                snapshot_files=snapshot_files,
                created_at=datetime(2026, 11, 28, 1, 35, tzinfo=UTC),
            )
    assert list((settings.storage_root / "runs").glob("*/.orphan"))


def test_rejected_candidate_keeps_its_publication_bundle(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'rejected.db'}")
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
        card_path = tmp_path / "rejected-card.json"
        card_path.write_text(json.dumps(card, ensure_ascii=False), encoding="utf-8")
        report = import_candidate_card(session, card_path)
        session.commit()
        run = publish_candidate_run(
            session,
            storage_root=settings.storage_root,
            report=report,
            run_id=RUN_ID,
            artifacts=artifacts,
            snapshot_files=snapshot_files,
            created_at=datetime(2026, 11, 28, 1, 35, tzinfo=UTC),
        )
        reject_review(session, report.id)
        assert (settings.storage_root / run.bundle_path).is_dir()
        assert verify_publication_bundle(
            settings.storage_root / run.bundle_path,
            expected_sha256=run.bundle_sha256,
        ).bundle_sha256 == run.bundle_sha256


def test_blocked_run_cannot_be_constructed_as_review_candidate(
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
        report = import_candidate_card(session, card_path)
        session.commit()
        with pytest.raises(ValueError, match="awaiting_review"):
            publish_candidate_run(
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
) -> dict[str, Any]:
    collection = copy.deepcopy(load_fixture("collection_accepted_fallback"))
    collection["run_id"] = RUN_ID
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
        run_id=RUN_ID,
        model_results=model_results,
        registry_version="1.0.0",
    )
    run_manifest = copy.deepcopy(load_fixture("run_manifest_accepted"))
    run_manifest.update(
        {
            "run_id": RUN_ID,
            "instrument_id": 101,
            "analysis_date": "2026-11-28",
            "as_of": "2026-11-28",
            "status": "awaiting_review",
            "stage": "awaiting_review",
            "collection_result_sha256": collection["collection_result_sha256"],
            "packet_sha256": packet["packet_sha256"],
            "bundle_sha256": None,
            "blocking_error": None,
        }
    )
    validation_report = build_card_validation_report(
        run_id=RUN_ID,
        card=card,
        packet=packet,
        judgment=judgment,
        model_results=model_results,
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
        "llm_judgment": judgment,
        "model_results": model_results,
        "calculation_trace": trace,
        "card": card,
        "validation_report": validation_report,
    }
