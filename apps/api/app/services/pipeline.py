from __future__ import annotations

import json
import shutil
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.data.financial_ingest import ingest_eastmoney_financials
from app.data.hk_pb_history import ingest_hk_pb_history
from app.data.macro_sources import refresh_macro_observations
from app.data.packet.builder import build_valuation_packet
from app.data.packet.contracts import validate_contract
from app.data.supplemental_ingest import (
    ingest_eastmoney_dividends,
    ingest_eastmoney_valuation_history,
)
from app.llm.change_detector import (
    detect_packet_changes,
    detect_post_model_changes,
)
from app.llm.context import build_judgment_context
from app.llm.executor import CodexJudgmentExecutor, JudgmentExecutor
from app.llm.judgment import (
    carry_forward_judgment,
    normalize_required_return_assumptions,
    validate_analysis_model_selection,
)
from app.llm.service import JudgmentTaskBlocked, run_judgment_task
from app.models import (
    Instrument,
    JobRun,
    Listing,
    SourceFetchAttempt,
    SourceSnapshot,
    ValuationReport,
    ValuationRun,
)
from app.services.importer import import_candidate_card
from app.services.job_events import append_job_event
from app.services.revaluation import (
    ValuationBlocked,
    ValuationPaused,
    ValuationStopped,
)
from app.services.valuation_runs import publish_candidate_run
from app.valuation.engine import (
    ModelCacheStats,
    build_calculation_trace,
    execute_models_cached,
    sha256_json,
)
from app.valuation.model_planner import (
    ModelPlanningError,
    plan_market_card_models,
    plan_selected_models,
)
from app.valuation.publication import (
    PublicationError,
    publish_publication_bundle,
    verify_publication_bundle,
)
from app.valuation.registry import MODEL_REGISTRY, REGISTRY_VERSION
from app.valuation.shadow_card import ShadowCardBlocked, build_shadow_card

LegacyRunner = Callable[..., ValuationReport]


def run_valuation_with_shadow(
    session: Session,
    job: JobRun,
    settings: Settings,
    *,
    legacy_runner: LegacyRunner,
    judgment_executor: JudgmentExecutor | None = None,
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
            judgment_executor=judgment_executor,
        )
        raise
    _attach_shadow_audit(
        session,
        job,
        settings,
        primary_report_id=report.id,
        primary_error=None,
        judgment_executor=judgment_executor,
    )
    return report


def run_shadow_audit(
    session: Session,
    job: JobRun,
    settings: Settings,
    *,
    primary_report_id: int | None,
    primary_error: str | None,
    judgment_executor: JudgmentExecutor | None = None,
    pipeline_mode: str = "shadow",
    index_run: bool = True,
    publish_bundle_artifact: bool = True,
) -> dict[str, Any]:
    instrument_id = _instrument_id(job.scope)
    instrument = session.get(Instrument, instrument_id)
    if instrument is None:
        return _shadow_failure(
            settings,
            job,
            error_code="instrument_missing",
            message=f"instrument {instrument_id} does not exist",
            pipeline_mode=pipeline_mode,
        )
    as_of = datetime.now(ZoneInfo(settings.timezone)).date()
    shadow_id = f"{pipeline_mode}:{job.id}:{uuid.uuid4().hex[:12]}"
    supplemental = _refresh_shadow_supplemental(
        session,
        settings=settings,
        instrument_id=instrument_id,
        run_id=shadow_id,
        as_of=as_of,
    )
    try:
        packet_result = build_valuation_packet(
            session,
            instrument_id=instrument_id,
            as_of=as_of,
            run_id=shadow_id,
            storage_root=settings.storage_root,
            fixture_provenance=pipeline_mode,
        )
    except Exception as exc:
        return _shadow_failure(
            settings,
            job,
            error_code="shadow_packet_error",
            message=str(exc),
            instrument_id=instrument_id,
            supplemental=supplemental,
            pipeline_mode=pipeline_mode,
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
    output_root = (
        settings.storage_root / f"{pipeline_mode}_runs" / f"job-{job.id}"
    )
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
        trace_fields = _run_shadow_judgment_and_models(
            session=session,
            staging=staging,
            settings=settings,
            packet_result=packet_result,
            change_set=change_set,
            previous=previous,
            shadow_id=shadow_id,
            judgment_executor=judgment_executor,
        )
        result: dict[str, Any] = {
            "schema_version": "1.0",
            "mode": pipeline_mode,
            "shadow_run_id": shadow_id,
            "job_id": job.id,
            "instrument_id": instrument_id,
            "instrument_name": instrument.name,
            "as_of": as_of.isoformat(),
            "status": _shadow_status(packet_result.status, trace_fields),
            "packet_status": packet_result.status,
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
                trace_fields.get("judgment_affected_sections")
                or (
                    change_set["affected_sections"]
                    if change_set is not None
                    else []
                )
            ),
            "previous_bundle_sha256": previous["bundle_sha256"],
            "previous_packet_available": previous["packet"] is not None,
            "supplemental_refresh": supplemental,
            **trace_fields,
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
                "judgment_change_set": (
                    "change_set.judgment_override.json"
                    if trace_fields.get("judgment_forced")
                    and (
                        staging / "change_set.judgment_override.json"
                    ).is_file()
                    else None
                ),
                "llm_judgment": (
                    "llm_judgment.json"
                    if trace_fields.get("judgment_status")
                    in {"carried_forward", "completed"}
                    else None
                ),
                "model_results": (
                    "model_results.json"
                    if trace_fields.get("model_status") == "completed"
                    else None
                ),
                "calculation_trace": (
                    "calculation_trace.json"
                    if trace_fields.get("model_status") == "completed"
                    else None
                ),
                "card_assembly_input": (
                    "card_assembly_input.json"
                    if trace_fields.get("card_status") == "completed"
                    else None
                ),
                "card": (
                    "card.json"
                    if trace_fields.get("card_status") == "completed"
                    else None
                ),
                "validation_report": (
                    "validation_report.json"
                    if trace_fields.get("card_status") == "completed"
                    else None
                ),
            },
        }
        if (
            trace_fields.get("card_status") == "completed"
            and publish_bundle_artifact
        ):
            try:
                result["bundle"] = _publish_shadow_bundle(
                    session,
                    settings=settings,
                    job=job,
                    staging=staging,
                    shadow_id=shadow_id,
                    packet_result=packet_result,
                    previous=previous,
                )
                result["replayable"] = True
            except Exception as exc:
                result["status"] = "failed"
                result["bundle"] = {
                    "status": "failed",
                    "error_code": "shadow_bundle_error",
                    "message": str(exc),
                }
                result["replayable"] = False
        else:
            result["replayable"] = False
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
            pipeline_mode=pipeline_mode,
        )
    if index_run:
        try:
            indexed = _record_shadow_run(
                session,
                settings=settings,
                job=job,
                shadow_id=shadow_id,
                run_dir=run_dir,
                result=result,
            )
            result["valuation_run_id"] = indexed.run_id
            result["database_id"] = indexed.id
            job.related_valuation_run_id = indexed.id
            _write_json(run_dir / "shadow_result.json", result)
            session.flush()
        except Exception as exc:
            result["index_error"] = {
                "error_code": "shadow_index_error",
                "message": str(exc),
            }
            _write_json(run_dir / "shadow_result.json", result)
    return {
        **result,
        "artifact_dir": str(run_dir),
    }


