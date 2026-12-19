from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.data.macro_sources import (
    _fetch_china_10y,
    _fetch_fred_us10,
    refresh_macro_observations,
)
from app.data.packet.builder import _macro_packet_facts
from app.data.policies import RetryPolicy, SnapshotLimits
from app.db.base import Base
from app.models import MacroObservation, SourceFetchAttempt, SourceSnapshot

LIMITS = SnapshotLimits(
    max_response_bytes=100_000,
    max_decompressed_bytes=100_000,
    max_total_run_snapshot_bytes=300_000,
    snapshot_snippet_bytes=4096,
    snapshot_retention_days=365,
)


def test_china_bond_uses_recent_business_day_on_weekend() -> None:
    requested_dates: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        work_date = request.url.params.get("workTime")
        requested_dates.append(work_date)
        assert work_date == ""
        return httpx.Response(
            200,
            text="<table><tr><td>10.0y</td><td>1.56</td></tr></table>",
            headers={"content-type": "text/html; charset=utf-8"},
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = _fetch_china_10y(
            client,
            as_of=date(2026, 12, 6),
            max_age_days=10,
        )

    assert result.error_code is None
    assert result.observed_at == date(2026, 12, 4)
    assert result.items == [("rf_cny", 1.56, "%")]
    assert requested_dates == [""]


def test_us_10y_falls_back_to_treasury_when_fred_is_denied() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "fred.stlouisfed.org" in str(request.url):
            return httpx.Response(403, content=b"denied")
        if "home.treasury.gov" in str(request.url):
            return httpx.Response(
                200,
                text=(
                    'Date,"1 Yr","10 Yr","30 Yr"\n'
                    "12/18/2026,4.74,4.98,5.37\n"
                    "12/17/2026,4.73,4.99,5.38\n"
                ),
                headers={"content-type": "text/csv"},
            )
        raise AssertionError(f"unexpected URL: {request.url}")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = _fetch_fred_us10(
            client,
            as_of=date(2026, 12, 19),
            max_age_days=10,
        )

    assert result.error_code is None
    assert result.provider == "us_treasury"
    assert result.source == "us_treasury.dgs10"
    assert result.observed_at == date(2026, 12, 18)
    assert result.items == [("rf_usd", 4.98, "%")]


def test_macro_sources_persist_cn_us_rates_and_fx(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "yield.chinabond.com.cn" in str(request.url):
            return httpx.Response(
                200,
                text=(
                    "<table><tr><td>1.0y</td><td>1.17</td></tr>"
                    "<tr><td>10.0y</td><td>1.56</td></tr></table>"
                ),
                headers={"content-type": "text/html; charset=utf-8"},
            )
        if "fred.stlouisfed.org" in str(request.url):
            return httpx.Response(
                200,
                text="observation_date,DGS10\n2026-11-27,4.94\n",
                headers={"content-type": "text/csv"},
            )
        if "frankfurter.dev" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "amount": 1.0,
                    "base": "USD",
                    "date": "2026-11-27",
                    "rates": {"CNY": 6.6544, "HKD": 7.8282},
                },
            )
        raise AssertionError(f"unexpected URL: {request.url}")

    engine = create_engine(f"sqlite:///{tmp_path / 'macro.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        result = refresh_macro_observations(
            session,
            storage_root=tmp_path,
            run_id="run:macro",
            as_of=date(2026, 12, 1),
            limits=LIMITS,
            client=httpx.Client(transport=httpx.MockTransport(handler)),
        )
        session.commit()
        values = {
            row.key: row.value
            for row in session.scalars(select(MacroObservation)).all()
        }
        assert values["rf_cny"] == 1.56
        assert values["rf_usd"] == 4.94
        assert values["usd_cny"] == 6.6544
        assert values["hkd_cny"] == 6.6544 / 7.8282
        assert not result.issues
        assert len(result.attempt_ids) == 3
        assert session.query(SourceFetchAttempt).count() == 3
        assert session.query(SourceSnapshot).count() == 3
        fred = session.scalar(
            select(MacroObservation).where(MacroObservation.key == "rf_usd")
        )
        assert fred is not None
        assert fred.as_of == date(2026, 11, 27)
        assert fred.raw["attempt_id"]
        assert fred.raw["snapshot_id"]


