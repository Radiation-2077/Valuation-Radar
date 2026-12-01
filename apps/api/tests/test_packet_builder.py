from __future__ import annotations

import json
from contextlib import nullcontext
from datetime import date, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import Session

import app.cli as valuation_cli
from app.core.config import Settings
from app.data.attempts import AttemptRecorder
from app.data.collectors.base import HttpCapture
from app.data.collectors.financials import EastmoneyFinancialAdapter
from app.data.financial_ingest import ingest_eastmoney_financials
from app.data.packet.builder import build_valuation_packet
from app.data.packet.contracts import validate_contract
from app.data.packet.metrics import (
    cagr,
    percentile,
    price_to_book,
    safety_margin,
    ttm_flow,
    weighted_average,
)
from app.data.packet.requirements import classify_path, requirements_for
from app.data.policies import RetryPolicy, SnapshotLimits
from app.db.base import Base
from app.models import (
    FactObservation,
    Instrument,
    Listing,
    QuoteObservation,
    SourceSnapshot,
)

EASTMONEY_FIXTURES = Path(__file__).parent / "fixtures" / "eastmoney"
REPORT_FILES = {
    "RPT_F10_FINANCE_MAINFINADATA": "indicators.json",
    "RPT_DMSK_FN_INCOME": "income.json",
    "RPT_DMSK_FN_BALANCE": "balance.json",
}
LIMITS = SnapshotLimits(
    max_response_bytes=2_097_152,
    max_decompressed_bytes=2_097_152,
    max_total_run_snapshot_bytes=8_388_608,
    snapshot_snippet_bytes=8192,
    snapshot_retention_days=365,
)
RETRY = RetryPolicy(max_attempts=1, backoff_seconds=(0,))
AS_OF = date(2026, 12, 1)


def eastmoney_client(
    transform: dict[str, Any] | None = None,
) -> httpx.Client:
    changed = transform or {}

    def handler(request: httpx.Request) -> httpx.Response:
        report_name = request.url.params.get("reportName")
        assert report_name in REPORT_FILES
        payload = changed.get(report_name) or json.loads(
            (EASTMONEY_FIXTURES / REPORT_FILES[report_name]).read_text(
                encoding="utf-8"
            )
        )
        return httpx.Response(
            200,
            content=json.dumps(payload).encode(),
            headers={"content-type": "application/json"},
        )

    return httpx.Client(transport=httpx.MockTransport(handler))


def create_dataset(
    tmp_path: Path,
    *,
    quote_date: date = date(2026, 11, 27),
    transform: dict[str, Any] | None = None,
    expected_financial_status: str = "accepted",
) -> tuple[Session, Instrument]:
    engine = create_engine(f"sqlite:///{tmp_path / 'packet.db'}")
    Base.metadata.create_all(engine)
    session = Session(engine)
    instrument = Instrument(name="招商银行", asset_type="stock", industry="银行")
    instrument.listings = [
        Listing(market="A", code="600036.SH", currency="CNY")
    ]
    session.add(instrument)
    session.commit()
    adapter = EastmoneyFinancialAdapter(
        client=eastmoney_client(transform),
        limits=LIMITS,
        retry_policy=RETRY,
    )
    result = ingest_eastmoney_financials(
        session,
        storage_root=tmp_path,
        instrument_id=instrument.id,
        security_code="600036",
        run_id="run:financial",
        limits=LIMITS,
        retry_policy=RETRY,
        adapter=adapter,
    )
    assert result.status == expected_financial_status
    listing = instrument.listings[0]
    observed_at = datetime.combine(quote_date, datetime.min.time())
    capture = HttpCapture(
        provider="tencent",
        adapter_id="tencent.quote",
        adapter_version="1.0.0",
        url="https://qt.gtimg.cn/q=sh600036",
        method="GET",
        params={},
        headers_safe={"User-Agent": "test"},
        attempt_number=1,
        started_at=observed_at,
        finished_at=observed_at,
        http_status=200,
        content_type="text/plain",
        content_encoding="gbk",
        body=b"quote",
        observed_at=quote_date,
        available_at=quote_date,
        available_at_basis="fetched_at",
        validation_passed=True,
        metadata={"parser_version": "tencent.quote.1.0.0"},
    )
    attempt = AttemptRecorder(session, tmp_path, LIMITS).record_capture(
        capture,
        run_id="run:quote",
        metric_group="quote",
        instrument_id=instrument.id,
        market="A",
    )
    session.add(
        QuoteObservation(
            listing_id=listing.id,
            observed_at=observed_at,
            quote_date=quote_date,
            price=42.58,
            previous_close=43.38,
            change_pct=-1.84,
            pe=7.02,
            pb=0.91,
            source="tencent",
            source_name="招商银行",
            source_snapshot_id=attempt.snapshot_id,
            source_attempt_id=attempt.id,
            raw={},
        )
    )
    session.commit()
    return session, instrument