def run_new_valuation(
    session: Session,
    job: JobRun,
    settings: Settings,
    *,
    judgment_executor: JudgmentExecutor | None = None,
) -> ValuationReport:
    instrument_id = _instrument_id(job.scope)
    instrument = session.get(Instrument, instrument_id)
    if instrument is None:
        raise ValuationBlocked(
            f"instrument {instrument_id} does not exist",
            error_code="instrument_missing",
        )
    if instrument.asset_type == "etf" or instrument.path == "etf":
        raise ValuationBlocked(
            "new mode does not support ETF until constituent PB history is available",
            error_code="unsupported_path",
            details={"path": "etf"},
        )

    result = run_shadow_audit(
        session,
        job,
        settings,
        primary_report_id=None,
        primary_error=None,
        judgment_executor=judgment_executor,
        pipeline_mode="new",
        index_run=False,
        publish_bundle_artifact=False,
    )
    status = str(result.get("status"))
    if status != "card_completed":
        error_code = {
            "awaiting_judgment": "new_judgment_required",
            "blocked": "new_packet_blocked",
            "card_blocked": "new_card_blocked",
            "failed": "new_pipeline_failed",
        }.get(status, "new_pipeline_incomplete")
        errors = [
            *list(result.get("blocking_errors") or []),
            *list(result.get("card_errors") or []),
            *list(result.get("model_errors") or []),
        ]
        message = (
            str(errors[0].get("message"))
            if errors and isinstance(errors[0], dict)
            else f"new pipeline stopped with status {status}"
        )
        raise ValuationBlocked(
            message,
            error_code=error_code,
            details={
                "pipeline_mode": "new",
                "pipeline_status": status,
                "audit_run_id": result.get("shadow_run_id"),
                "artifact_dir": result.get("artifact_dir"),
                "errors": errors,
            },
        )

    run_dir = Path(str(result["artifact_dir"]))
    card_path = run_dir / "card.json"
    packet = _read_json(run_dir / "valuation_packet.json")
    collection = _read_json(run_dir / "collection_result.json")
    run_id = str(result["shadow_run_id"])
    report = import_candidate_card(
        session,
        card_path,
        source="new",
    )
    context_manifest = (
        _read_json(run_dir / "context_manifest.json")
        if (run_dir / "context_manifest.json").is_file()
        else None
    )
    run_manifest = {
        "schema_version": "1.0",
        "run_id": run_id,
        "instrument_id": instrument_id,
        "analysis_date": packet["analysis_date"],
        "as_of": packet["as_of"],
        "status": "awaiting_review",
        "stage": "new_card_completed",
        "started_at": (
            job.started_at
            or datetime.now(ZoneInfo(settings.timezone)).replace(tzinfo=None)
        ).isoformat(),
        "finished_at": datetime.now(ZoneInfo(settings.timezone)).isoformat(),
        "previous_published_run_id": None,
        "code_commit": None,
        "registry_version": REGISTRY_VERSION,
        "collection_config_sha256": collection["collection_config_sha256"],
        "metric_collection_policy_sha256": collection[
            "metric_collection_policy_sha256"
        ],
        "collection_result_sha256": collection["collection_result_sha256"],
        "packet_sha256": packet["packet_sha256"],
        "model_registry_sha256": sha256_json(
            {
                model_id: definition.version
                for model_id, definition in sorted(MODEL_REGISTRY.items())
            }
        ),
        "prompt_sha256": (
            context_manifest.get("prompt_sha256")
            if isinstance(context_manifest, dict)
            else None
        ),
        "bundle_sha256": None,
        "blocking_error": None,
    }
    artifacts: dict[str, Any] = {
        "run_manifest": run_manifest,
        "collection_result": collection,
        "source_attempts": _source_attempts(session, packet),
        "valuation_packet": packet,
        "valuation_packet_summary": _read_json(
            run_dir / "valuation_packet_summary.json"
        ),
        "change_set_pre_model": _read_json(
            run_dir / "change_set.pre_model.json"
        ),
        "change_set": _read_json(run_dir / "change_set.json"),
        "llm_judgment": _read_json(run_dir / "llm_judgment.json"),
        "model_results": _read_json(run_dir / "model_results.json"),
        "calculation_trace": _read_json(run_dir / "calculation_trace.json"),
        "card": _read_json(run_dir / "card.json"),
        "validation_report": _read_json(run_dir / "validation_report.json"),
        "assembly_input": _read_json(run_dir / "card_assembly_input.json"),
        "llm_usage": _read_json(run_dir / "llm_usage.json"),
    }
    if isinstance(context_manifest, dict):
        artifacts["context_manifest"] = context_manifest
    try:
        run = publish_candidate_run(
            session,
            storage_root=settings.storage_root,
            report=report,
            run_id=run_id,
            artifacts=artifacts,
            snapshot_files=_snapshot_files(
                session,
                settings.storage_root,
                packet,
            ),
            created_at=datetime.now(UTC).replace(tzinfo=None),
        )
    except PublicationError as exc:
        raise ValuationBlocked(
            str(exc),
            error_code=exc.code,
            details={
                "pipeline_mode": "new",
                "audit_run_id": run_id,
            },
        ) from exc
    result.update(
        {
            "candidate_created": True,
            "valuation_run_id": run.run_id,
            "database_id": run.id,
            "report_id": report.id,
        }
    )
    job.related_valuation_run_id = run.id
    job.details = {
        **(job.details or {}),
        "pipeline_mode": "new",
        "new_pipeline": result,
        "report_id": report.id,
    }
    _write_json(run_dir / "new_result.json", result)
    append_job_event(job, "candidate_ready", "新估值候选已生成，等待人工复核")
    session.commit()
    return report


