from __future__ import annotations

import copy
import json
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.data.packet.builder import build_valuation_packet
from app.data.packet.contracts import validate_contract
from app.data.packet.requirements import missing_business_metrics
from app.llm.asset_classification import (
    AssetClassificationResult,
    classify_instrument,
)
from app.llm.change_detector import (
    detect_packet_changes,
    detect_post_model_changes,
)
from app.llm.context import build_judgment_context
from app.llm.deepseek_judgment import DeepSeekJudgmentExecutor
from app.llm.executor import JudgmentExecutor
from app.llm.judgment import (
    carry_forward_judgment,
    normalize_required_return_assumptions,
    validate_analysis_model_selection,
    validate_assessment_model_fit,
)
from app.llm.service import (
    JudgmentExecutionError,
    JudgmentTaskBlocked,
    run_judgment_task,
)
from app.models import (
    AiRun,
    Instrument,
    JobRun,
    SourceFetchAttempt,
    SourceSnapshot,
    ValuationReport,
    ValuationRun,
)
from app.services.ai_settings import load_deepseek_runtime
from app.services.importer import import_valuation_card
from app.services.instrument_data import (
    ensure_business_evidence,
    refresh_instrument_evidence,
)
from app.services.job_events import append_job_event
from app.services.valuation_errors import ValuationBlocked
from app.services.valuation_runs import ValuationRunStateError, publish_valuation_run
from app.valuation.card_assembly import CardAssemblyBlocked, assemble_valuation_card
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
    verify_publication_bundle,
)
from app.valuation.registry import MODEL_REGISTRY, REGISTRY_VERSION


