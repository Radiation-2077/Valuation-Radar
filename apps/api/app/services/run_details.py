from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Instrument, ValuationReport, ValuationRun
from app.services.run_diagnostics import explain_blocked_run
from app.valuation.publication import PublicationError, verify_publication_bundle
from app.valuation.registry import MODEL_REGISTRY


class RunNotFound(LookupError):
    pass


def get_valuation_run_detail(
    session: Session,
    *,
    run_id: str,
    storage_root: Path,
    fact_filter: str | None = None,
    metric_filter: str | None = None,
    model_filter: str | None = None,
) -> dict[str, Any]:
    run = session.scalar(
        select(ValuationRun).where(ValuationRun.run_id == run_id)
    )
    if run is None:
        raise RunNotFound(f"valuation run does not exist: {run_id}")
    instrument = session.get(Instrument, run.instrument_id)
    if instrument is None:
        raise RunNotFound(f"instrument does not exist for run: {run_id}")
    previous = (
        session.get(ValuationRun, run.previous_published_run_id)
        if run.previous_published_run_id is not None
        else None
    )
    base = {
        "schema_version": "1.0",
        "run_id": run.run_id,
        "database_id": run.id,
        "instrument_id": run.instrument_id,
        "instrument_name": instrument.name,
        "analysis_date": run.analysis_date,
        "as_of": run.as_of,
        "status": run.status,
        "stage": run.stage,
        "error_code": run.blocking_error_code,
        "error_message": run.error,
        "retryable": run.retryable,
        "replayable": run.status
        in {"awaiting_review", "published", "shadow_completed"}
        and bool(run.bundle_path),
        "audit_boundary": (
            "audit_replay reproduces the frozen run; it is not an investment "
            "backtest and does not imply the decision was available at an earlier date"
        ),
        "previous_published_run_id": previous.run_id if previous is not None else None,
        "previous_version_available": previous is not None,
    }
    if run.status in {"blocked", "failed", "cancelled"} or not run.bundle_path:
        diagnostic = explain_blocked_run(
            session,
            run_id=run.run_id,
            storage_root=storage_root,
        )
        return {
            **base,
            "replayable": False,
            "error_code": diagnostic.get("error_code") or run.blocking_error_code,
            "error_message": diagnostic.get("message") or run.error,
            "retryable": diagnostic.get("retryable", run.retryable),
            "packet": None,
            "facts": [],
            "metrics": [],
            "source_snapshots": [],
            "assumptions": [],
            "model_results": [],
            "calculation_trace": None,
            "formula_cards": [],
            "card": None,
            "blocking_errors": diagnostic.get("blocking_errors", []),
            "attempt_chain": diagnostic.get("attempt_chain", []),
            "snapshot_chain": diagnostic.get("snapshot_chain", []),
            "artifacts": diagnostic.get("artifacts", {}),
        }

    bundle_path = _resolve_run_path(storage_root, run.bundle_path)
    try:
        verification = verify_publication_bundle(
            bundle_path,
            expected_sha256=run.bundle_sha256,
        )
    except PublicationError as exc:
        return {
            **base,
            "replayable": False,
            "error_code": exc.code,
            "error_message": str(exc),
            "facts": [],
            "metrics": [],
            "source_snapshots": [],
            "assumptions": [],
            "model_results": [],
            "formula_cards": [],
            "blocking_errors": [
                {
                    "error_code": exc.code,
                    "stage": "bundle_verification",
                    "retryable": False,
                    "message": str(exc),
                }
            ],
            "attempt_chain": [],
            "snapshot_chain": [],
            "artifacts": {"bundle_path": str(bundle_path)},
        }

    artifacts = verification.artifacts
    packet = artifacts["valuation_packet"]
    judgment = artifacts["llm_judgment"]
    model_results = _filter_models(
        list(artifacts["model_results"]),
        model_filter,
    )
    report = session.scalar(
        select(ValuationReport).where(ValuationReport.valuation_run_id == run.id)
    )
    facts = _filter_items(
        list(packet.get("facts", [])),
        fact_filter,
        ("fact_id", "metric_code", "source_snapshot_id"),
    )
    metrics = _filter_items(
        list(packet.get("derived_metrics", [])),
        metric_filter,
        ("metric_id", "metric_code"),
    )
    snapshot_manifest = artifacts.get("source_snapshot_manifest") or {}
    snapshot_files = {
        item.get("snapshot_id"): item
        for item in snapshot_manifest.get("snapshots", [])
        if isinstance(item, dict)
    }
    source_snapshots = [
        {
            **snapshot,
            "manifest": snapshot_files.get(snapshot["snapshot_id"]),
        }
        for snapshot in packet.get("source_snapshots", [])
    ]
    attempt_chain = list(artifacts.get("source_attempts") or [])
    snapshot_chain = [
        {
            "snapshot_id": item.get("snapshot_id"),
            "provider": item.get("provider"),
            "available_at": item.get("available_at"),
            "exists": bool(item.get("manifest")),
            "path": (item.get("manifest") or {}).get("path"),
        }
        for item in source_snapshots
    ]
    trace = artifacts.get("calculation_trace") or {}
    if model_filter:
        trace = {
            **trace,
            "models": [
                model
                for model in trace.get("models", [])
                if model_filter.lower() in str(model.get("model_id", "")).lower()
            ],
        }
    return {
        **base,
        "error_code": None,
        "error_message": "",
        "retryable": False,
        "replayable": True,
        "packet": packet,
        "facts": facts,
        "metrics": metrics,
        "source_snapshots": source_snapshots,
        "assumptions": list(judgment.get("assumptions", [])),
        "model_results": model_results,
        "calculation_trace": trace,
        "formula_cards": _formula_cards(model_results),
        "card": artifacts["card"],
        "blocking_errors": [],
        "attempt_chain": attempt_chain,
        "snapshot_chain": snapshot_chain,
        "artifacts": {
            "bundle_path": str(bundle_path),
            "bundle_sha256": verification.bundle_sha256,
            "packet_sha256": packet.get("packet_sha256"),
            "card_sha256": run.report.card_sha256 if run.report is not None else None,
            "report_id": report.id if report is not None else None,
        },
    }