def _run_shadow_judgment_and_models(
    *,
    session: Session,
    staging: Path,
    settings: Settings,
    packet_result: Any,
    change_set: dict[str, Any] | None,
    previous: dict[str, Any],
    shadow_id: str,
    judgment_executor: JudgmentExecutor | None,
) -> dict[str, Any]:
    if packet_result.status != "accepted" or packet_result.packet is None:
        return {
            "judgment_status": "not_run",
            "model_status": "not_run",
            "llm_calls": 0,
            "token_usage": {
                "input_tokens": 0,
                "cached_input_tokens": 0,
                "output_tokens": 0,
            },
            "model_cache": {"computed": [], "reused": []},
        }
    if change_set is None or packet_result.summary is None:
        return {
            "judgment_status": "blocked",
            "judgment_error": {
                "error_code": "shadow_context_missing",
                "message": "packet summary or change set is missing",
            },
            "model_status": "not_run",
            "llm_calls": 0,
            "token_usage": {
                "input_tokens": 0,
                "cached_input_tokens": 0,
                "output_tokens": 0,
            },
            "model_cache": {"computed": [], "reused": []},
        }
    judgment_affected_sections = list(change_set["affected_sections"])
    previous_judgment = previous.get("judgment")
    judgment: dict[str, Any] | None = None
    judgment_status = "not_run"
    judgment_error = None
    llm_calls = 0
    token_usage = {
        "input_tokens": 0,
        "cached_input_tokens": 0,
        "output_tokens": 0,
    }
    force_judgment = settings.shadow_force_judgment
    carried_judgment_invalid = False
    if (
        not change_set["requires_judgment_llm"]
        and previous_judgment is not None
        and not force_judgment
    ):
        try:
            judgment = carry_forward_judgment(
                previous_judgment,
                change_set=change_set,
                new_packet_sha256=packet_result.packet["packet_sha256"],
            )
            judgment = normalize_required_return_assumptions(
                judgment,
                packet_summary=packet_result.summary,
            )
            validate_analysis_model_selection(judgment)
            judgment_status = "carried_forward"
        except Exception:
            judgment = None
            carried_judgment_invalid = True
    if judgment is None and (
        change_set["requires_judgment_llm"]
        or force_judgment
        or carried_judgment_invalid
    ) and settings.shadow_llm_enabled:
        try:
            judgment_change_set = change_set
            if (
                force_judgment or carried_judgment_invalid
            ) and not change_set["requires_judgment_llm"]:
                judgment_change_set = {
                    **change_set,
                    "changes": [
                        *change_set["changes"],
                        {
                            "change_type": "assumption_overridden",
                            "node_refs": [],
                            "affected_metrics": [
                                "required_return_a",
                                "required_return_h",
                                "h_share_premium",
                                "long_term_growth",
                                "expected_dividend",
                                "expected_growth",
                                "expected_fx",
                                "expected_valuation",
                                "stress_price",
                                "dividend_tax_rate",
                            ],
                            "affected_models": [
                                "pb_roe",
                                "market_valuation_metrics",
                                "expected_return_total",
                                "maximum_drawdown",
                            ],
                            "affected_sections": [
                                "quality",
                                "model_analysis",
                                "valuation",
                                "position",
                                "expected_return",
                                "risks",
                                "conclusion",
                            ],
                            "materiality": "high",
                            "requires_judgment_llm": True,
                            "requires_narrative_refresh": None,
                            "reason": (
                                "operator explicitly requested a judgment refresh"
                                if force_judgment
                                else "reused judgment failed analysis-model admission"
                            ),
                        },
                    ],
                    "affected_sections": [
                        "quality",
                        "model_analysis",
                        "valuation",
                        "position",
                        "expected_return",
                        "risks",
                        "conclusion",
                    ],
                    "requires_judgment_llm": True,
                }
                validate_contract("change_set_v1", judgment_change_set)
                judgment_affected_sections = list(
                    judgment_change_set["affected_sections"]
                )
                _write_json(
                    staging / "change_set.judgment_override.json",
                    judgment_change_set,
                )
            context = build_judgment_context(
                packet_summary=packet_result.summary,
                pre_model_change_set=judgment_change_set,
                previous_judgment=previous_judgment,
                evidence_by_ref=_evidence_by_ref(packet_result.packet),
                max_input_tokens=settings.judgment_context_max_tokens,
            )
            result = run_judgment_task(
                context=context,
                base_judgment=previous_judgment,
                output_dir=staging / "judgment",
                executor=judgment_executor
                or CodexJudgmentExecutor(
                    binary=settings.codex_binary,
                    timeout_seconds=settings.codex_timeout_seconds,
                    model=settings.codex_model,
                ),
                model_name="codex",
                model_version=settings.codex_model or "",
                required_assumptions=(
                    "long_term_growth",
                    "required_return_a",
                    "required_return_h",
                    "h_share_premium",
                    "expected_dividend",
                    "expected_growth",
                    "expected_fx",
                    "expected_valuation",
                    "stress_price",
                    "dividend_tax_rate",
                ),
            )
            judgment = result.judgment
            judgment_status = "completed"
            llm_calls = 1
            token_usage = {
                "input_tokens": result.token_usage.input_tokens,
                "cached_input_tokens": result.token_usage.cached_input_tokens,
                "output_tokens": result.token_usage.output_tokens,
            }
            judgment_context = staging / "judgment" / "context_manifest.json"
            if judgment_context.is_file():
                _write_json(
                    staging / "context_manifest.json",
                    json.loads(judgment_context.read_text(encoding="utf-8")),
                )
        except JudgmentTaskBlocked as exc:
            judgment_status = "blocked"
            judgment_error = {
                "error_code": "judgment_task_blocked",
                "message": str(exc),
                "details": exc.payload,
            }
            llm_calls = 1
        except Exception as exc:
            judgment_status = "blocked"
            judgment_error = {
                "error_code": "judgment_execution_error",
                "message": str(exc),
            }
            llm_calls = 1
    if judgment is None and judgment_status != "blocked":
        judgment_status = "awaiting_judgment"
    if judgment is not None:
        judgment = normalize_required_return_assumptions(
            judgment,
            packet_summary=packet_result.summary,
        )
        _write_json(staging / "llm_judgment.json", judgment)
    if judgment is None:
        return {
            "judgment_status": judgment_status,
            "judgment_forced": force_judgment,
            "judgment_affected_sections": judgment_affected_sections,
            "judgment_error": judgment_error,
            "model_status": "not_run",
            "llm_calls": llm_calls,
            "token_usage": token_usage,
            "model_cache": {"computed": [], "reused": []},
        }
    try:
        planned = plan_selected_models(packet_result.packet, judgment)
        model_results, trace, cache_stats = execute_models_cached(
            run_id=shadow_id,
            jobs=[
                (item.definition, item.inputs)
                for item in planned
            ],
            registry_version=REGISTRY_VERSION,
        )
    except ModelPlanningError as exc:
        _write_json(
            staging / "model_planning_errors.json",
            {"errors": exc.errors},
        )
        return {
            "judgment_status": judgment_status,
            "judgment_error": judgment_error,
            "model_status": "blocked",
            "model_errors": exc.errors,
            "llm_calls": llm_calls,
            "model_cache": {"computed": [], "reused": []},
        }
    except Exception as exc:
        return {
            "judgment_status": judgment_status,
            "judgment_error": judgment_error,
            "model_status": "failed",
            "model_error": str(exc),
            "llm_calls": llm_calls,
            "model_cache": {"computed": [], "reused": []},
        }
    _write_json(staging / "model_results.json", model_results)
    _write_json(staging / "calculation_trace.json", trace)
    final_change_set = detect_post_model_changes(
        change_set,
        previous_results=[],
        current_results=model_results,
        conclusion_crossed=False,
        risk_logic_changed=False,
    )
    _write_json(staging / "change_set.json", final_change_set)
    _write_json(
        staging / "llm_usage.json",
        {
            "schema_version": "1.0",
            "run_id": shadow_id,
            "calls": (
                [
                    {
                        "call_type": "judgment",
                        "model_name": "codex",
                        "model_version": settings.codex_model or "",
                        "input_tokens": token_usage["input_tokens"],
                        "cached_input_tokens": token_usage["cached_input_tokens"],
                        "output_tokens": token_usage["output_tokens"],
                        "affected_sections": change_set["affected_sections"],
                    }
                ]
                if llm_calls
                else []
            ),
        },
    )
    try:
        card_models = plan_market_card_models(
            packet_result.packet,
            judgment,
            model_results,
        )
        existing_ids = {
            (
                f"{item['model_id']}@{item['market']}"
                if item.get("market")
                else str(item["model_id"])
            )
            for item in model_results
        }
        card_jobs = [
            (item.definition, item.inputs)
            for item in card_models
            if (
                f"{item.definition.model_id}@{item.inputs.market}"
                if item.inputs.market
                else item.definition.model_id
            ) not in existing_ids
        ]
        if card_jobs:
            additional_results, _, additional_stats = execute_models_cached(
                run_id=shadow_id,
                jobs=card_jobs,
                registry_version=REGISTRY_VERSION,
            )
            model_results.extend(additional_results)
            cache_stats = ModelCacheStats(
                computed=(
                    cache_stats.computed
                    + additional_stats.computed
                ),
                reused=(
                    cache_stats.reused
                    + additional_stats.reused
                ),
            )
        trace = build_calculation_trace(
            run_id=shadow_id,
            model_results=model_results,
            registry_version=REGISTRY_VERSION,
        )
        shadow_card = build_shadow_card(
            run_id=shadow_id,
            packet=packet_result.packet,
            judgment=judgment,
            model_results=model_results,
            generated_at=datetime.now(ZoneInfo(settings.timezone)).isoformat(),
        )
    except (ModelPlanningError, ShadowCardBlocked) as exc:
        errors = (
            exc.errors
            if isinstance(exc, ModelPlanningError)
            else [{"code": exc.code, "message": str(exc)}]
        )
        _write_json(staging / "shadow_card_errors.json", {"errors": errors})
        _write_json(staging / "model_results.json", model_results)
        _write_json(staging / "calculation_trace.json", trace)
        return {
            "judgment_status": judgment_status,
            "judgment_error": judgment_error,
            "model_status": "completed",
            "model_ids": [item["model_id"] for item in model_results],
            "model_cache": {
                "computed": list(cache_stats.computed),
                "reused": list(cache_stats.reused),
            },
            "llm_calls": llm_calls,
            "token_usage": token_usage,
            "card_status": "blocked",
            "card_errors": errors,
        }
    except Exception as exc:
        _write_json(staging / "model_results.json", model_results)
        _write_json(staging / "calculation_trace.json", trace)
        return {
            "judgment_status": judgment_status,
            "judgment_error": judgment_error,
            "model_status": "completed",
            "model_ids": [item["model_id"] for item in model_results],
            "model_cache": {
                "computed": list(cache_stats.computed),
                "reused": list(cache_stats.reused),
            },
            "llm_calls": llm_calls,
            "token_usage": token_usage,
            "card_status": "failed",
            "card_error": str(exc),
        }
    _write_json(staging / "model_results.json", model_results)
    _write_json(staging / "calculation_trace.json", trace)
    _write_json(
        staging / "card_assembly_input.json",
        shadow_card.assembly_input,
    )
    _write_json(staging / "card.json", shadow_card.card)
    _write_json(
        staging / "validation_report.json",
        shadow_card.validation_report,
    )
    return {
        "judgment_status": judgment_status,
        "judgment_forced": force_judgment,
        "judgment_affected_sections": judgment_affected_sections,
        "judgment_error": judgment_error,
        "model_status": "completed",
        "model_ids": [item["model_id"] for item in model_results],
        "model_cache": {
            "computed": list(cache_stats.computed),
            "reused": list(cache_stats.reused),
        },
        "llm_calls": llm_calls,
        "token_usage": token_usage,
        "card_status": (
            "completed"
            if shadow_card.validation_report["status"] == "passed"
            else "blocked"
        ),
        "card_sha256": sha256_json(shadow_card.card),
    }


