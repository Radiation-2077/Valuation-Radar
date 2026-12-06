from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AiRun, JobRun, ValuationReport, ValuationRun
from app.services.card_contract import CardContractError, validate_v1_2_card
from app.valuation.publication import (
    ARTIFACT_FILES,
    BundlePublication,
    PublicationError,
    mark_bundle_orphan,
    publish_publication_bundle,
    verify_publication_bundle,
)


class ValuationRunStateError(ValueError):
    pass


def publish_candidate_run(
    session: Session,
    *,
    storage_root: Path,
    report: ValuationReport,
    run_id: str,
    artifacts: Mapping[str, Any],
    snapshot_files: Mapping[str, bytes | Path],
    created_at: datetime | None = None,
) -> ValuationRun:
    """Publish a complete run directory, then atomically bind it to the report."""

    if report.status != "needs_review":
        raise ValuationRunStateError(
            f"candidate report must be needs_review, got {report.status}"
        )
    if report.valuation_run_id is not None:
        raise ValuationRunStateError("candidate report already has a valuation run")
    bundle_card = artifacts.get("card")
    if not isinstance(bundle_card, dict) or bundle_card != report.raw_card:
        raise ValuationRunStateError("bundle card does not match report raw_card")
    if not isinstance(artifacts.get("assembly_input"), dict):
        raise ValuationRunStateError(
            "new candidates require card_assembly_input_v1"
        )
    try:
        validate_v1_2_card(bundle_card)
    except CardContractError as exc:
        raise ValuationRunStateError(f"candidate card is invalid: {exc}") from exc

    created = created_at or datetime.now(UTC).replace(tzinfo=None)
    run_manifest = artifacts.get("run_manifest")
    if not isinstance(run_manifest, dict):
        raise ValuationRunStateError("run_manifest artifact is required")
    if run_manifest.get("status") != "awaiting_review":
        raise ValuationRunStateError(
            "only awaiting_review runs can publish a candidate card"
        )
    if run_manifest.get("run_id") != run_id:
        raise ValuationRunStateError("run manifest run_id does not match publication")
    if run_manifest.get("instrument_id") != report.instrument_id:
        raise ValuationRunStateError("run manifest belongs to another instrument")

    publication = publish_publication_bundle(
        output_root=storage_root / "runs",
        run_id=run_id,
        instrument_id=report.instrument_id,
        analysis_date=report.analysis_date.isoformat(),
        created_at=created.isoformat(),
        artifacts=artifacts,
        snapshot_files=snapshot_files,
    )
    try:
        run = _attach_publication(
            session,
            storage_root=storage_root,
            report=report,
            publication=publication,
            created_at=created,
        )
        session.commit()
        return run
    except Exception:
        session.rollback()
        mark_bundle_orphan(publication.path)
        raise


def validate_candidate_for_approval(
    session: Session,
    *,
    storage_root: Path,
    report: ValuationReport,
) -> ValuationRun:
    if report.valuation_run_id is None:
        raise PublicationError(
            "valuation_run_missing",
            "candidate report has no valuation run",
        )
    run = session.get(ValuationRun, report.valuation_run_id)
    if run is None:
        raise PublicationError(
            "valuation_run_missing",
            "candidate report points to a missing valuation run",
        )
    if run.instrument_id != report.instrument_id:
        raise PublicationError(
            "valuation_run_instrument_mismatch",
            "valuation run belongs to another instrument",
        )
    if run.status != "awaiting_review":
        raise PublicationError(
            "valuation_run_not_reviewable",
            f"valuation run status is {run.status}",
        )
    if not run.bundle_path or not run.bundle_sha256:
        raise PublicationError(
            "bundle_path_missing",
            "valuation run has no publication bundle",
        )
    bundle_path = _resolve_storage_path(storage_root, run.bundle_path)
    verification = verify_publication_bundle(
        bundle_path,
        expected_sha256=run.bundle_sha256,
    )
    if verification.artifacts.get("card") != report.raw_card:
        raise PublicationError(
            "bundle_card_mismatch",
            "publication bundle card differs from the candidate report",
        )
    try:
        validate_v1_2_card(report.raw_card)
    except CardContractError as exc:
        raise PublicationError(
            "candidate_card_invalid",
            f"candidate card failed schema 1.2 validation: {exc}",
        ) from exc
    if run.packet_sha256 != verification.artifacts["valuation_packet"].get(
        "packet_sha256"
    ):
        raise PublicationError(
            "packet_hash_mismatch",
            "valuation run packet hash differs from the bundle",
        )
    return run


def ensure_run_can_enter_review(run: ValuationRun) -> None:
    reviewable = {"awaiting_review"}
    if run.status not in reviewable:
        raise ValuationRunStateError(
            f"run {run.run_id} cannot enter review from status {run.status}"
        )
    required = {
        "packet_path": run.packet_path,
        "judgment_path": run.judgment_path,
        "model_results_path": run.model_results_path,
        "trace_path": run.trace_path,
        "bundle_path": run.bundle_path,
        "bundle_sha256": run.bundle_sha256,
    }
    missing = [key for key, value in required.items() if not value]
    if missing:
        raise ValuationRunStateError(
            "awaiting_review run is missing: " + ", ".join(missing)
        )


