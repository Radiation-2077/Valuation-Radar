from __future__ import annotations

from datetime import date
from pathlib import Path

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.data.hk_pb_history import ingest_hk_pb_history
from app.data.policies import RetryPolicy, SnapshotLimits
from app.db.base import Base
from app.models import (
    FactObservation,
    Instrument,
    SourceFetchAttempt,
    SourceSnapshot,
)

LIMITS = SnapshotLimits(
    max_response_bytes=100_000,
    max_decompressed_bytes=100_000,
    max_total_run_snapshot_bytes=300_000,
    snapshot_snippet_bytes=4096,
    snapshot_retention_days=365,
)
RETRY = RetryPolicy(max_attempts=1, backoff_seconds=())


def monthly_dates(count: int) -> list[date]:
    dates: list[date] = []
    year = 2023
    month = 1
    for _ in range(count):
        dates.append(date(year, month, 28))
        month += 1
        if month == 13:
            month = 1
            year += 1
    return dates


def handler_factory(
    *,
    price_count: int = 40,
    bps_success: bool = True,
) -> tuple[httpx.MockTransport, date]:
    dates = monthly_dates(price_count)
    as_of = dates[-1]

    def handler(request: httpx.Request) -> httpx.Response:
        if "web.ifzq.gtimg.cn" in str(request.url):
            rows = [
                [
                    observed.isoformat(),
                    str(40 + index),
                    str(40 + index),
                    str(41 + index),
                    str(39 + index),
                    "1000",
                ]
                for index, observed in enumerate(dates)
            ]
            return httpx.Response(
                200,
                json={"code": 0, "data": {"hk03968": {"month": rows}}},
            )
        if "api.frankfurter.dev" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "amount": 1,
                    "base": "HKD",
                    "rates": {
                        observed.isoformat(): {"CNY": 0.9}
                        for observed in dates
                    },
                },
            )
        if "datacenter-web.eastmoney.com" in str(request.url):
            assert request.url.params["reportName"] == "RPT_F10_FINANCE_MAINFINADATA"
            assert request.url.params["filter"] == '(SECURITY_CODE="600036")'
            return httpx.Response(
                200,
                json={
                    "success": bps_success,
                    "result": {
                        "data": [
                            {
                                "SECURITY_CODE": "600036",
                                "REPORT_DATE": "2022-12-31 00:00:00",
                                "NOTICE_DATE": "2022-12-31 00:00:00",
                                "BPS": 100,
                                "CURRENCY": "CNY",
                            }
                        ]
                    },
                },
            )
        raise AssertionError(f"unexpected URL: {request.url}")

    return httpx.MockTransport(handler), as_of


def test_hk_pb_history_derives_auditable_monthly_percentile(
    tmp_path: Path,
) -> None:
    transport, as_of = handler_factory()
    engine = create_engine(f"sqlite:///{tmp_path / 'hk-pb.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        instrument = Instrument(name="招商银行")
        session.add(instrument)
        session.flush()
        with httpx.Client(transport=transport) as client:
            result = ingest_hk_pb_history(
                session,
                storage_root=tmp_path,
                instrument_id=instrument.id,
                security_code="03968",
                bps_security_code="600036",
                run_id="run:hk-pb",
                market="H",
                limits=LIMITS,
                retry_policy=RETRY,
                as_of=as_of,
                client=client,
            )
        session.commit()
        assert result.status == "accepted"
        assert result.sample_size == 40
        assert result.latest_percentile == pytest.approx(100)
        assert len(result.attempt_ids) == 3
        assert len(result.snapshot_ids) == 3
        assert session.query(SourceFetchAttempt).count() == 3
        assert session.query(SourceSnapshot).count() == 3
        facts = session.scalars(
            select(FactObservation).order_by(FactObservation.id)
        ).all()
        assert len(facts) == 80
        latest = next(
            fact
            for fact in reversed(facts)
            if fact.metric_code == "valuation.h.pb_percentile"
        )
        assert latest.period_end == as_of
        assert latest.numeric_value == pytest.approx(100)
        assert latest.metadata_json["method"] == (
            "monthly_close_times_hkd_cny_div_notice_visible_bps"
        )
        assert latest.metadata_json["sample_size"] == 40
        assert latest.metadata_json["series_sha256"]
        assert latest.metadata_json["fx_snapshot_id"]
        assert latest.metadata_json["bps_snapshot_id"]


def test_hk_pb_history_rejects_schema_drift_with_attempts(
    tmp_path: Path,
) -> None:
    transport, as_of = handler_factory(bps_success=False)
    engine = create_engine(f"sqlite:///{tmp_path / 'hk-pb-fail.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        instrument = Instrument(name="招商银行")
        session.add(instrument)
        session.flush()
        with httpx.Client(transport=transport) as client:
            result = ingest_hk_pb_history(
                session,
                storage_root=tmp_path,
                instrument_id=instrument.id,
                security_code="03968",
                bps_security_code="600036",
                run_id="run:hk-pb-fail",
                market="H",
                limits=LIMITS,
                retry_policy=RETRY,
                as_of=as_of,
                client=client,
            )
        session.commit()
        assert result.status == "blocked"
        assert result.facts == []
        assert result.error_code == "response_schema_changed"
        attempts = session.scalars(select(SourceFetchAttempt)).all()
        assert len(attempts) == 3
        assert any(
            attempt.adapter_id == "eastmoney.bps_history"
            and attempt.error_code == "response_schema_changed"
            for attempt in attempts
        )


def test_hk_pb_history_requires_enough_monthly_samples(
    tmp_path: Path,
) -> None:
    transport, as_of = handler_factory(price_count=12)
    engine = create_engine(f"sqlite:///{tmp_path / 'hk-pb-short.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        instrument = Instrument(name="招商银行")
        session.add(instrument)
        session.flush()
        with httpx.Client(transport=transport) as client:
            result = ingest_hk_pb_history(
                session,
                storage_root=tmp_path,
                instrument_id=instrument.id,
                security_code="03968",
                bps_security_code="600036",
                run_id="run:hk-pb-short",
                market="H",
                limits=LIMITS,
                retry_policy=RETRY,
                as_of=as_of,
                client=client,
            )
        assert result.status == "blocked"
        assert result.error_code == "incomplete_batch"
        assert result.sample_size == 12
