from __future__ import annotations

import json
import shutil
import uuid
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.data.packet.builder import build_valuation_packet
from app.llm.change_detector import detect_packet_changes
from app.models import Instrument, JobRun, ValuationReport, ValuationRun
from app.services.job_events import append_job_event
from app.services.revaluation import ValuationPaused, ValuationStopped
from app.valuation.publication import PublicationError, verify_publication_bundle

LegacyRunner = Callable[..., ValuationReport]


def run_valuation_with_shadow(
    session: Session,
    job: JobRun,
    settings: Settings,
    *,
    legacy_runner: LegacyRunner,
    **legacy_kwargs: Any,
) -> ValuationReport:
    try:
        report = legacy_runner(session, job, settings, **legacy_kwargs)
    except (ValuationPaused, ValuationStopped):
        raise
    except Exception as exc:
        _attach_shadow_audit(
            session,
            job,
            settings,
            primary_report_id=None,
            primary_error=str(exc),
        )
        raise
    _attach_shadow_audit(
        session,
        job,
        settings,
        primary_report_id=report.id,
        primary_error=None,
    )
    return report


def run_shadow_audit(
    session: Session,
    job: JobRun,
    settings: Settings,
    *,
    primary_report_id: int | None,
    primary_error: str | None,
) -> dict[str, Any]:
    instrument_id = _instrument_id(job.scope)
    instrument = session.get(Instrument, instrument_id)
    if instrument is None:
        return _shadow_failure(
            settings,
            job,
            error_code="instrument_missing",
            message=f"instrument {instrument_id} does not exist",
        )
    as_of = datetime.now(ZoneInfo(settings.timezone)).date()
    shadow_id = f"shadow:{job.id}:{uuid.uuid4().hex[:12]}"
    try:
        packet_result = build_valuation_packet(
            session,
            instrument_id=instrument_id,
            as_of=as_of,
            run_id=shadow_id,
            storage_root=settings.storage_root,
            fixture_provenance="shadow",
        )
    except Exception as exc:
        return _shadow_failure(
            settings,
            job,
            error_code="shadow_packet_error",
            message=str(exc),
            instrument_id=instrument_id,
        )
    previous = _previous_packet(session, settings.storage_root, instrument_id)
    change_set = (
        detect_packet_changes(
            previous["packet"],
            packet_result.packet,
            previous_bundle_sha256=previous["bundle_sha256"],
        )
        if packet_result.packet is not None
        else None
    )
    output_root = settings.storage_root / "shadow_runs" / f"job-{job.id}"
    output_root.mkdir(parents=True, exist_ok=True)
    run_dir = output_root / shadow_id.replace(":", "_")
    staging = output_root / f".{run_dir.name}-{uuid.uuid4().hex}"
    staging.mkdir(parents=True)
    try:
        _write_json(staging / "collection_result.json", packet_result.collection_result)
        if packet_result.packet is not None:
            _write_json(staging / "valuation_packet.json", packet_result.packet)
        if packet_result.summary is not None:
            _write_json(
                staging / "valuation_packet_summary.json",
                packet_result.summary,
            )
        if change_set is not None:
            _write_json(staging / "change_set.pre_model.json", change_set)
        result: dict[str, Any] = {
            "schema_version": "1.0",
            "mode": "shadow",
            "shadow_run_id": shadow_id,
            "job_id": job.id,
            "instrument_id": instrument_id,
            "instrument_name": instrument.name,
            "as_of": as_of.isoformat(),
            "status": (
                "accepted"
                if packet_result.status == "accepted"
                else "blocked"
            ),
            "candidate_created": False,
            "ranking_modified": False,
            "primary_report_id": primary_report_id,
            "primary_error": primary_error,
            "packet_sha256": (
                packet_result.packet["packet_sha256"]
                if packet_result.packet is not None
                else None
            ),
            "collection_result_sha256": packet_result.collection_result[
                "collection_result_sha256"
            ],
            "blocking_errors": packet_result.collection_result["blocking_errors"],
            "requires_judgment_llm": (
                change_set["requires_judgment_llm"]
                if change_set is not None
                else None
            ),
            "affected_sections": (
                change_set["affected_sections"]
                if change_set is not None
                else []
            ),
            "previous_bundle_sha256": previous["bundle_sha256"],
            "previous_packet_available": previous["packet"] is not None,
            "artifacts": {
                "collection_result": "collection_result.json",
                "valuation_packet": (
                    "valuation_packet.json"
                    if packet_result.packet is not None
                    else None
                ),
                "valuation_packet_summary": (
                    "valuation_packet_summary.json"
                    if packet_result.summary is not None
                    else None
                ),
                "change_set_pre_model": (
                    "change_set.pre_model.json"
                    if change_set is not None
                    else None
                ),
            },
        }
        _write_json(staging / "shadow_result.json", result)
        staging.replace(run_dir)
    except Exception as exc:
        shutil.rmtree(staging, ignore_errors=True)
        return _shadow_failure(
            settings,
            job,
            error_code="shadow_write_error",
            message=str(exc),
            instrument_id=instrument_id,
        )
    return {
        **result,
        "artifact_dir": str(run_dir),
    }


