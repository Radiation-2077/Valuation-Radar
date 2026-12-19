from __future__ import annotations

import shutil
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import AiRun, Instrument, JobRun
from app.services.job_events import append_job_event

RESUMABLE_VALUATION_STATUSES = frozenset(
    {"failed", "blocked", "cancelled", "interrupted"}
)


def accumulate_execution_seconds(job: JobRun, ended_at: datetime | None = None) -> float:
    details = dict(job.details or {})
    previous = details.get("execution_seconds")
    total = (
        float(previous)
        if isinstance(previous, (int, float))
        else 0.0
    )
    if job.started_at is not None:
        end = ended_at or datetime.now(UTC).replace(tzinfo=None)
        total += max((end - job.started_at).total_seconds(), 0)
    details["execution_seconds"] = round(total, 3)
    job.details = details
    return total


def recover_interrupted_jobs(session: Session) -> int:
    """Close jobs left running by a previous worker process."""
    jobs = session.scalars(
        select(JobRun).where(JobRun.status == "running")
    ).all()
    if not jobs:
        return 0

    now = datetime.now(UTC).replace(tzinfo=None)
    for job in jobs:
        previous_phase = job.phase
        accumulate_execution_seconds(job, now)
        message = "服务重启时任务仍在执行，已停止；可恢复后继续"
        job.status = "interrupted"
        job.phase = "interrupted"
        job.error = message
        job.finished_at = now
        job.details = {
            **(job.details or {}),
            "failed_phase": previous_phase,
            "interruption_kind": "service_restart",
            "interrupted_at": now.isoformat(timespec="milliseconds") + "Z",
        }
        append_job_event(job, "interrupted", message)

        ai_runs = session.scalars(
            select(AiRun).where(
                AiRun.job_id == job.id,
                AiRun.status == "running",
            )
        ).all()
        for run in ai_runs:
            run.status = "interrupted"
            run.finished_at = now
            run.stderr = f"{run.stderr}\n{message}".strip()

    session.commit()
    return len(jobs)


def resume_valuation_job(
    session: Session,
    job: JobRun,
    *,
    storage_root: Path | None = None,
) -> JobRun:
    if job.job_type != "valuation_refresh":
        raise ValueError("只有估值任务支持恢复")
    if job.status not in RESUMABLE_VALUATION_STATUSES:
        raise ValueError("当前任务状态不能恢复")

    prefix, _, value = job.scope.partition(":")
    if prefix != "instrument" or not value.isdigit():
        raise ValueError("估值任务缺少有效的标的")
    instrument = session.get(Instrument, int(value))
    if instrument is None:
        raise LookupError("估值标的已不存在")
    if instrument.archived_at is not None:
        raise ValueError("标的已归档，请先恢复标的")

    active = session.scalar(
        select(JobRun)
        .where(
            JobRun.scope == job.scope,
            JobRun.status.in_(("queued", "running", "cancelling")),
            JobRun.id != job.id,
        )
        .limit(1)
    )
    if active is not None:
        raise RuntimeError(f"该标的已有任务 #{active.id} 正在排队或执行")

    previous_details = dict(job.details or {})
    details = {
        key: previous_details[key]
        for key in ("instrument", "valuation_kind", "prior_report_count")
        if key in previous_details
    }
    details["instrument"] = (
        details.get("instrument") or instrument.name
    )
    details["data_policy"] = "refresh_evidence"
    details["debug_events"] = []
    now = datetime.now(UTC).replace(tzinfo=None)

    job.status = "queued"
    job.phase = "queued"
    job.scheduled_for = now
    job.started_at = None
    job.finished_at = None
    job.error = ""
    job.error_code = None
    job.error_json = None
    job.created_at = now
    job.related_valuation_run_id = None
    job.details = details
    session.execute(delete(AiRun).where(AiRun.job_id == job.id))
    if storage_root is not None:
        work_root = (storage_root / "valuation_work").resolve()
        target = (work_root / f"job-{job.id}").resolve()
        if target.parent == work_root and target.is_dir():
            shutil.rmtree(target)
    append_job_event(job, "queued", "任务已重新开始，等待 worker 执行")
    session.commit()
    session.refresh(job)
    return job