def _publish_shadow_bundle(
    session: Session,
    *,
    settings: Settings,
    job: JobRun,
    staging: Path,
    shadow_id: str,
    packet_result: Any,
    previous: dict[str, Any],
) -> dict[str, Any]:
    if packet_result.packet is None or packet_result.summary is None:
        raise ValueError("shadow bundle requires packet and summary")
    if not (staging / "card.json").is_file():
        raise ValueError("shadow bundle requires completed card")
    packet = packet_result.packet
    collection = packet_result.collection_result
    attempts = _source_attempts(session, packet)
    snapshot_files = _snapshot_files(session, settings.storage_root, packet)
    context_manifest = (
        _read_json(staging / "context_manifest.json")
        if (staging / "context_manifest.json").is_file()
        else None
    )
    run_manifest = {
        "schema_version": "1.0",
        "run_id": shadow_id,
        "instrument_id": packet["instrument"]["id"],
        "analysis_date": packet["analysis_date"],
        "as_of": packet["as_of"],
        "status": "shadow_completed",
        "stage": "shadow_card_completed",
        "started_at": (
            job.started_at or datetime.now(ZoneInfo(settings.timezone)).replace(tzinfo=None)
        ).isoformat(),
        "finished_at": datetime.now(ZoneInfo(settings.timezone)).isoformat(),
        "previous_published_run_id": previous.get("run_id"),
        "code_commit": None,
        "registry_version": REGISTRY_VERSION,
        "collection_config_sha256": collection["collection_config_sha256"],
        "metric_collection_policy_sha256": collection[
            "metric_collection_policy_sha256"
        ],
        "collection_result_sha256": collection["collection_result_sha256"],
        "packet_sha256": packet["packet_sha256"],
        "model_registry_sha256": sha256_json(
            {
                model_id: definition.version
                for model_id, definition in sorted(MODEL_REGISTRY.items())
            }
        ),
        "prompt_sha256": (
            context_manifest.get("prompt_sha256")
            if isinstance(context_manifest, dict)
            else None
        ),
        "bundle_sha256": None,
        "blocking_error": None,
    }
    artifacts: dict[str, Any] = {
        "run_manifest": run_manifest,
        "collection_result": collection,
        "source_attempts": attempts,
        "valuation_packet": packet,
        "valuation_packet_summary": packet_result.summary,
        "change_set_pre_model": _read_json(staging / "change_set.pre_model.json"),
        "change_set": _read_json(staging / "change_set.json"),
        "llm_judgment": _read_json(staging / "llm_judgment.json"),
        "model_results": _read_json(staging / "model_results.json"),
        "calculation_trace": _read_json(staging / "calculation_trace.json"),
        "card": _read_json(staging / "card.json"),
        "validation_report": _read_json(staging / "validation_report.json"),
        "assembly_input": _read_json(staging / "card_assembly_input.json"),
        "llm_usage": _read_json(staging / "llm_usage.json"),
    }
    if isinstance(context_manifest, dict):
        artifacts["context_manifest"] = context_manifest
    publication = publish_publication_bundle(
        output_root=settings.storage_root / "shadow_bundles",
        run_id=shadow_id,
        instrument_id=packet["instrument"]["id"],
        analysis_date=packet["analysis_date"],
        created_at=datetime.now(ZoneInfo(settings.timezone)).isoformat(),
        artifacts=artifacts,
        snapshot_files=snapshot_files,
    )
    return {
        "status": "completed",
        "path": str(publication.path.relative_to(settings.storage_root)),
        "sha256": publication.bundle_sha256,
    }