def _run_valuation_pipeline(
    session: Session,
    job: JobRun,
    settings: Settings,
    *,
    judgment_executor: JudgmentExecutor | None = None,
    refresh_evidence: bool,
) -> dict[str, Any]:
    instrument_id = _instrument_id(job.scope)
    instrument = session.get(Instrument, instrument_id)
    if instrument is None:
        return _pipeline_failure(
            settings,
            job,
            error_code="instrument_missing",
            message=f"instrument {instrument_id} does not exist",
        )
    as_of = datetime.now(ZoneInfo(settings.timezone)).date()
    run_id = f"run:{job.id}:{uuid.uuid4().hex[:12]}"
    output_root = settings.storage_root / "valuation_work" / f"job-{job.id}"
    output_root.mkdir(parents=True, exist_ok=True)
    _append_progress(
        session,
        job,
        "loading_evidence",
        (
            "开始更新业务、行情与宏观证据"
            if refresh_evidence
            else "开始读取已冻结业务证据"
        ),
    )
    if refresh_evidence:
        supplemental = refresh_instrument_evidence(
            session,
            settings=settings,
            instrument_id=instrument_id,
            run_id=run_id,
            as_of=as_of,
        )
    else:
        supplemental = ensure_business_evidence(
            session,
            settings=settings,
            instrument_id=instrument_id,
            run_id=run_id,
            as_of=as_of,
        )
    if instrument.asset_type != "etf":
        _append_progress(
            session,
            job,
            "classifying",
            "AI 正在判定估值路径与资产类型",
        )
    classification = classify_instrument(
        session,
        instrument=instrument,
        job_id=job.id,
        as_of=as_of,
        settings=settings,
        run_id=run_id,
        output_dir=output_root / "classification",
    )
    instrument.path = classification.path
    session.flush()
    classification_details = {
        **(job.details or {}),
        "classification": classification.as_dict(),
    }
    job.details = classification_details
    classification_message = _classification_progress_message(classification)
    _append_progress(
        session,
        job,
        "building_packet",
        classification_message,
    )
    try:
        packet_result = build_valuation_packet(
            session,
            instrument_id=instrument_id,
            as_of=as_of,
            run_id=run_id,
            storage_root=settings.storage_root,
            fixture_provenance="valuation",
            valuation_path=classification.path,
            asset_profile=classification.profile,
            path_classification=classification.as_dict(),
        )
    except Exception as exc:
        return _pipeline_failure(
            settings,
            job,
            error_code="packet_error",
            message=str(exc),
            instrument_id=instrument_id,
            supplemental=supplemental,
        )
    _append_progress(
        session,
        job,
        "valuing",
        "估值输入包已生成，开始分析判断",
    )
    if packet_result.packet is not None:
        missing_business = missing_business_metrics(packet_result.packet)
        if missing_business:
            return _pipeline_failure(
                settings,
                job,
                error_code="business_evidence_missing",
                message=(
                    "公司业务与护城河证据不完整，已停止生成报告；缺少："
                    + "、".join(missing_business)
                ),
                instrument_id=instrument_id,
                supplemental=supplemental,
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
    run_dir = output_root / run_id.replace(":", "_")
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
        trace_fields = _run_judgment_and_models(
            job=job,
            session=session,
            staging=staging,
            settings=settings,
            packet_result=packet_result,
            change_set=change_set,
            previous=previous,
            run_id=run_id,
            judgment_executor=judgment_executor,
        )
        result: dict[str, Any] = {
            "schema_version": "1.0",
            "run_id": run_id,
            "job_id": job.id,
            "instrument_id": instrument_id,
            "instrument_name": instrument.name,
            "as_of": as_of.isoformat(),
            "status": _pipeline_status(packet_result.status, trace_fields),
            "packet_status": packet_result.status,
            "valuation_published": False,
            "ranking_modified": False,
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
        result["replayable"] = False
        _write_json(staging / "run_result.json", result)
        staging.replace(run_dir)
    except Exception as exc:
        shutil.rmtree(staging, ignore_errors=True)
        return _pipeline_failure(
            settings,
            job,
            error_code="pipeline_write_error",
            message=str(exc),
            instrument_id=instrument_id,
        )
    return {
        **result,
        "artifact_dir": str(run_dir),
    }


def run_valuation(
    session: Session,
    job: JobRun,
    settings: Settings,
    *,
    judgment_executor: JudgmentExecutor | None = None,
    data_policy: str = "stored_snapshot",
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
            "ETF valuation is not implemented until constituent PB history is available",
            error_code="unsupported_path",
            details={"path": "etf"},
        )

    if data_policy not in {"stored_snapshot", "refresh_evidence"}:
        raise ValueError(f"unsupported data policy: {data_policy}")
    result = _run_valuation_pipeline(
        session,
        job,
        settings,
        judgment_executor=judgment_executor,
        refresh_evidence=data_policy == "refresh_evidence",
    )
    status = str(result.get("status"))
    if status != "card_completed":
        error_code = str(
            result.get("error_code")
            or {
                "awaiting_judgment": "judgment_required",
                "blocked": "packet_blocked",
                "card_blocked": "card_blocked",
                "failed": "pipeline_failed",
            }.get(status, "pipeline_incomplete")
        )
        errors = [
            *list(result.get("blocking_errors") or []),
            *list(result.get("card_errors") or []),
            *list(result.get("model_errors") or []),
        ]
        judgment_error = result.get("judgment_error")
        if isinstance(judgment_error, dict) and judgment_error:
            errors.append(judgment_error)
        message = (
            str(errors[0].get("message"))
            if errors and isinstance(errors[0], dict)
            else str(
                result.get("message")
                or f"valuation pipeline stopped with status {status}"
            )
        )
        raise ValuationBlocked(
            message,
            error_code=error_code,
            details={
                "pipeline_status": status,
                "valuation_run_id": result.get("run_id"),
                "artifact_dir": result.get("artifact_dir"),
                "errors": errors,
                "judgment_error": judgment_error,
            },
        )

    _append_progress(
        session,
        job,
        "validating",
        "估值数据卡校验通过，开始发布版本",
    )
    run_dir = Path(str(result["artifact_dir"]))
    card_path = run_dir / "card.json"
    packet = _read_json(run_dir / "valuation_packet.json")
    collection = _read_json(run_dir / "collection_result.json")
    run_id = str(result["run_id"])
    report = import_valuation_card(
        session,
        card_path,
        source="valuation",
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
        "status": "published",
        "stage": "card_completed",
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
        run = publish_valuation_run(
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
    except (PublicationError, ValuationRunStateError) as exc:
        error_code = (
            exc.code
            if isinstance(exc, PublicationError)
            else "valuation_publication_failed"
        )
        raise ValuationBlocked(
            str(exc),
            error_code=error_code,
            details={
                "valuation_run_id": run_id,
            },
        ) from exc
    result.update(
        {
            "valuation_published": True,
            "ranking_modified": True,
            "valuation_run_id": run.run_id,
            "database_id": run.id,
            "report_id": report.id,
        }
    )
    job.related_valuation_run_id = run.id
    job.details = {
        **(job.details or {}),
        "data_policy": data_policy,
        "valuation_pipeline": result,
        "report_id": report.id,
    }
    _write_json(run_dir / "valuation_result.json", result)
    append_job_event(job, "published", "估值已通过完整性校验并直接发布，排名已更新")
    session.commit()
    return report


def _run_judgment_and_models(
    *,
    job: JobRun,
    session: Session,
    staging: Path,
    settings: Settings,
    packet_result: Any,
    change_set: dict[str, Any] | None,
    previous: dict[str, Any],
    run_id: str,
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
                "error_code": "judgment_context_missing",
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
    previous_judgment = (
        None
        if settings.force_judgment
        else previous.get("judgment")
    )
    judgment: dict[str, Any] | None = None
    judgment_status = "not_run"
    judgment_error = None
    llm_calls = 0
    judgment_model = settings.ai_model_name
    token_usage = {
        "input_tokens": 0,
        "cached_input_tokens": 0,
        "output_tokens": 0,
    }
    force_judgment = settings.force_judgment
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
            validate_assessment_model_fit(
                judgment,
                packet_summary=packet_result.summary,
            )
            judgment_status = "carried_forward"
            _append_progress(
                session,
                job,
                "judgment",
                "证据无实质变化，复用已有判断",
            )
        except Exception:
            judgment = None
            carried_judgment_invalid = True
    if judgment is None and (
        change_set["requires_judgment_llm"]
        or force_judgment
        or carried_judgment_invalid
    ) and settings.valuation_llm_enabled:
        ai_run: AiRun | None = None
        try:
            _append_progress(
                session,
                job,
                "judgment",
                "DeepSeek 开始分析业务质量与估值假设",
            )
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
                            "affected_metrics": [],
                            "affected_models": [],
                            "affected_sections": [
                                "quality",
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
            judgment_dir = staging / "judgment"
            runtime = load_deepseek_runtime(settings)
            model_name = runtime.judgment_model
            judgment_model = model_name
            executor = judgment_executor
            if executor is None:
                if runtime.token is None:
                    raise JudgmentExecutionError(
                        "尚未配置 DeepSeek API Token，无法执行估值判断"
                    )
                executor = DeepSeekJudgmentExecutor(
                    base_url=runtime.base_url,
                    token=runtime.token,
                    model=runtime.judgment_model,
                    timeout_seconds=(
                        settings.deepseek_judgment_timeout_seconds
                    ),
                    max_output_tokens=(
                        settings.deepseek_judgment_max_tokens
                    ),
                )
            ai_run = AiRun(
                job_id=job.id,
                instrument_id=_instrument_id(job.scope),
                status="running",
                model=model_name,
                model_name=model_name,
                model_version=model_name,
                call_type="judgment",
                prompt_path=str(judgment_dir / "prompt.md"),
                output_path=str(judgment_dir / "llm_task_result.json"),
                metadata_json={
                    "provider": "deepseek",
                    "endpoint": "chat/completions",
                    "request_path": str(
                        judgment_dir / "deepseek.request.json"
                    ),
                    "response_path": str(
                        judgment_dir / "deepseek.response.json"
                    ),
                    "stderr_path": str(
                        judgment_dir / "deepseek.error.log"
                    ),
                },
                started_at=datetime.now(UTC).replace(tzinfo=None),
            )
            session.add(ai_run)
            session.commit()
            result = run_judgment_task(
                context=context,
                base_judgment=previous_judgment,
                output_dir=judgment_dir,
                ai_run=ai_run,
                executor=executor,
                model_name=model_name,
                model_version=model_name,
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
                    "dividend_tax_rate_a",
                    "dividend_tax_rate_h",
                    "dividend_tax_rate",
                ),
            )
            judgment = result.judgment
            judgment_status = "completed"
            ai_run.status = "completed"
            ai_run.exit_code = 0
            ai_run.finished_at = datetime.now(UTC).replace(tzinfo=None)
            _append_progress(
                session,
                job,
                "judgment",
                (
                    "DeepSeek 判断完成，已生成完整分析假设"
                    if not previous_judgment
                    else "DeepSeek 重估判断完成，已更新分析假设"
                ),
            )
            llm_calls = 1
            token_usage = {
                "input_tokens": result.token_usage.input_tokens,
                "cached_input_tokens": result.token_usage.cached_input_tokens,
                "output_tokens": result.token_usage.output_tokens,
                "reasoning_output_tokens": (
                    result.token_usage.reasoning_output_tokens
                ),
            }
            judgment_context = staging / "judgment" / "context_manifest.json"
            if judgment_context.is_file():
                _write_json(
                    staging / "context_manifest.json",
                    json.loads(judgment_context.read_text(encoding="utf-8")),
                )
        except JudgmentTaskBlocked as exc:
            if ai_run is not None:
                ai_run.status = "blocked"
                ai_run.finished_at = datetime.now(UTC).replace(tzinfo=None)
            judgment_status = "blocked"
            judgment_error = {
                "error_code": "judgment_task_blocked",
                "message": str(exc),
                "details": exc.payload,
            }
            llm_calls = 1
            _append_progress(
                session,
                job,
                "judgment",
                "DeepSeek 判断受阻，等待失败原因处理",
            )
        except Exception as exc:
            if ai_run is not None:
                ai_run.status = "failed"
                ai_run.finished_at = datetime.now(UTC).replace(tzinfo=None)
                ai_run.error_code = "judgment_execution_error"
                ai_run.error_json = {"message": str(exc)}
            judgment_status = "blocked"
            judgment_error = {
                "error_code": "judgment_execution_error",
                "message": str(exc),
            }
            llm_calls = 1
            _append_progress(
                session,
                job,
                "judgment",
                "DeepSeek 判断执行失败",
            )
    if judgment is None and judgment_status != "blocked":
        judgment_status = "awaiting_judgment"
    if judgment is not None:
        judgment = normalize_required_return_assumptions(
            judgment,
            packet_summary=packet_result.summary,
        )
        judgment = _normalize_stress_assumptions(
            judgment,
            packet_result.packet,
        )
        _write_json(staging / "llm_judgment.json", judgment)
        model_input_error = _model_input_error(judgment)
        if model_input_error is not None:
            return {
                "judgment_status": judgment_status,
                "judgment_forced": force_judgment,
                "judgment_affected_sections": judgment_affected_sections,
                "judgment_error": judgment_error,
                "model_status": "blocked",
                "model_errors": [model_input_error],
                "llm_calls": llm_calls,
                "token_usage": token_usage,
                "model_cache": {"computed": [], "reused": []},
            }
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
    _append_progress(
        session,
        job,
        "calculating",
        "分析判断已就绪，开始执行估值模型",
    )
    try:
        planned = plan_selected_models(packet_result.packet, judgment)
        model_results, trace, cache_stats = execute_models_cached(
            run_id=run_id,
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
    _append_progress(
        session,
        job,
        "assembling",
        "估值模型计算完成，开始组装数据卡",
    )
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
            "run_id": run_id,
            "calls": (
                [
                    {
                        "call_type": "judgment",
                        "model_name": judgment_model,
                        "model_version": judgment_model,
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
                run_id=run_id,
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
            run_id=run_id,
            model_results=model_results,
            registry_version=REGISTRY_VERSION,
        )
        card_assembly = assemble_valuation_card(
            run_id=run_id,
            packet=packet_result.packet,
            judgment=judgment,
            model_results=model_results,
            generated_at=datetime.now(ZoneInfo(settings.timezone)).isoformat(),
        )
    except (ModelPlanningError, CardAssemblyBlocked) as exc:
        errors = (
            exc.errors
            if isinstance(exc, ModelPlanningError)
            else [{"code": exc.code, "message": str(exc)}]
        )
        _write_json(staging / "card_assembly_errors.json", {"errors": errors})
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
        card_assembly.assembly_input,
    )
    _write_json(staging / "card.json", card_assembly.card)
    _write_json(
        staging / "validation_report.json",
        card_assembly.validation_report,
    )
    _append_progress(
        session,
        job,
        "validating",
        "估值数据卡已生成，完整性校验完成",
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
            if card_assembly.validation_report["status"] == "passed"
            else "blocked"
        ),
        "card_sha256": sha256_json(card_assembly.card),
    }


def _append_progress(
    session: Session,
    job: JobRun,
    phase: str,
    message: str,
) -> None:
    append_job_event(job, phase, message)
    session.commit()


def _classification_progress_message(
    result: AssetClassificationResult,
) -> str:
    path_label = {
        "stable": "稳定型",
        "cyclical": "周期型",
        "financial": "金融型",
        "etf": "ETF",
    }.get(result.path, result.path)
    if result.source == "fallback":
        return f"AI 分类不可用，已用规则兜底：{path_label}"
    if result.source == "cache":
        return f"沿用已有 AI 分类：{path_label}，开始构建估值输入包"
    if result.source == "system":
        return f"{path_label} 直接使用对应估值路径，开始构建估值输入包"
    return (
        f"AI 分类完成：{path_label}"
        f"（{result.confidence} 置信度），开始构建估值输入包"
    )


def _model_input_error(judgment: dict[str, Any]) -> dict[str, str] | None:
    selected_models = {
        str(item.get("model_id"))
        for item in judgment.get("model_selection", [])
        if isinstance(item, dict)
    }
    if "peg" not in selected_models:
        return None
    growth = next(
        (
            item
            for item in judgment.get("assumptions", [])
            if isinstance(item, dict) and item.get("key") == "growth_pct"
        ),
        None,
    )
    value = growth.get("value") if growth is not None else None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return {
            "error_code": "peg_growth_invalid",
            "message": "PEG 缺少可用的 growth_pct",
        }
    if float(value) <= 0:
        return {
            "error_code": "peg_growth_nonpositive",
            "message": (
                f"PEG 不适用于非正增长：growth_pct={float(value):.2f}%"
            ),
        }
    return None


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


def _pipeline_status(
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


def _normalize_stress_assumptions(
    judgment: dict[str, Any],
    packet: dict[str, Any],
) -> dict[str, Any]:
    facts = {
        str(fact["metric_code"]): fact
        for fact in packet.get("facts", [])
    }
    bps = facts.get("book_value_per_share", {}).get("value")
    price_a = facts.get("quote.price_a", {}).get("value")
    price_h = facts.get("quote.price_h", {}).get("value")
    hkd_cny = facts.get("macro.hkd_cny", {}).get("value")
    price_a_cny = (
        float(price_a) if isinstance(price_a, (int, float)) else None
    )
    price_h_cny = (
        float(price_h) * float(hkd_cny)
        if isinstance(price_h, (int, float))
        and isinstance(hkd_cny, (int, float))
        else None
    )
    prices = [
        price
        for price in (price_a_cny, price_h_cny)
        if price is not None
    ]
    if not prices:
        return judgment
    default_cap = min(prices) * 0.75
    updated = json.loads(json.dumps(judgment, ensure_ascii=False))
    for assumption in updated.get("assumptions", []):
        key = assumption.get("key")
        if key not in {"stress_price", "stress_price_h", "stress_value"}:
            continue
        if key == "stress_price_h" and price_h_cny is not None:
            cap = price_h_cny * 0.75
        elif key == "stress_price" and price_a_cny is not None:
            cap = price_a_cny * 0.75
        else:
            cap = default_cap
        value = assumption.get("value")
        unit = str(assumption.get("unit") or "").casefold()
        if (
            isinstance(value, (int, float))
            and any(marker in unit for marker in ("pb", "市净率", "倍pb"))
        ):
            if not isinstance(bps, (int, float)):
                raise ValueError(
                    "PB-based stress assumption requires book value per share"
                )
            assumption["value"] = float(value) * float(bps)
            assumption["unit"] = "CNY/股"
            assumption["reason"] = (
                str(assumption.get("reason") or "")
                + "；已将压力PB按每股净资产换算为压力价格"
            ).strip("；")
            value = assumption["value"]
        if isinstance(value, (int, float)) and float(value) > cap:
            assumption["value"] = round(cap, 4)
            assumption["reason"] = (
                str(assumption.get("reason") or "")
                + "；压力价格已限制在当前可交易价格之下"
            ).strip("；")
    return updated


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
        return {
            "packet": None,
            "judgment": None,
            "bundle_sha256": None,
            "run_id": None,
        }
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
            validate_current_contracts=False,
        )
    except PublicationError:
        return {
            "packet": None,
            "judgment": None,
            "bundle_sha256": None,
            "run_id": None,
        }
    return {
        "packet": verification.artifacts["valuation_packet"],
        "judgment": _normalize_previous_judgment(
            verification.artifacts["llm_judgment"]
        ),
        "bundle_sha256": verification.bundle_sha256,
        "run_id": previous_run.run_id,
    }


def _normalize_previous_judgment(
    judgment: dict[str, Any],
) -> dict[str, Any] | None:
    updated = copy.deepcopy(judgment)
    quality = updated.get("quality_judgment")
    if isinstance(quality, dict):
        quality.pop("gate_pass", None)
    try:
        validate_contract("llm_judgment_v1", updated)
    except Exception:
        return None
    return updated


def _pipeline_failure(
    settings: Settings,
    job: JobRun,
    *,
    error_code: str,
    message: str,
    instrument_id: int | None = None,
    supplemental: dict[str, Any] | None = None,
) -> dict[str, Any]:
    output_dir = settings.storage_root / "valuation_work" / f"job-{job.id}"
    output_dir.mkdir(parents=True, exist_ok=True)
    result = {
        "schema_version": "1.0",
        "job_id": job.id,
        "instrument_id": instrument_id,
        "status": "failed",
        "valuation_published": False,
        "ranking_modified": False,
        "error_code": error_code,
        "message": message,
        "supplemental_refresh": supplemental,
    }
    _write_json(output_dir / "run_failure.json", result)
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