def test_builds_quality_gated_packet_and_summary(tmp_path: Path) -> None:
    session, instrument = create_dataset(tmp_path)
    with session:
        first = build_valuation_packet(
            session,
            instrument_id=instrument.id,
            as_of=AS_OF,
            run_id="run:packet",
            storage_root=tmp_path,
        )
        second = build_valuation_packet(
            session,
            instrument_id=instrument.id,
            as_of=AS_OF,
            run_id="run:packet",
            storage_root=tmp_path,
        )

        assert first.status == "accepted"
        assert first.packet is not None
        assert first.summary is not None
        validate_contract("collection_result_v1", first.collection_result)
        validate_contract("valuation_packet_v1", first.packet)
        validate_contract("valuation_packet_summary_v1", first.summary)
        assert first.packet["path_candidates"][0]["path"] == "financial"
        assert first.packet["packet_sha256"] == second.packet["packet_sha256"]  # type: ignore[index]
        assert first.summary["summary_sha256"] == second.summary["summary_sha256"]  # type: ignore[index]
        facts = {
            (fact["metric_code"], fact["period_end"]): fact
            for fact in first.packet["facts"]
        }
        assert facts[("revenue", "2026-09-30")]["period_type"] == "ytd"
        assert facts[("revenue", "2026-09-30")]["quality_status"] == "crosschecked"
        assert facts[("quote.price_a", "2026-11-27")]["source_attempt_id"].startswith(
            "attempt:"
        )
        assert first.packet["derived_metrics"][0]["metric_code"] == "pb"
        assert first.packet["model_inputs"]["revenue"]


def test_stale_quote_blocks_without_packet(tmp_path: Path) -> None:
    session, instrument = create_dataset(tmp_path, quote_date=date(2026, 10, 1))
    with session:
        result = build_valuation_packet(
            session,
            instrument_id=instrument.id,
            as_of=AS_OF,
            run_id="run:stale",
            storage_root=tmp_path,
        )
        assert result.status == "blocked"
        assert result.packet is None
        assert any(
            issue.error_code == "stale_data"
            for issue in result.quality.issues
        )
        validate_contract("collection_result_v1", result.collection_result)


def test_missing_crosscheck_blocks_packet(tmp_path: Path) -> None:
    session, instrument = create_dataset(tmp_path)
    with session:
        session.execute(
            delete(FactObservation).where(
                FactObservation.adapter_id == "eastmoney.financials.indicators"
            )
        )
        session.commit()
        result = build_valuation_packet(
            session,
            instrument_id=instrument.id,
            as_of=AS_OF,
            run_id="run:crosscheck",
            storage_root=tmp_path,
        )
        assert result.status == "blocked"
        assert result.packet is None


def test_source_conflict_blocks_packet(tmp_path: Path) -> None:
    income = json.loads(
        (EASTMONEY_FIXTURES / "income.json").read_text(encoding="utf-8")
    )
    income["result"]["data"][0]["TOTAL_OPERATE_INCOME"] *= 1.02
    session, instrument = create_dataset(
        tmp_path,
        transform={"RPT_DMSK_FN_INCOME": income},
        expected_financial_status="blocked",
    )
    with session:
        result = build_valuation_packet(
            session,
            instrument_id=instrument.id,
            as_of=AS_OF,
            run_id="run:conflict",
            storage_root=tmp_path,
        )
        assert result.status == "blocked"
        assert result.packet is None
        assert any(
            issue.error_code in {"source_conflict", "crosscheck_missing"}
            for issue in result.quality.issues
        )


