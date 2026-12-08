from __future__ import annotations

from collections.abc import Generator
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.data.listing_resolver import ListingCandidate
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import Instrument, JobRun, Listing, ValuationReport
from app.services import instruments as instrument_service


def test_create_instrument_queues_valuation(
    tmp_path: Path,
    monkeypatch,
) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'instruments.db'}")
    Base.metadata.create_all(engine)

    def override_db() -> Generator[Session, None, None]:
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr(
        instrument_service,
        "resolve_listing_by_name",
        lambda name, asset_type: [
            ListingCandidate(name, "A", "600000.SH", "CNY"),
            ListingCandidate(name, "H", "00939.HK", "HKD"),
        ],
    )
    try:
        client = TestClient(app)
        response = client.post(
            "/api/v1/instruments",
            json={"name": "测试银行", "code": "sh600036", "asset_type": "stock"},
        )
        assert response.status_code == 202
        payload = response.json()
        assert payload["market"] == "A"
        assert payload["code"] == "600036.SH"
        assert payload["status"] == "queued"
        assert payload["valuation_job_id"] != payload["job_id"]

        with Session(engine) as session:
            job = session.get(JobRun, payload["job_id"])
            assert job is not None
            assert job.job_type == "instrument_data_refresh"
            assert job.scope == f"instrument:{payload['instrument_id']}"
            assert job.details["instrument"] == "测试银行"
            valuation_job = session.get(JobRun, payload["valuation_job_id"])
            assert valuation_job is not None
            assert valuation_job.job_type == "valuation_refresh"
            assert valuation_job.details["valuation_kind"] == "initial"
            assert valuation_job.details["prior_report_count"] == 0

        duplicate = client.post(
            "/api/v1/instruments",
            json={"name": "另一银行", "code": "600036.SH", "asset_type": "stock"},
        )
        assert duplicate.status_code == 409

        etf = client.post(
            "/api/v1/instruments",
            json={"name": "测试ETF", "code": "510300", "asset_type": "etf"},
        )
        assert etf.status_code == 202
        assert etf.json()["market"] == "CN"
        assert etf.json()["code"] == "510300.SH"

        no_code = client.post(
            "/api/v1/instruments",
            json={"name": "仅名称标的", "asset_type": "stock"},
        )
        assert no_code.status_code == 202
        assert no_code.json()["code"] == "600000.SH"

        invalid = client.post(
            "/api/v1/instruments",
            json={"name": "无效代码", "code": "ABC", "asset_type": "stock"},
        )
        assert invalid.status_code == 422

        instrument_id = payload["instrument_id"]
        blocked = client.delete(f"/api/v1/instruments/{instrument_id}")
        assert blocked.status_code == 409
        assert "任务" in blocked.json()["detail"]["message"]

        with Session(engine) as session:
            job = session.get(JobRun, payload["job_id"])
            assert job is not None
            job.status = "failed"
            valuation_job = session.get(JobRun, payload["valuation_job_id"])
            assert valuation_job is not None
            valuation_job.status = "failed"
            session.commit()

        archived = client.delete(f"/api/v1/instruments/{instrument_id}")
        assert archived.status_code == 200
        assert archived.json()["status"] == "archived"
        assert archived.json()["archived_at"] is not None

        listed = client.get("/api/v1/instruments").json()["items"]
        archived_item = next(item for item in listed if item["id"] == instrument_id)
        assert archived_item["enabled"] is False
        assert archived_item["archive_reason"] == "手动移出标的库"
        assert archived_item["listings"][0]["enabled"] is False

        revaluation = client.post(f"/api/v1/instruments/{instrument_id}/revaluations")
        assert revaluation.status_code == 409

        restored = client.post(f"/api/v1/instruments/{instrument_id}/restore")
        assert restored.status_code == 200
        assert restored.json()["status"] == "active"
        assert restored.json()["archived_at"] is None

        client.delete(f"/api/v1/instruments/{instrument_id}")
        rejected_purge = client.delete(
            f"/api/v1/instruments/{instrument_id}/purge",
            params={"confirmation": "错误名称"},
        )
        assert rejected_purge.status_code == 409

        purged = client.delete(
            f"/api/v1/instruments/{instrument_id}/purge",
            params={"confirmation": "测试银行"},
        )
        assert purged.status_code == 200
        assert purged.json()["deleted_listings"] == 1
        assert purged.json()["deleted_jobs"] == 2
        with Session(engine) as session:
            assert session.get(JobRun, payload["job_id"]) is None
    finally:
        app.dependency_overrides.clear()


def test_empty_database_returns_empty_ranking(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'empty-ranking.db'}")
    Base.metadata.create_all(engine)

    def override_db() -> Generator[Session, None, None]:
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    try:
        response = TestClient(app).get(
            "/api/v1/rankings",
            params={"profile": "balanced"},
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["counts"]["all"] == 0
        assert payload["main_board"] == []
        assert payload["freshness"]["status"] == "empty"
    finally:
        app.dependency_overrides.clear()


def test_task_creation_rejects_instrument_without_listing(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'missing-listing.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as setup:
        instrument = Instrument(name="无代码标的")
        setup.add(instrument)
        setup.commit()
        instrument_id = instrument.id

    def override_db() -> Generator[Session, None, None]:
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    try:
        client = TestClient(app)
        revaluation = client.post(
            f"/api/v1/instruments/{instrument_id}/revaluations"
        )
        data_refresh = client.post(
            f"/api/v1/instruments/{instrument_id}/data-refreshes"
        )
        assert revaluation.status_code == 409
        assert data_refresh.status_code == 409
        assert "没有证券代码" in revaluation.json()["detail"]["message"]
    finally:
        app.dependency_overrides.clear()


def test_instrument_tasks_split_data_refresh_and_revaluation(
    tmp_path: Path,
) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'instrument-tasks.db'}")
    Base.metadata.create_all(engine)

    def override_db() -> Generator[Session, None, None]:
        with Session(engine) as session:
            yield session

    with Session(engine) as session:
        instrument = Instrument(
            name="任务拆分银行",
            asset_type="stock",
            path="financial",
        )
        session.add(instrument)
        session.flush()
        session.add(
            Listing(
                instrument_id=instrument.id,
                market="A",
                code="600036.SH",
                currency="CNY",
            )
        )
        session.commit()
        instrument_id = instrument.id

    app.dependency_overrides[get_db] = override_db
    try:
        client = TestClient(app)
        data_refresh = client.post(
            f"/api/v1/instruments/{instrument_id}/data-refreshes",
            headers={"Idempotency-Key": "data-refresh-test"},
        )
        assert data_refresh.status_code == 202
        data_job = data_refresh.json()
        assert data_job["job_type"] == "instrument_data_refresh"
        assert data_job["details"]["data_only"] is True

        with Session(engine) as session:
            session.add(
                ValuationReport(
                    instrument_id=instrument_id,
                    analysis_date=date(2026, 1, 1),
                    card_sha256="a" * 64,
                    status="published",
                )
            )
            session.commit()

        revaluation = client.post(
            f"/api/v1/instruments/{instrument_id}/revaluations",
            headers={"Idempotency-Key": "revaluation-test"},
        )
        assert revaluation.status_code == 202
        revaluation_job = revaluation.json()
        assert revaluation_job["job_type"] == "valuation_refresh"
        assert revaluation_job["details"]["data_policy"] == "refresh_evidence"
        assert revaluation_job["details"]["valuation_kind"] == "revaluation"
        assert revaluation_job["details"]["prior_report_count"] == 1
    finally:
        app.dependency_overrides.clear()
