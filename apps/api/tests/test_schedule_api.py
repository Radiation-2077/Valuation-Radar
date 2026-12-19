from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Thread
from time import sleep

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import AiRun, Instrument, JobRun, ScheduleSetting
from app.services.job_lifecycle import (
    accumulate_execution_seconds,
    recover_interrupted_jobs,
)


def test_schedule_and_manual_job_api(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'api.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as setup:
        setup.add(ScheduleSetting(enabled=True, run_time="18:30"))
        setup.commit()

    def override_db() -> Generator[Session, None, None]:
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    try:
        client = TestClient(app)
        schedule = client.get("/api/v1/schedule")
        assert schedule.status_code == 200
        assert schedule.json()["frequency"] == "trading_daily"

        patched = client.patch(
            "/api/v1/schedule",
            json={"enabled": False, "run_time": "19:15", "calendar_mode": "CN"},
        )
        assert patched.status_code == 200
        assert patched.json()["enabled"] is False
        assert patched.json()["run_time"] == "19:15"
        assert patched.json()["next_run_at"] is None

        created = client.post(
            "/api/v1/jobs",
            json={"job_type": "market_refresh", "scope": "all"},
            headers={"Idempotency-Key": "test-manual-job"},
        )
        assert created.status_code == 202
        assert created.json()["status"] == "queued"

        duplicate = client.post(
            "/api/v1/jobs",
            json={"job_type": "market_refresh", "scope": "all"},
            headers={"Idempotency-Key": "test-manual-job"},
        )
        assert duplicate.json()["id"] == created.json()["id"]

        jobs = client.get("/api/v1/jobs")
        assert jobs.status_code == 200
        assert jobs.json()["items"][0]["id"] == created.json()["id"]
        assert jobs.json()["total"] == 1
        assert jobs.json()["limit"] == 20
        assert jobs.json()["offset"] == 0

        second_page = client.get("/api/v1/jobs?limit=1&offset=1")
        assert second_page.status_code == 200
        assert second_page.json()["items"] == []
        assert second_page.json()["total"] == 1
    finally:
        app.dependency_overrides.clear()


def test_resume_interrupted_valuation_job(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'resume-job.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as setup:
        instrument = Instrument(name="香港证券ETF", asset_type="etf")
        setup.add(instrument)
        setup.flush()
        job = JobRun(
            job_type="valuation_refresh",
            trigger="manual",
            scope=f"instrument:{instrument.id}",
            status="interrupted",
            phase="interrupted",
            idempotency_key="resume-interrupted-job",
            error="服务重启导致任务中断",
            details={
                "instrument": instrument.name,
                "failed_phase": "valuing",
                "errors": ["服务重启导致任务中断"],
                "execution_seconds": 45.0,
                "resume_count": 2,
                "debug_events": [
                    {
                        "at": "2026-10-22T01:00:00.000Z",
                        "phase": "judging",
                        "message": "上一次运行记录",
                    }
                ],
            },
        )
        setup.add(job)
        setup.flush()
        setup.add(
            AiRun(
                job_id=job.id,
                instrument_id=instrument.id,
                status="interrupted",
                model_name="deepseek-flash",
            )
        )
        setup.commit()
        job_id = job.id

    def override_db() -> Generator[Session, None, None]:
        with Session(engine) as session:
            yield session

    settings = Settings(storage_root=tmp_path / "storage")
    app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr("app.api.v1.router.get_settings", lambda: settings)
    try:
        client = TestClient(app)
        resumed = client.post(f"/api/v1/jobs/{job_id}/resume")
        assert resumed.status_code == 202
        payload = resumed.json()
        assert payload["status"] == "queued"
        assert payload["phase"] == "queued"
        assert payload["error"] == ""
        assert "resume_count" not in payload["details"]
        assert "execution_seconds" not in payload["details"]
        assert "errors" not in payload["details"]
        assert "failed_phase" not in payload["details"]
        assert len(payload["details"]["debug_events"]) == 1
        assert payload["details"]["debug_events"][-1]["message"] == (
            "任务已重新开始，等待 worker 执行"
        )
        with Session(engine) as probe:
            assert (
                probe.query(AiRun).filter_by(job_id=job_id).count()
                == 0
            )
    finally:
        app.dependency_overrides.clear()


def test_resume_blocked_valuation_job(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'resume-blocked-job.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as setup:
        instrument = Instrument(name="阻断恢复标的")
        setup.add(instrument)
        setup.flush()
        job = JobRun(
            job_type="valuation_refresh",
            trigger="manual",
            scope=f"instrument:{instrument.id}",
            status="blocked",
            phase="blocked",
            idempotency_key="resume-blocked-job",
            error="本次行情未取得",
            error_code="incomplete_batch",
            error_json={
                "error_code": "incomplete_batch",
                "message": "本次行情未取得",
                "attempt_ids": [1, 2],
            },
            details={
                "instrument": instrument.name,
                "error_code": "incomplete_batch",
                "attempt_ids": [1, 2],
                "execution_seconds": 80.0,
                "resume_count": 3,
                "debug_events": [
                    {
                        "at": "2026-10-22T01:00:00.000Z",
                        "phase": "blocked",
                        "message": "上一次运行记录",
                    }
                ],
            },
        )
        setup.add(job)
        setup.commit()
        job_id = job.id

    def override_db() -> Generator[Session, None, None]:
        with Session(engine) as session:
            yield session

    settings = Settings(storage_root=tmp_path / "storage")
    app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr("app.api.v1.router.get_settings", lambda: settings)
    try:
        client = TestClient(app)
        blocked = client.get(f"/api/v1/jobs/{job_id}")
        assert blocked.status_code == 200
        assert blocked.json()["error_code"] == "incomplete_batch"
        assert blocked.json()["error_json"]["attempt_ids"] == [1, 2]

        resumed = client.post(f"/api/v1/jobs/{job_id}/resume")
        assert resumed.status_code == 202
        payload = resumed.json()
        assert payload["status"] == "queued"
        assert payload["phase"] == "queued"
        assert payload["error"] == ""
        assert "resume_count" not in payload["details"]
        assert "execution_seconds" not in payload["details"]
        assert "error_code" not in payload["details"]
    finally:
        app.dependency_overrides.clear()


def test_delete_running_job_waits_for_worker_termination(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'delete-running-job.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as setup:
        instrument = Instrument(name="删除测试标的")
        setup.add(instrument)
        setup.flush()
        job = JobRun(
            job_type="valuation_refresh",
            trigger="manual",
            scope=f"instrument:{instrument.id}",
            status="running",
            phase="valuing",
            idempotency_key="delete-running-job",
            started_at=datetime.now(UTC).replace(tzinfo=None),
            details={"instrument": instrument.name},
        )
        setup.add(job)
        setup.flush()
        setup.add(
            AiRun(
                job_id=job.id,
                instrument_id=instrument.id,
                status="running",
            )
        )
        setup.commit()
        job_id = job.id

    def finish_worker_termination() -> None:
        sleep(0.2)
        with Session(engine) as session:
            running = session.get(JobRun, job_id)
            assert running is not None
            running.status = "cancelled"
            running.phase = "cancelled"
            session.commit()

    def override_db() -> Generator[Session, None, None]:
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    worker_thread = Thread(target=finish_worker_termination)
    try:
        worker_thread.start()
        client = TestClient(app)
        deleted = client.delete(f"/api/v1/jobs/{job_id}")
        assert deleted.status_code == 200
        assert deleted.json() == {
            "job_id": job_id,
            "deleted": True,
            "terminated": True,
        }
        assert client.get(f"/api/v1/jobs/{job_id}").status_code == 404
    finally:
        worker_thread.join()
        app.dependency_overrides.clear()


def test_recover_running_jobs_after_worker_restart(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'recover-jobs.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        instrument = Instrument(name="中断测试标的")
        session.add(instrument)
        session.flush()
        job = JobRun(
            job_type="valuation_refresh",
            trigger="manual",
            scope=f"instrument:{instrument.id}",
            status="running",
            phase="valuing",
            idempotency_key="recover-running-job",
            started_at=datetime.now(UTC).replace(tzinfo=None)
            - timedelta(seconds=20),
            details={"instrument": instrument.name},
        )
        session.add(job)
        session.flush()
        session.add(
            AiRun(
                job_id=job.id,
                instrument_id=instrument.id,
                status="running",
                metadata_json={"provider": "deepseek"},
            )
        )
        session.commit()

        assert recover_interrupted_jobs(session) == 1
        session.refresh(job)
        assert job.status == "interrupted"
        assert job.phase == "interrupted"
        assert job.details["failed_phase"] == "valuing"
        assert job.details["interruption_kind"] == "service_restart"
        assert job.details["execution_seconds"] >= 19
        assert job.details["debug_events"][-1]["phase"] == "interrupted"
        ai_run = session.query(AiRun).filter_by(job_id=job.id).one()
        assert ai_run.status == "interrupted"
        assert ai_run.finished_at is not None


def test_execution_time_accumulates_across_attempts() -> None:
    now = datetime.now(UTC).replace(tzinfo=None)
    job = JobRun(
        job_type="valuation_refresh",
        trigger="manual",
        scope="instrument:1",
        status="running",
        phase="valuing",
        idempotency_key="cumulative-execution-job",
        started_at=now - timedelta(seconds=15),
        details={"execution_seconds": 20},
    )

    assert accumulate_execution_seconds(job, now) >= 34
    job.started_at = now - timedelta(seconds=10)
    assert accumulate_execution_seconds(job, now) >= 44
    assert job.details["execution_seconds"] >= 44


def test_manual_review_endpoints_are_removed(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'review-removed.db'}")
    Base.metadata.create_all(engine)

    def override_db() -> Generator[Session, None, None]:
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    try:
        client = TestClient(app)
        assert client.get("/api/v1/reviews").status_code == 404
        assert client.get("/api/v1/reviews/rejected").status_code == 404
        assert client.post("/api/v1/reviews/1/approve").status_code == 404
        assert client.post("/api/v1/reviews/1/reject").status_code == 404
        assert client.delete("/api/v1/reviews/1").status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_job_debug_and_clear_history(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'jobs-api.db'}")
    Base.metadata.create_all(engine)
    storage = tmp_path / "storage"
    storage.mkdir()
    settings = Settings(storage_root=storage)

    with Session(engine) as setup:
        instrument = Instrument(name="调试标的")
        active = JobRun(
            job_type="market_refresh",
            trigger="manual",
            scope="all",
            status="running",
            phase="fetching",
            idempotency_key="active-job",
        )
        debug_job = JobRun(
            job_type="valuation_refresh",
            trigger="manual",
            scope="instrument:1",
            status="failed",
            phase="validating",
            idempotency_key="debug-job",
            error="候选校验失败",
            details={
                "debug_events": [
                    {
                        "at": "2026-10-22T01:00:00.000Z",
                        "phase": "valuing",
                        "message": "DeepSeek 开始分析业务质量与估值假设",
                    }
                ]
            },
        )
        setup.add_all([instrument, active, debug_job])
        setup.flush()
        setup.add(
            AiRun(
                job_id=debug_job.id,
                instrument_id=instrument.id,
                status="rejected",
                model="deepseek-flash",
                model_name="deepseek-flash",
                cli_version="",
                exit_code=2,
                prompt_path=str(storage / "prompt.md"),
                output_path=str(storage / "manifest.json"),
                stderr="候选校验失败",
                input_tokens=1200,
                cached_input_tokens=900,
                output_tokens=80,
                metadata_json={
                    "provider": "deepseek",
                    "endpoint": "chat/completions",
                    "reasoning_output_tokens": 20,
                },
                started_at=datetime.now(UTC).replace(tzinfo=None),
                finished_at=datetime.now(UTC).replace(tzinfo=None),
            )
        )
        setup.commit()
        debug_job_id = debug_job.id
        active_job_id = active.id

    def override_db() -> Generator[Session, None, None]:
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr("app.api.v1.router.get_settings", lambda: settings)
    try:
        client = TestClient(app)

        blocked = client.delete("/api/v1/jobs")
        assert blocked.status_code == 409
        assert "不能清除" in blocked.json()["detail"]["message"]

        debug = client.get(f"/api/v1/jobs/{debug_job_id}/debug")
        assert debug.status_code == 200
        payload = debug.json()
        assert payload["events"][0]["message"] == "DeepSeek 开始分析业务质量与估值假设"
        assert payload["current_action"] == "正在执行数据卡完整性校验"
        assert any(
            item["message"] == "DeepSeek API 请求已发送 · POST /chat/completions · deepseek-flash"
            for item in payload["ai_events"]
        )
        assert any(
            item["message"] == "判断结果未通过本地校验"
            for item in payload["ai_events"]
        )
        assert "stdout" not in payload
        assert "stderr" not in payload
        assert payload["ai_runs"][0]["model"] == "deepseek-flash"
        assert payload["ai_runs"][0]["exit_code"] == 2
        assert payload["ai_runs"][0]["token_usage"] == {
            "input_tokens": 1200,
            "cached_input_tokens": 900,
            "output_tokens": 80,
            "reasoning_output_tokens": 20,
        }
        assert payload["ai_runs"][0]["cost_estimate"] is not None

        with Session(engine) as session:
            active = session.get(JobRun, active_job_id)
            assert active is not None
            active.status = "failed"
            active.phase = "failed"
            session.commit()

        cleared = client.delete("/api/v1/jobs")
        assert cleared.status_code == 200
        assert cleared.json()["deleted"] == 2
        assert client.get("/api/v1/jobs").json()["items"] == []
    finally:
        app.dependency_overrides.clear()