def _attach_shadow_audit(
    session: Session,
    job: JobRun,
    settings: Settings,
    *,
    primary_report_id: int | None,
    primary_error: str | None,
) -> None:
    if primary_error is not None:
        session.rollback()
    result = run_shadow_audit(
        session,
        job,
        settings,
        primary_report_id=primary_report_id,
        primary_error=primary_error,
    )
    job.details = {
        **(job.details or {}),
        "pipeline_mode": "shadow",
        "shadow_pipeline": result,
    }
    append_job_event(
        job,
        "shadow_audit",
        f"影子估值完成：{result['status']}，未创建候选或修改排名",
    )
    session.commit()


def _previous_packet(
    session: Session,
    storage_root: Path,
    instrument_id: int,
) -> dict[str, Any]:
    previous_run = session.scalar(
        select(ValuationRun)
        .join(ValuationReport, ValuationReport.valuation_run_id == ValuationRun.id)
        .where(
            ValuationRun.instrument_id == instrument_id,
            ValuationRun.status == "published",
            ValuationReport.status == "published",
        )
        .order_by(ValuationRun.analysis_date.desc(), ValuationRun.id.desc())
        .limit(1)
    )
    if previous_run is None or not previous_run.bundle_path:
        return {"packet": None, "bundle_sha256": None}
    bundle_path = (storage_root / previous_run.bundle_path).resolve()
    root = storage_root.resolve()
    if bundle_path != root and root not in bundle_path.parents:
        return {"packet": None, "bundle_sha256": None}
    try:
        verification = verify_publication_bundle(
            bundle_path,
            expected_sha256=previous_run.bundle_sha256,
        )
    except PublicationError:
        return {"packet": None, "bundle_sha256": None}
    return {
        "packet": verification.artifacts["valuation_packet"],
        "bundle_sha256": verification.bundle_sha256,
    }


def _shadow_failure(
    settings: Settings,
    job: JobRun,
    *,
    error_code: str,
    message: str,
    instrument_id: int | None = None,
) -> dict[str, Any]:
    output_dir = settings.storage_root / "shadow_runs" / f"job-{job.id}"
    output_dir.mkdir(parents=True, exist_ok=True)
    result = {
        "schema_version": "1.0",
        "mode": "shadow",
        "job_id": job.id,
        "instrument_id": instrument_id,
        "status": "failed",
        "candidate_created": False,
        "ranking_modified": False,
        "error_code": error_code,
        "message": message,
    }
    _write_json(output_dir / "shadow_failure.json", result)
    return result


def _instrument_id(scope: str) -> int:
    prefix, _, value = scope.partition(":")
    if prefix != "instrument" or not value.isdigit():
        raise ValueError(f"invalid valuation scope: {scope}")
    return int(value)


def _write_json(path: Path, payload: Any) -> None:
    path.write_bytes(
        (
            json.dumps(
                payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            + "\n"
        ).encode("utf-8")
    )