def _record_shadow_run(
    session: Session,
    *,
    settings: Settings,
    job: JobRun,
    shadow_id: str,
    run_dir: Path,
    result: dict[str, Any],
) -> ValuationRun:
    previous = session.scalar(
        select(ValuationRun)
        .join(ValuationReport, ValuationReport.valuation_run_id == ValuationRun.id)
        .where(
            ValuationRun.instrument_id == result["instrument_id"],
            ValuationRun.status == "published",
            ValuationReport.status == "published",
        )
        .order_by(ValuationRun.analysis_date.desc(), ValuationRun.id.desc())
        .limit(1)
    )
    status = {
        "card_completed": "shadow_completed",
        "awaiting_judgment": "shadow_awaiting_judgment",
        "card_blocked": "shadow_card_blocked",
        "blocked": "shadow_blocked",
        "failed": "shadow_failed",
    }.get(str(result.get("status")), "shadow_audit")
    now = datetime.now(ZoneInfo(settings.timezone)).replace(tzinfo=None)

    def relative(path: Path) -> str:
        return str(path.relative_to(settings.storage_root))

    blocking_errors = [
        *list(result.get("blocking_errors", [])),
        *list(result.get("card_errors", [])),
        *list(result.get("model_errors", [])),
    ]
    run = ValuationRun(
        run_id=shadow_id,
        instrument_id=int(result["instrument_id"]),
        analysis_date=datetime.fromisoformat(str(result["as_of"])).date(),
        as_of=datetime.fromisoformat(str(result["as_of"])).date(),
        status=status,
        stage=str(result.get("card_status") or result.get("judgment_status") or "shadow"),
        code_commit=None,
        registry_version=REGISTRY_VERSION,
        collection_result_path=relative(run_dir / "collection_result.json"),
        collection_result_sha256=result.get("collection_result_sha256"),
        collection_config_sha256=None,
        blocked_stage=(
            "shadow_card" if status == "shadow_card_blocked" else None
        ),
        blocking_error_code=(
            blocking_errors[0].get("code") or blocking_errors[0].get("error_code")
            if blocking_errors
            else None
        ),
        blocking_errors_json=blocking_errors,
        retryable=False,
        packet_path=(
            relative(run_dir / "valuation_packet.json")
            if (run_dir / "valuation_packet.json").is_file()
            else None
        ),
        packet_sha256=result.get("packet_sha256"),
        packet_summary_path=(
            relative(run_dir / "valuation_packet_summary.json")
            if (run_dir / "valuation_packet_summary.json").is_file()
            else None
        ),
        packet_summary_sha256=None,
        judgment_path=(
            relative(run_dir / "llm_judgment.json")
            if (run_dir / "llm_judgment.json").is_file()
            else None
        ),
        judgment_sha256=None,
        model_results_path=(
            relative(run_dir / "model_results.json")
            if (run_dir / "model_results.json").is_file()
            else None
        ),
        model_results_sha256=None,
        trace_path=(
            relative(run_dir / "calculation_trace.json")
            if (run_dir / "calculation_trace.json").is_file()
            else None
        ),
        trace_sha256=None,
        bundle_path=(
            str(result["bundle"]["path"])
            if isinstance(result.get("bundle"), dict)
            and result["bundle"].get("status") == "completed"
            else None
        ),
        bundle_sha256=(
            str(result["bundle"]["sha256"])
            if isinstance(result.get("bundle"), dict)
            and result["bundle"].get("status") == "completed"
            else None
        ),
        previous_published_run_id=previous.id if previous is not None else None,
        created_at=job.started_at or now,
        finished_at=now,
        error=(
            str(blocking_errors[0].get("message", ""))
            if blocking_errors
            else str(result.get("primary_error") or "")
        ),
    )
    session.add(run)
    session.flush()
    return run