def test_macro_source_failure_is_structured(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, content=b"unavailable")

    engine = create_engine(f"sqlite:///{tmp_path / 'macro-fail.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        result = refresh_macro_observations(
            session,
            storage_root=tmp_path,
            run_id="run:macro-fail",
            as_of=date(2026, 12, 1),
            limits=LIMITS,
            retry_policy=RetryPolicy(max_attempts=1, backoff_seconds=()),
            client=httpx.Client(transport=httpx.MockTransport(handler)),
        )
        assert result.observations == []
        assert {issue.error_code for issue in result.issues} == {"http_5xx"}
        assert len(result.attempt_ids) == 3
        attempts = session.scalars(select(SourceFetchAttempt)).all()
        assert len(attempts) == 3
        assert all(attempt.snapshot_id is not None for attempt in attempts)
        assert all(attempt.error_code == "http_5xx" for attempt in attempts)


def test_macro_source_retries_transient_failure_and_records_both_attempts(
    tmp_path: Path,
) -> None:
    china_bond_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal china_bond_calls
        if "yield.chinabond.com.cn" in str(request.url):
            china_bond_calls += 1
            if china_bond_calls == 1:
                return httpx.Response(503, content=b"temporarily unavailable")
            return httpx.Response(
                200,
                text="<table><tr><td>10.0y</td><td>1.56</td></tr></table>",
            )
        if "fred.stlouisfed.org" in str(request.url):
            return httpx.Response(
                200,
                text="observation_date,DGS10\n2026-11-27,4.94\n",
            )
        if "frankfurter.dev" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "base": "USD",
                    "date": "2026-11-27",
                    "rates": {"CNY": 6.6544, "HKD": 7.8282},
                },
            )
        raise AssertionError(f"unexpected URL: {request.url}")

    engine = create_engine(f"sqlite:///{tmp_path / 'macro-retry.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        result = refresh_macro_observations(
            session,
            storage_root=tmp_path,
            run_id="run:macro-retry",
            as_of=date(2026, 12, 1),
            limits=LIMITS,
            retry_policy=RetryPolicy(max_attempts=2, backoff_seconds=(0,)),
            client=httpx.Client(transport=httpx.MockTransport(handler)),
        )
        session.commit()
        assert result.issues == []
        assert len(result.attempt_ids) == 4
        china_attempts = session.scalars(
            select(SourceFetchAttempt)
            .where(SourceFetchAttempt.provider == "china_bond")
            .order_by(SourceFetchAttempt.attempt_number)
        ).all()
        assert [attempt.attempt_number for attempt in china_attempts] == [1, 2]
        assert china_attempts[0].error_code == "http_5xx"
        assert china_attempts[0].snapshot_id is not None
        assert china_attempts[1].outcome == "accepted"


def test_stale_or_malformed_macro_values_are_not_persisted(
    tmp_path: Path,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "yield.chinabond.com.cn" in str(request.url):
            return httpx.Response(
                200,
                text="<table><tr><td>10.0y</td><td>1.56</td></tr></table>",
            )
        if "fred.stlouisfed.org" in str(request.url):
            return httpx.Response(
                200,
                text=(
                    "observation_date,DGS10\n"
                    "2026-11-01,4.80\n"
                    "2026-11-27,.\n"
                ),
            )
        if "frankfurter.dev" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "base": "USD",
                    "date": "2026-11-27",
                    "rates": {"CNY": 6.6544, "HKD": 7.8282},
                },
            )
        raise AssertionError(f"unexpected URL: {request.url}")

    engine = create_engine(f"sqlite:///{tmp_path / 'macro-stale.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        result = refresh_macro_observations(
            session,
            storage_root=tmp_path,
            run_id="run:macro-stale",
            as_of=date(2026, 12, 1),
            limits=LIMITS,
            retry_policy=RetryPolicy(max_attempts=1, backoff_seconds=()),
            client=httpx.Client(transport=httpx.MockTransport(handler)),
        )
        session.commit()
        values = {
            row.key
            for row in session.scalars(select(MacroObservation)).all()
        }
        assert values == {"rf_cny", "usd_cny", "hkd_cny"}
        assert [(issue.source, issue.error_code) for issue in result.issues] == [
            ("fred", "empty_response")
        ]


