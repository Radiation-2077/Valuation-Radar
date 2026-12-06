from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AiRun, JobRun, ValuationReport, ValuationRun
from app.services.card_contract import CardContractError, validate_v1_2_card
from app.services.importer import apply_instrument_metadata
from app.services.ranking import RankingService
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


def publish_valuation_run(
    session: Session,
    *,
    storage_root: Path,
    report: ValuationReport,
    run_id: str,
    artifacts: Mapping[str, Any],
    snapshot_files: Mapping[str, bytes | Path],
    created_at: datetime | None = None,
) -> ValuationRun:
    """Publish a verified valuation and update rankings atomically."""

    if report.status != "published":
        raise ValuationRunStateError(
            f"valuation report must be published, got {report.status}"
        )
    if report.valuation_run_id is not None:
        raise ValuationRunStateError("valuation report already has a valuation run")
    bundle_card = artifacts.get("card")
    if not isinstance(bundle_card, dict) or bundle_card != report.raw_card:
        raise ValuationRunStateError("bundle card does not match report raw_card")
    if not isinstance(artifacts.get("assembly_input"), dict):
        raise ValuationRunStateError(
            "new valuations require card_assembly_input_v1"
        )
    try:
        validate_v1_2_card(bundle_card)
    except CardContractError as exc:
        raise ValuationRunStateError(f"valuation card is invalid: {exc}") from exc

    created = created_at or datetime.now(UTC).replace(tzinfo=None)
    run_manifest = artifacts.get("run_manifest")
    if not isinstance(run_manifest, dict):
        raise ValuationRunStateError("run_manifest artifact is required")
    if run_manifest.get("status") != "published":
        raise ValuationRunStateError(
            "valuation run manifest must have published status"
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
        apply_instrument_metadata(report.instrument, report.raw_card)
        report.status = "published"
        report.generated_at = report.generated_at or created
        run.finished_at = created
        session.flush()
        if RankingService().rebuild(session, as_of=created) <= 0:
            raise PublicationError(
                "ranking_rebuild_empty",
                "published valuation did not produce any ranking contexts",
            )
        session.commit()
        return run
    except Exception:
        session.rollback()
        mark_bundle_orphan(publication.path)
        raise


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
        status="published",
        stage="published",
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