def _refresh_shadow_supplemental(
    session: Session,
    *,
    settings: Settings,
    instrument_id: int,
    run_id: str,
    as_of: date,
) -> dict[str, Any]:
    if not settings.shadow_supplemental_refresh_enabled:
        return {"enabled": False, "status": "disabled", "sources": []}
    listings = list(session.scalars(
        select(Listing)
        .where(Listing.instrument_id == instrument_id)
        .order_by(Listing.id)
    ).all())
    a_listing = next(
        (listing for listing in listings if listing.market == "A"),
        None,
    )
    if a_listing is None:
        return {
            "enabled": True,
            "status": "skipped",
            "sources": [],
            "message": "no A-share listing",
        }
    sources: list[dict[str, Any]] = []

    def run_source(
        source_name: str,
        ingest: Any,
        *,
        market: str,
        security_code: str,
        limits: Any,
        scope_metric_codes: bool = False,
        extra: dict[str, Any] | None = None,
    ) -> None:
        try:
            call_extra = (
                {"scope_metric_codes": True}
                if scope_metric_codes
                else {}
            )
            call_extra.update(extra or {})
            result = ingest(
                session,
                storage_root=settings.storage_root,
                instrument_id=instrument_id,
                security_code=security_code,
                run_id=run_id,
                market=market,
                limits=limits,
                retry_policy=settings.quote_retry_policy,
                **call_extra,
            )
            attempt_ids = [
                attempt_id
                for report in getattr(result, "reports", [])
                for attempt_id in report.attempt_ids
            ] or list(getattr(result, "attempt_ids", []))
            sources.append(
                {
                    "source": source_name,
                    "status": result.status,
                    "fact_count": len(result.facts),
                    "attempt_ids": [
                        f"attempt:{attempt_id}"
                        for attempt_id in attempt_ids
                    ],
                    "error_code": getattr(result, "error_code", None),
                }
            )
        except Exception as exc:
            sources.append(
                {
                    "source": source_name,
                    "status": "failed",
                    "fact_count": 0,
                    "attempt_ids": [],
                    "error_code": "supplemental_refresh_error",
                    "message": str(exc),
                }
            )

    run_source(
        "financials:A",
        ingest_eastmoney_financials,
        market="A",
        security_code=a_listing.code.split(".", 1)[0],
        limits=settings.financial_snapshot_limits,
    )
    run_source(
        "dividends:A",
        ingest_eastmoney_dividends,
        market="A",
        security_code=a_listing.code.split(".", 1)[0],
        limits=settings.snapshot_limits,
    )
    for listing in listings:
        if listing.market not in {"A", "H"}:
            continue
        if listing.market == "H":
            run_source(
                "hk_pb_history:H",
                ingest_hk_pb_history,
                market="H",
                security_code=listing.code.split(".", 1)[0],
                limits=settings.snapshot_limits,
                extra={
                    "as_of": as_of,
                    "bps_security_code": a_listing.code.split(".", 1)[0],
                },
            )
            continue
        run_source(
            f"valuation_history:{listing.market}",
            ingest_eastmoney_valuation_history,
            market=listing.market,
            security_code=listing.code.split(".", 1)[0],
            limits=settings.snapshot_limits,
            scope_metric_codes=True,
        )
    macro_result = refresh_macro_observations(
        session,
        storage_root=settings.storage_root,
        run_id=run_id,
        as_of=as_of,
        limits=settings.snapshot_limits,
        retry_policy=settings.quote_retry_policy,
    )
    sources.append(
        {
            "source": "macro",
            "status": (
                "accepted"
                if not macro_result.issues
                else "partial"
                if macro_result.observations
                else "blocked"
            ),
            "fact_count": len(macro_result.observations),
            "reused_keys": list(macro_result.reused_keys),
            "attempt_ids": [
                f"attempt:{attempt_id}"
                for attempt_id in macro_result.attempt_ids
            ],
            "error_code": (
                macro_result.issues[0].error_code
                if macro_result.issues
                else None
            ),
            "message": (
                "; ".join(
                    f"{issue.source}: {issue.message}"
                    for issue in macro_result.issues
                )
                if macro_result.issues
                else None
            ),
        }
    )
    session.flush()
    return {
        "enabled": True,
        "status": (
            "accepted"
            if all(source["status"] == "accepted" for source in sources)
            else "partial"
        ),
        "sources": sources,
    }