def test_packet_excludes_stale_macro_observations(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'macro-packet.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all(
            [
                MacroObservation(
                    key="rf_cny",
                    as_of=date(2026, 11, 27),
                    observed_at=datetime(2026, 11, 27, 8, 0),
                    value=1.56,
                    unit="%",
                    source="fresh",
                    raw={},
                ),
                MacroObservation(
                    key="rf_usd",
                    as_of=date(2026, 11, 1),
                    observed_at=datetime(2026, 11, 1, 8, 0),
                    value=4.80,
                    unit="%",
                    source="stale",
                    raw={},
                ),
            ]
        )
        session.flush()
        facts = _macro_packet_facts(
            session,
            as_of=date(2026, 12, 1),
            existing_codes=set(),
        )
        assert [fact["metric_code"] for fact in facts] == ["macro.rf_cny"]


def test_failed_source_reuses_only_in_policy_cache(tmp_path: Path) -> None:
    fail = False
    as_of = date.today()
    fresh_date = (as_of - timedelta(days=1)).isoformat()

    def handler(request: httpx.Request) -> httpx.Response:
        if fail:
            return httpx.Response(503, content=b"unavailable")
        if "yield.chinabond.com.cn" in str(request.url):
            return httpx.Response(
                200,
                text="<table><tr><td>10.0y</td><td>1.56</td></tr></table>",
            )
        if "fred.stlouisfed.org" in str(request.url):
            return httpx.Response(
                200,
                text=f"observation_date,DGS10\n{fresh_date},4.94\n",
            )
        if "frankfurter.dev" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "base": "USD",
                    "date": fresh_date,
                    "rates": {"CNY": 6.6544, "HKD": 7.8282},
                },
            )
        raise AssertionError(f"unexpected URL: {request.url}")

    engine = create_engine(f"sqlite:///{tmp_path / 'macro-cache.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        client = httpx.Client(transport=httpx.MockTransport(handler))
        initial = refresh_macro_observations(
            session,
            storage_root=tmp_path,
            run_id="run:macro-cache-initial",
            as_of=as_of,
            limits=LIMITS,
            retry_policy=RetryPolicy(max_attempts=1, backoff_seconds=()),
            client=client,
        )
        session.commit()
        assert not initial.issues

        fail = True
        cached = refresh_macro_observations(
            session,
            storage_root=tmp_path,
            run_id="run:macro-cache-fallback",
            as_of=as_of,
            limits=LIMITS,
            retry_policy=RetryPolicy(max_attempts=1, backoff_seconds=()),
            client=client,
        )
        assert cached.reused_keys == [
            "rf_cny",
            "rf_usd",
            "usd_cny",
            "hkd_cny",
        ]
        assert {row.key for row in cached.observations} == set(cached.reused_keys)
        assert {issue.error_code for issue in cached.issues} == {"http_5xx"}

        stale = refresh_macro_observations(
            session,
            storage_root=tmp_path,
            run_id="run:macro-cache-stale",
            as_of=as_of + timedelta(days=19),
            limits=LIMITS,
            retry_policy=RetryPolicy(max_attempts=1, backoff_seconds=()),
            client=client,
        )
        assert stale.reused_keys == []
        assert stale.observations == []
