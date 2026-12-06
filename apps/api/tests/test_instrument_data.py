from __future__ import annotations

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
