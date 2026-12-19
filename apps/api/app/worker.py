from __future__ import annotations

import argparse
import json
import time
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.session import SessionLocal
from app.models import JobRun
from app.services.instrument_data import refresh_instrument_data
from app.services.job_events import append_job_event
from app.services.job_lifecycle import (
    accumulate_execution_seconds,
    recover_interrupted_jobs,
)
from app.services.pipeline import run_valuation
from app.services.refresh import RefreshSummary, refresh_market_data
from app.services.schedule import queue_job, scheduler_tick
from app.services.valuation_errors import (
    ValuationBlocked,
    humanize_valuation_error,
)


def process_next_job() -> bool:
    with SessionLocal() as session:
        settings = get_settings()
        job = session.scalar(
            select(JobRun)
            .where(JobRun.status == "queued")
            .order_by(JobRun.id)
            .limit(1)
        )
        if job is None:
            return False
        job_id = job.id
        current_phase = "valuing" if job.job_type == "valuation_refresh" else "fetching"
        details: dict[str, Any] = {}
        job.status = "running"
        append_job_event(job, current_phase, "任务开始执行")
        job.started_at = datetime.now(UTC).replace(tzinfo=None)
        session.commit()

        def update_phase(phase: str) -> None:
            nonlocal current_phase
            current_phase = phase
            live = session.get(JobRun, job_id)
            if live is None or live.status == "cancelled":
                return
            if live.phase != phase:
                append_job_event(live, phase, _phase_message(phase))
            live.details = {**live.details, **details}
            session.commit()

        try:
            if job.job_type == "instrument_data_refresh":
                instrument_summary = refresh_instrument_data(
                    session,
                    settings=settings,
                    instrument_id=_instrument_id(job.scope),
                    run_id=f"instrument-data:{job_id}",
                    on_phase=update_phase,
                )
                details = instrument_summary
                job.status = instrument_summary["status"]
                job.details = {**job.details, **details}
                append_job_event(
                    job,
                    "completed" if job.status == "succeeded" else "partial",
                    (
                        "标的资料更新完成"
                        if job.status == "succeeded"
                        else "标的资料仅部分更新，请查看来源状态"
                    ),
                )
            elif job.job_type == "market_refresh":
                market_summary = refresh_market_data(
                    session,
                    settings,
                    on_phase=update_phase,
                    run_id=f"market-refresh:{job_id}",
                )
                details = _market_refresh_details(market_summary)
                if market_summary.quotes_fetched == 0:
                    current_phase = "fetching"
                    diagnostic = (
                        "；".join(market_summary.quote_errors)
                        or "行情源未返回有效报价"
                    )
                    raise RuntimeError(f"本轮没有取得任何有效行情：{diagnostic}")
                update_phase("finalizing")
                job.status = (
                    "partial" if market_summary.quote_errors else "succeeded"
                )
                job.details = {**job.details, **details}
                append_job_event(job, "completed", "任务完成")
            elif job.job_type == "valuation_refresh":
                report = run_valuation(
                    session,
                    job,
                    settings,
                    data_policy=str(
                        (job.details or {}).get(
                            "data_policy",
                            "stored_snapshot",
                        )
                    ),
                )
                completed_job = session.get(JobRun, job_id)
                if completed_job is None:
                    raise RuntimeError(f"估值任务 {job_id} 不存在")
                job = completed_job
                job.status = "succeeded"
                details = {
                    "report_id": report.id,
                    "instrument": report.instrument.name,
                    "published": report.status == "published",
                    "ranking_modified": bool(
                        (job.details or {})
                        .get("valuation_pipeline", {})
                        .get("ranking_modified")
                    ),
                }
                job.details = {**job.details, **details}
            else:
                raise ValueError(f"暂不支持任务类型：{job.job_type}")
            job.finished_at = datetime.now(UTC).replace(tzinfo=None)
            accumulate_execution_seconds(job, job.finished_at)
            session.commit()
            print(json.dumps({"job_id": job_id, **details}, ensure_ascii=False), flush=True)
        except ValuationBlocked as exc:
            session.rollback()
            blocked = session.get(JobRun, job_id)
            if blocked is not None:
                retry_job = _queue_valuation_retry(
                    session,
                    blocked,
                    exc,
                    settings,
                )
                failed_phase = (
                    blocked.phase
                    if job.job_type == "valuation_refresh"
                    and blocked.phase != "queued"
                    else current_phase
                )
                blocked.status = "blocked"
                blocked.phase = "blocked"
                friendly_error = humanize_valuation_error(
                    str(exc),
                    exc.error_code,
                )
                blocked.error = (
                    f"{friendly_error}；已自动创建重试任务 #{retry_job.id}"
                    if retry_job is not None
                    else friendly_error
                )
                blocked.error_code = exc.error_code
                blocked.error_json = {
                    "error_code": exc.error_code,
                    "message": str(exc),
                    **exc.details,
                }
                blocked.details = {
                    **blocked.details,
                    **exc.details,
                    "failed_phase": failed_phase,
                    "error_code": exc.error_code,
                }
                append_job_event(
                    blocked,
                    "blocked",
                    (
                        f"数据不完整，已创建自动重试任务 #{retry_job.id}"
                        if retry_job is not None
                        else f"任务受阻：{friendly_error}"
                    ),
                )
                blocked.finished_at = datetime.now(UTC).replace(tzinfo=None)
                accumulate_execution_seconds(blocked, blocked.finished_at)
                session.commit()
            print(f"job {job_id} blocked: {exc}", flush=True)
        except Exception as exc:
            session.rollback()
            failed = session.get(JobRun, job_id)
            if failed is not None and failed.status not in {"cancelled", "cancelling"}:
                failed_phase = (
                    failed.phase
                    if job.job_type == "valuation_refresh"
                    and failed.phase != "queued"
                    else current_phase
                )
                failed.status = "failed"
                failed.phase = failed_phase
                friendly_error = humanize_valuation_error(
                    str(exc),
                    "internal_error",
                )
                failed.error = friendly_error
                failed.error_code = "internal_error"
                failed.error_json = {
                    "error_code": "internal_error",
                    "message": str(exc),
                }
                errors = details.get("errors")
                detail_errors = list(errors) if isinstance(errors, list) else []
                if str(exc) not in detail_errors:
                    detail_errors.append(str(exc))
                failed.details = {
                    **failed.details,
                    **details,
                    "failed_phase": failed_phase,
                    "errors": detail_errors,
                }
                append_job_event(
                    failed,
                    failed_phase,
                    f"任务失败：{friendly_error}",
                )
                failed.finished_at = datetime.now(UTC).replace(tzinfo=None)
                accumulate_execution_seconds(failed, failed.finished_at)
                session.commit()
            print(f"job {job_id} failed: {exc}", flush=True)
        return True