def test_missing_required_fact_blocks_packet(tmp_path: Path) -> None:
    session, instrument = create_dataset(tmp_path)
    with session:
        session.execute(
            delete(FactObservation).where(
                FactObservation.metric_code == "book_value_per_share"
            )
        )
        session.commit()
        result = build_valuation_packet(
            session,
            instrument_id=instrument.id,
            as_of=AS_OF,
            run_id="run:missing-fact",
            storage_root=tmp_path,
        )
        assert result.status == "blocked"
        assert result.packet is None
        assert any(
            issue.error_code == "missing_required_fact"
            and issue.metric_code == "book_value_per_share"
            for issue in result.quality.issues
        )


def test_snapshot_corruption_blocks_packet(tmp_path: Path) -> None:
    session, instrument = create_dataset(tmp_path)
    with session:
        quote = session.scalar(select(QuoteObservation))
        assert quote is not None
        snapshot = session.get(SourceSnapshot, quote.source_snapshot_id)
        assert snapshot is not None
        (tmp_path / "source_snapshots" / snapshot.storage_path).write_bytes(
            b"tampered"
        )
        session.commit()

        result = build_valuation_packet(
            session,
            instrument_id=instrument.id,
            as_of=AS_OF,
            run_id="run:corrupt-snapshot",
            storage_root=tmp_path,
        )
        assert result.status == "blocked"
        assert result.packet is None
        assert any(
            issue.error_code == "snapshot_integrity_error"
            for issue in result.quality.issues
        )


def test_path_requirements_are_explicit() -> None:
    bank = Instrument(name="银行", asset_type="stock", industry="银行")
    etf = Instrument(name="ETF", asset_type="etf", industry="")
    assert classify_path(bank) == "financial"
    assert classify_path(etf) == "etf"
    financial_codes = {
        requirement.metric_code for requirement in requirements_for("financial")
    }
    assert {"revenue", "net_profit_parent", "roe_weighted"} <= financial_codes


def test_common_metrics() -> None:
    assert ttm_flow(
        previous_annual=150.181,
        previous_ytd=76.445,
        current_ytd=116.476,
    ) == pytest.approx(190.212)
    assert weighted_average([(10, 3), (20, 1)]) == pytest.approx(12.5)
    assert percentile([1, 2, 3, 4], 0.5) == pytest.approx(2.5)
    assert cagr(start=100, end=121, years=2) == pytest.approx(0.1)
    assert safety_margin(fair_value=100, current_price=80) == pytest.approx(0.2)
    assert price_to_book(current_price=18, book_value_per_share=20) == pytest.approx(0.9)
    with pytest.raises(ValueError):
        cagr(start=0, end=1, years=1)


def test_prepare_valuation_cli_writes_artifacts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    session, instrument = create_dataset(tmp_path)
    output_dir = tmp_path / "packet-output"
    settings = Settings(storage_root=tmp_path)
    monkeypatch.setattr(valuation_cli, "SessionLocal", lambda: nullcontext(session))
    monkeypatch.setattr(valuation_cli, "get_settings", lambda: settings)
    monkeypatch.setattr(
        "sys.argv",
        [
            "valuation",
            "prepare-valuation",
            "--instrument-id",
            str(instrument.id),
            "--as-of",
            AS_OF.isoformat(),
            "--out",
            str(output_dir),
            "--run-id",
            "run:cli",
        ],
    )

    with session:
        valuation_cli.main()
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "accepted"
    assert (output_dir / "collection_result.json").is_file()
    assert (output_dir / "valuation_packet.json").is_file()
    assert (output_dir / "valuation_packet_summary.json").is_file()