def _source_attempts(
    session: Session,
    packet: dict[str, Any],
) -> list[dict[str, Any]]:
    attempt_ids = {
        int(str(fact["source_attempt_id"]).removeprefix("attempt:"))
        for fact in packet.get("facts", [])
        if str(fact.get("source_attempt_id", "")).startswith("attempt:")
        and str(fact["source_attempt_id"]).removeprefix("attempt:").isdigit()
    }
    if not attempt_ids:
        return []
    attempts = session.scalars(
        select(SourceFetchAttempt)
        .where(SourceFetchAttempt.id.in_(attempt_ids))
        .order_by(SourceFetchAttempt.id)
    ).all()
    return [
        {
            "attempt_id": f"attempt:{attempt.id}",
            "attempt_number": attempt.attempt_number,
            "provider": attempt.provider,
            "adapter_id": attempt.adapter_id,
            "adapter_version": attempt.adapter_version,
            "metric_group": attempt.metric_group,
            "market": attempt.market,
            "outcome": attempt.outcome,
            "http_status": attempt.http_status,
            "error_code": attempt.error_code,
            "error_message": attempt.error_message,
            "retryable": attempt.retryable,
            "snapshot_id": (
                f"snap:{attempt.snapshot_id}"
                if attempt.snapshot_id is not None
                else None
            ),
        }
        for attempt in attempts
    ]