def _attach_publication(
    session: Session,
    *,
    storage_root: Path,
    report: ValuationReport,
    publication: BundlePublication,
    created_at: datetime,
) -> ValuationRun:
    verification = verify_publication_bundle(
        publication.path,
        expected_sha256=publication.bundle_sha256,
    )
    artifacts = verification.artifacts
    if artifacts["card"] != report.raw_card:
        raise PublicationError(
            "bundle_card_mismatch",
            "published bundle card differs from candidate report",
        )
    run_manifest = artifacts["run_manifest"]
    packet = artifacts["valuation_packet"]
    if packet.get("instrument", {}).get("id") != report.instrument_id:
        raise PublicationError(
            "valuation_run_instrument_mismatch",
            "packet instrument differs from candidate report",
        )
    if packet.get("analysis_date") != report.analysis_date.isoformat():
        raise PublicationError(
            "valuation_run_date_mismatch",
            "packet analysis date differs from candidate report",
        )

    existing = session.scalar(
        select(ValuationRun).where(ValuationRun.run_id == run_manifest["run_id"])
    )
    if existing is not None:
        raise ValuationRunStateError(
            f"valuation run id already exists: {run_manifest['run_id']}"
        )

    previous = session.scalar(
        select(ValuationRun)
        .join(ValuationReport, ValuationReport.valuation_run_id == ValuationRun.id)
        .where(
            ValuationRun.instrument_id == report.instrument_id,
            ValuationReport.status == "published",
        )
        .order_by(ValuationRun.analysis_date.desc(), ValuationRun.id.desc())
        .limit(1)
    )
    relative_bundle = publication.path.resolve().relative_to(storage_root.resolve())
    path_values = {
        key: str((publication.path / filename).relative_to(storage_root))
        for key, filename in ARTIFACT_FILES.items()
        if (publication.path / filename).is_file()
    }
    run = ValuationRun(
        run_id=str(run_manifest["run_id"]),
        instrument_id=report.instrument_id,
        analysis_date=report.analysis_date,
        as_of=date.fromisoformat(str(packet["as_of"])),
        status="awaiting_review",
        stage="awaiting_review",
        code_commit=run_manifest.get("code_commit"),
        registry_version=str(run_manifest["registry_version"]),
        collection_result_path=path_values["collection_result"],
        collection_result_sha256=verification.manifest["files"]["collection_result"][
            "sha256"
        ],
        collection_config_sha256=run_manifest["collection_config_sha256"],
        blocked_stage=None,
        blocking_error_code=None,
        blocking_errors_json=[],
        retryable=False,
        packet_path=path_values["valuation_packet"],
        packet_sha256=packet["packet_sha256"],
        packet_summary_path=path_values["valuation_packet_summary"],
        packet_summary_sha256=verification.manifest["files"][
            "valuation_packet_summary"
        ]["sha256"],
        judgment_path=path_values["llm_judgment"],
        judgment_sha256=verification.manifest["files"]["llm_judgment"]["sha256"],
        model_results_path=path_values["model_results"],
        model_results_sha256=verification.manifest["files"]["model_results"][
            "sha256"
        ],
        trace_path=path_values["calculation_trace"],
        trace_sha256=verification.manifest["files"]["calculation_trace"]["sha256"],
        bundle_path=str(relative_bundle),
        bundle_sha256=publication.bundle_sha256,
        previous_published_run_id=previous.id if previous is not None else None,
        created_at=created_at,
        finished_at=created_at,
        error="",
    )
    session.add(run)
    session.flush()
    report.valuation_run_id = run.id
    session.flush()
    _link_jobs_to_run(session, report=report, run=run)
    return run


def _link_jobs_to_run(
    session: Session,
    *,
    report: ValuationReport,
    run: ValuationRun,
) -> None:
    ai_runs = session.scalars(
        select(AiRun).where(AiRun.instrument_id == report.instrument_id)
    ).all()
    job_ids = {
        ai_run.job_id
        for ai_run in ai_runs
        if (ai_run.metadata_json or {}).get("report_id") == report.id
    }
    if not job_ids:
        return
    jobs = session.scalars(
        select(JobRun).where(JobRun.id.in_(job_ids))
    ).all()
    for job in jobs:
        job.related_valuation_run_id = run.id


def _resolve_storage_path(storage_root: Path, value: str) -> Path:
    root = storage_root.resolve()
    candidate = Path(value)
    if candidate.is_absolute():
        raise PublicationError(
            "unsafe_run_path",
            "stored run path must be relative to storage_root",
        )
    resolved = (root / candidate).resolve()
    if resolved != root and root not in resolved.parents:
        raise PublicationError(
            "unsafe_run_path",
            "stored run path escapes storage_root",
        )
    return resolved
