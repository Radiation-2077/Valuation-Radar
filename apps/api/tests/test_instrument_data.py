from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.base import Base
from app.models import Instrument, Listing
from app.services import instrument_data


def test_instrument_data_refresh_updates_evidence_without_valuation(
    tmp_path: Path,
    monkeypatch,
) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'instrument-data.db'}")
    Base.metadata.create_all(engine)
    settings = Settings(storage_root=tmp_path / "storage")

    with Session(engine) as session:
        instrument = Instrument(
            name="数据更新银行",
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

        monkeypatch.setattr(
            instrument_data,
            "refresh_instrument_quotes",
            lambda *args, **kwargs: SimpleNamespace(
                listings=1,
                quotes_fetched=1,
                quotes_saved=1,
                quotes_unchanged=0,
                quote_errors=[],
                quote_warnings=[],
                attempt_ids=[1],
            ),
        )
        monkeypatch.setattr(
            instrument_data,
            "refresh_instrument_evidence",
            lambda *args, **kwargs: {
                "status": "accepted",
                "sources": [{"source": "financials:A", "status": "accepted"}],
                "attempt_ids": ["attempt:2"],
            },
        )
        phases: list[str] = []
        result = instrument_data.refresh_instrument_data(
            session,
            settings=settings,
            instrument_id=instrument.id,
            run_id="instrument-data:test",
            on_phase=phases.append,
        )

        assert result["status"] == "succeeded"
        assert result["quotes_saved"] == 1
        assert result["evidence"]["status"] == "accepted"
        assert phases == ["fetching", "loading_evidence", "finalizing"]
        assert session.query(Instrument).count() == 1


def test_h_only_evidence_uses_h_market_sources(
    tmp_path: Path,
    monkeypatch,
) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'h-only.db'}")
    Base.metadata.create_all(engine)
    settings = Settings(storage_root=tmp_path / "storage")
    calls: list[tuple[str, str | None, str | None]] = []

    def accept(name: str, **kwargs):
        calls.append((name, kwargs.get("market"), kwargs.get("security_code")))
        return SimpleNamespace(
            status="accepted",
            facts=[],
            attempt_ids=[1],
            error_code=None,
            message=None,
        )

    monkeypatch.setattr(
        instrument_data,
        "ingest_hk_financials",
        lambda *args, **kwargs: accept("hk_financials", **kwargs),
    )
    monkeypatch.setattr(
        instrument_data,
        "ingest_hk_business",
        lambda *args, **kwargs: accept("hk_business", **kwargs),
    )
    monkeypatch.setattr(
        instrument_data,
        "ingest_hk_pb_history",
        lambda *args, **kwargs: SimpleNamespace(
            status="accepted",
            facts=[],
            attempt_ids=[2],
            error_code=None,
            message=None,
        ),
    )
    monkeypatch.setattr(
        instrument_data,
        "refresh_macro_observations",
        lambda *args, **kwargs: SimpleNamespace(
            issues=[],
            observations=[],
            reused_keys=[],
            attempt_ids=[3],
        ),
    )

    with Session(engine) as session:
        instrument = Instrument(
            name="腾讯控股",
            asset_type="stock",
            path="stable",
        )
        session.add(instrument)
        session.flush()
        session.add(
            Listing(
                instrument_id=instrument.id,
                market="H",
                code="00700.HK",
                currency="HKD",
            )
        )
        session.commit()

        result = instrument_data.refresh_instrument_evidence(
            session,
            settings=settings,
            instrument_id=instrument.id,
            run_id="instrument-data:h-only",
            as_of=date(2026, 12, 7),
        )

    names = {source["source"] for source in result["sources"]}
    assert "financials:H" in names
    assert "business:H" in names
    assert "financials:A" not in names
    assert ("hk_financials", "H", "00700") in calls
    assert ("hk_business", "H", "00700") in calls


def test_a_plus_h_evidence_queries_both_markets(
    tmp_path: Path,
    monkeypatch,
) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'ah.db'}")
    Base.metadata.create_all(engine)
    settings = Settings(storage_root=tmp_path / "storage")
    calls: list[tuple[str, str | None, str | None]] = []

    def source(name: str):
        def run(*args, **kwargs):
            calls.append((name, kwargs.get("market"), kwargs.get("security_code")))
            return SimpleNamespace(
                status="accepted",
                facts=[],
                attempt_ids=[1],
                error_code=None,
                message=None,
                reports=[],
            )

        return run

    for name in (
        "ingest_eastmoney_financials",
        "ingest_eastmoney_business",
        "ingest_eastmoney_dividends",
        "ingest_eastmoney_forecasts",
        "ingest_eastmoney_valuation_history",
        "ingest_hk_financials",
        "ingest_hk_business",
    ):
        monkeypatch.setattr(instrument_data, name, source(name))
    monkeypatch.setattr(
        instrument_data,
        "ingest_hk_pb_history",
        source("hk_pb_history"),
    )
    monkeypatch.setattr(
        instrument_data,
        "ingest_ah_premium_history",
        source("ah_premium_history"),
    )
    monkeypatch.setattr(
        instrument_data,
        "refresh_macro_observations",
        lambda *args, **kwargs: SimpleNamespace(
            issues=[],
            observations=[],
            reused_keys=[],
            attempt_ids=[9],
        ),
    )
    crosschecks: list[int] = []
    monkeypatch.setattr(
        instrument_data,
        "crosscheck_facts",
        lambda _session, instrument_id, **kwargs: crosschecks.append(instrument_id),
    )

    with Session(engine) as session:
        instrument = Instrument(
            name="中国平安",
            asset_type="stock",
            path="financial",
        )
        session.add(instrument)
        session.flush()
        session.add_all(
            [
                Listing(
                    instrument_id=instrument.id,
                    market="A",
                    code="601318.SH",
                    currency="CNY",
                ),
                Listing(
                    instrument_id=instrument.id,
                    market="H",
                    code="02318.HK",
                    currency="HKD",
                ),
            ]
        )
        session.commit()

        result = instrument_data.refresh_instrument_evidence(
            session,
            settings=settings,
            instrument_id=instrument.id,
            run_id="instrument-data:ah",
            as_of=date(2026, 12, 7),
        )

    names = {source["source"] for source in result["sources"]}
    assert "financials:A" in names
    assert "financials:H" in names
    assert "business:A" in names
    assert "business:H" in names
    assert ("ingest_eastmoney_financials", "A", "601318") in calls
    assert ("ingest_hk_financials", "H", "02318") in calls
    assert crosschecks == [instrument.id]