def _market_refresh_details(summary: RefreshSummary) -> dict[str, Any]:
    return {
        "listings": summary.listings,
        "quotes_fetched": summary.quotes_fetched,
        "quotes_saved": summary.quotes_saved,
        "quotes_unchanged": summary.quotes_unchanged,
        "macro_observations": summary.macro_observations,
        "ranking_runs": summary.ranking_runs,
        "ranking_reused": summary.ranking_reused,
        "latest_quote_at": (
            summary.latest_quote_at.isoformat() if summary.latest_quote_at else None
        ),
        "errors": summary.quote_errors,
        "quote_warnings": summary.quote_warnings,
        "macro_warnings": summary.macro_warnings,
        "attempt_ids": summary.attempt_ids,
    }


DATA_RETRY_ERROR_CODES = frozenset(
    {
        "business_evidence_missing",
        "content_decode_error",
        "empty_response",
        "html_error_page",
        "incomplete_batch",
        "missing_required_fact",
        "packet_error",
        "response_schema_changed",
        "snapshot_integrity_error",
        "source_timeout",
        "stale_data",
        "transport_error",
    }
)


def _queue_valuation_retry(
    session: Session,
    job: JobRun,
    exc: ValuationBlocked,
    settings: Settings,
) -> JobRun | None:
    if job.job_type != "valuation_refresh" or not _is_retryable_data_block(exc):
        return None
    details = dict(job.details or {})
    retry_attempt = int(details.get("retry_attempt") or 0) + 1
    if retry_attempt > settings.valuation_auto_retry_attempts:
        return None
    root_job_id = int(details.get("retry_root_job_id") or job.id)
    retry_details = {
        key: value
        for key, value in details.items()
        if key
        not in {
            "artifact_dir",
            "debug_events",
            "error_code",
            "errors",
            "failed_phase",
            "judgment_error",
            "pipeline_status",
            "report_id",
            "valuation_pipeline",
            "valuation_run_id",
        }
    }
    retry_job, _ = queue_job(
        session,
        job_type=job.job_type,
        trigger=job.trigger,
        scope=job.scope,
        scheduled_for=datetime.now(UTC).replace(tzinfo=None),
        idempotency_key=f"auto-retry:{root_job_id}:{retry_attempt}:{uuid4()}",
    )
    retry_job.details = {
        **retry_details,
        "data_policy": "refresh_evidence",
        "retry_of_job_id": job.id,
        "retry_root_job_id": root_job_id,
        "retry_attempt": retry_attempt,
        "auto_retry_limit": settings.valuation_auto_retry_attempts,
        "auto_retry_reason": str(exc),
    }
    append_job_event(
        retry_job,
        "queued",
        (
            f"由任务 #{job.id} 自动创建，"
            f"第 {retry_attempt} 次数据重试"
        ),
    )
    session.flush()
    return retry_job