def resolve_run_bundle_path(
    session: Session,
    *,
    run_id: str,
    storage_root: Path,
) -> Path:
    run = session.scalar(
        select(ValuationRun).where(ValuationRun.run_id == run_id)
    )
    if run is None or not run.bundle_path:
        raise RunNotFound(f"run has no replayable bundle: {run_id}")
    return _resolve_run_path(storage_root, run.bundle_path)


def _formula_cards(
    model_results: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    cards = []
    for result in model_results:
        model_id = str(result.get("model_id") or "")
        definition = MODEL_REGISTRY.get(model_id)
        if definition is None:
            continue
        cards.append(
            {
                "model_id": model_id,
                "model_version": result.get("model_version"),
                "formula_id": definition.formula.formula_id,
                "formula_version": definition.formula.version,
                "latex": definition.formula.latex,
                "description": definition.formula.description,
                "substitution": "；".join(
                    f"{key}={value}"
                    for key, value in sorted(result.get("outputs", {}).items())
                ),
                "inputs": result.get("input_refs", {}),
                "parameters": result.get("parameters", {}),
                "nodes": result.get("nodes", []),
            }
        )
    return cards


def _filter_items(
    items: list[dict[str, Any]],
    query: str | None,
    fields: tuple[str, ...],
) -> list[dict[str, Any]]:
    if not query:
        return items
    lowered = query.lower()
    return [
        item
        for item in items
        if any(lowered in str(item.get(field, "")).lower() for field in fields)
    ]


def _filter_models(
    items: list[dict[str, Any]],
    query: str | None,
) -> list[dict[str, Any]]:
    if not query:
        return items
    lowered = query.lower()
    return [
        item
        for item in items
        if lowered in str(item.get("model_id", "")).lower()
    ]


def _resolve_run_path(storage_root: Path, value: str) -> Path:
    root = storage_root.resolve()
    candidate = Path(value)
    if candidate.is_absolute():
        raise RunNotFound("stored run path must be relative")
    resolved = (root / candidate).resolve()
    if resolved != root and root not in resolved.parents:
        raise RunNotFound("stored run path escapes storage root")
    return resolved