def _snapshot_files(
    session: Session,
    storage_root: Path,
    packet: dict[str, Any],
) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    for snapshot in packet.get("source_snapshots", []):
        snapshot_id = str(snapshot["snapshot_id"])
        if not snapshot_id.startswith("snap:"):
            continue
        try:
            numeric_id = int(snapshot_id.removeprefix("snap:"))
        except ValueError:
            continue
        row = session.get(SourceSnapshot, numeric_id)
        if row is None:
            continue
        path = storage_root / "source_snapshots" / row.storage_path
        files[snapshot_id] = path.read_bytes()
    return files


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _shadow_status(
    packet_status: str,
    trace_fields: dict[str, Any],
) -> str:
    if packet_status != "accepted":
        return "blocked"
    judgment_status = trace_fields.get("judgment_status")
    if judgment_status == "awaiting_judgment":
        return "awaiting_judgment"
    if judgment_status == "blocked":
        return "blocked"
    model_status = trace_fields.get("model_status")
    if model_status == "completed":
        card_status = trace_fields.get("card_status")
        if card_status == "completed":
            return "card_completed"
        if card_status in {"blocked", "failed"}:
            return "card_blocked" if card_status == "blocked" else "failed"
        return "model_completed"
    if model_status in {"blocked", "failed"}:
        return "blocked" if model_status == "blocked" else "failed"
    return "audit_only"


def _evidence_by_ref(packet: dict[str, Any]) -> dict[str, Any]:
    evidence = {
        str(fact["fact_id"]): fact
        for fact in packet.get("facts", [])
    }
    evidence.update(
        {
            str(metric["metric_id"]): metric
            for metric in packet.get("derived_metrics", [])
        }
    )
    return evidence


def _attach_shadow_audit(
    session: Session,
    job: JobRun,
    settings: Settings,
    *,
    primary_report_id: int | None,
    primary_error: str | None,
    judgment_executor: JudgmentExecutor | None = None,
) -> None:
    if primary_error is not None:
        session.rollback()
    result = run_shadow_audit(
        session,
        job,
        settings,
        primary_report_id=primary_report_id,
        primary_error=primary_error,
        judgment_executor=judgment_executor,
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
        return _latest_shadow_context(session, storage_root, instrument_id)
    bundle_path = (storage_root / previous_run.bundle_path).resolve()
    root = storage_root.resolve()
    if bundle_path != root and root not in bundle_path.parents:
        return {
            "packet": None,
            "judgment": None,
            "bundle_sha256": None,
            "run_id": None,
        }
    try:
        verification = verify_publication_bundle(
            bundle_path,
            expected_sha256=previous_run.bundle_sha256,
        )
    except PublicationError:
        return _latest_shadow_context(session, storage_root, instrument_id)
    return {
        "packet": verification.artifacts["valuation_packet"],
        "judgment": verification.artifacts["llm_judgment"],
        "bundle_sha256": verification.bundle_sha256,
        "run_id": previous_run.run_id,
    }


def _latest_shadow_context(
    session: Session,
    storage_root: Path,
    instrument_id: int,
) -> dict[str, Any]:
    run = session.scalar(
        select(ValuationRun)
        .where(
            ValuationRun.instrument_id == instrument_id,
            ValuationRun.status.like("shadow_%"),
            ValuationRun.packet_path.is_not(None),
            ValuationRun.judgment_path.is_not(None),
        )
        .order_by(ValuationRun.created_at.desc(), ValuationRun.id.desc())
        .limit(1)
    )
    if run is None:
        return {
            "packet": None,
            "judgment": None,
            "bundle_sha256": None,
            "run_id": None,
        }
    packet_path = (storage_root / str(run.packet_path)).resolve()
    judgment_path = (storage_root / str(run.judgment_path)).resolve()
    root = storage_root.resolve()
    if (
        root not in packet_path.parents
        or root not in judgment_path.parents
        or not packet_path.is_file()
        or not judgment_path.is_file()
    ):
        return {
            "packet": None,
            "judgment": None,
            "bundle_sha256": None,
            "run_id": None,
        }
    return {
        "packet": _read_json(packet_path),
        "judgment": _read_json(judgment_path),
        "bundle_sha256": run.bundle_sha256,
        "run_id": run.run_id,
    }


def _shadow_failure(
    settings: Settings,
    job: JobRun,
    *,
    error_code: str,
    message: str,
    instrument_id: int | None = None,
    supplemental: dict[str, Any] | None = None,
    pipeline_mode: str = "shadow",
) -> dict[str, Any]:
    output_dir = settings.storage_root / f"{pipeline_mode}_runs" / f"job-{job.id}"
    output_dir.mkdir(parents=True, exist_ok=True)
    result = {
        "schema_version": "1.0",
        "mode": pipeline_mode,
        "job_id": job.id,
        "instrument_id": instrument_id,
        "status": "failed",
        "candidate_created": False,
        "ranking_modified": False,
        "error_code": error_code,
        "message": message,
        "supplemental_refresh": supplemental,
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