def _is_retryable_data_block(exc: ValuationBlocked) -> bool:
    codes = {exc.error_code}
    for key in ("errors", "blocking_errors"):
        items = exc.details.get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict) and isinstance(item.get("error_code"), str):
                codes.add(item["error_code"])
    return bool(codes & DATA_RETRY_ERROR_CODES)


def _phase_message(phase: str) -> str:
    messages = {
        "preparing": "校验标的与运行约束",
        "loading_evidence": "读取业务、行情与宏观证据",
        "building_packet": "构建估值输入包",
        "valuing": "分析业务质量与估值假设",
        "judgment": "AI 分析判断",
        "calculating": "执行估值模型",
        "assembling": "组装估值数据卡",
        "validating": "执行完整性校验",
        "retrying_data": "自动重新抓取证据",
        "fetching": "开始抓取最新行情",
        "saving_quotes": "写入行情快照并执行时间戳去重",
        "loading_macro": "更新宏观缓存",
        "rebuilding_ranking": "行情或宏观发生变化，重算排名",
        "finalizing": "整理任务结果",
    }
    return messages.get(phase, phase)


def _instrument_id(scope: str) -> int:
    prefix, _, value = scope.partition(":")
    if prefix != "instrument":
        raise ValueError(f"无效的标的范围：{scope}")
    try:
        return int(value)
    except ValueError as exc:
        raise ValueError(f"无效的标的范围：{scope}") from exc


def run_worker(poll_seconds: float = 3.0) -> None:
    print("valuation worker started", flush=True)
    with SessionLocal() as session:
        recovered = recover_interrupted_jobs(session)
    if recovered:
        print(f"marked {recovered} interrupted jobs for recovery", flush=True)
    while True:
        if not process_next_job():
            time.sleep(poll_seconds)


def run_scheduler(poll_seconds: float = 20.0) -> None:
    print("valuation scheduler started", flush=True)
    while True:
        with SessionLocal() as session:
            job = scheduler_tick(session)
            if job is not None:
                session.commit()
                print(f"queued scheduled refresh: {job.id}", flush=True)
        time.sleep(poll_seconds)


def main() -> None:
    parser = argparse.ArgumentParser(prog="valuation-worker")
    parser.add_argument("role", choices=("worker", "scheduler"))
    args = parser.parse_args()
    if args.role == "worker":
        run_worker()
    else:
        run_scheduler()


if __name__ == "__main__":
    main()
