from __future__ import annotations

import json
from contextlib import nullcontext
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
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
from app.data.packet.builder import _summary_evidence_facts, build_valuation_packet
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
from app.llm.executor import JudgmentExecutorResult
from app.llm.usage import TokenUsage
from app.models import (
    FactObservation,
    Instrument,
    JobRun,
    Listing,
    MacroObservation,
    QuoteObservation,
    RankingEntry,
    SourceSnapshot,
    ValuationReport,
    ValuationRun,
)
from app.services.backtest import BacktestConfig, UniversePoint, run_backtest
from app.services.pipeline import run_new_valuation, run_valuation_with_shadow
from app.services.revaluation import ValuationBlocked
from app.valuation.replay import replay_publication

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
AS_OF = date.today()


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
    quote_date: date = AS_OF,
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
        assert facts[("quote.price_a", AS_OF.isoformat())]["source_attempt_id"].startswith(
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


def test_packet_summary_keeps_macro_evidence_ahead_of_filler_facts() -> None:
    facts = [
        {
            "fact_id": f"fact:filler-{index}",
            "metric_code": f"z.filler.{index:02d}",
            "period_end": "2026-01-01",
        }
        for index in range(40)
    ]
    facts.extend(
        [
            {
                "fact_id": "macro:cny",
                "metric_code": "macro.rf_cny",
                "period_end": "2026-12-01",
            },
            {
                "fact_id": "macro:hkd",
                "metric_code": "macro.hkd_cny",
                "period_end": "2026-12-01",
            },
        ]
    )
    selected = _summary_evidence_facts(facts)
    assert {fact["fact_id"] for fact in selected[:2]} == {
        "macro:cny",
        "macro:hkd",
    }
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


def test_backtest_uses_historical_universe_and_never_future_facts(
    tmp_path: Path,
) -> None:
    session, instrument = create_dataset(
        tmp_path,
        quote_date=date(2026, 11, 27),
    )
    listing = session.scalar(
        select(Listing).where(Listing.instrument_id == instrument.id)
    )
    quote = session.scalar(
        select(QuoteObservation).where(QuoteObservation.listing_id == listing.id)
    )
    assert quote is not None
    session.add(
        FactObservation(
            fact_key="future-book-value",
            instrument_id=instrument.id,
            provider="eastmoney",
            adapter_id="test.future",
            metric_code="book_value_per_share",
            period_start=date(2027, 1, 1),
            period_end=date(2027, 3, 31),
            period_type="ytd",
            frequency="quarterly",
            basis="consolidated",
            currency="CNY",
            unit="CNY/share",
            numeric_value=999.0,
            observed_at=date(2027, 3, 31),
            available_at=date(2027, 4, 30),
            available_at_basis="notice_date",
            backtest_eligible=True,
            source_snapshot_id=quote.source_snapshot_id,
            source_attempt_id=quote.source_attempt_id,
            source_locator="future-only",
            parser_version="test.1.0.0",
            quality_status="verified",
        )
    )
    session.add(
        QuoteObservation(
            listing_id=listing.id,
            observed_at=datetime(2027, 3, 1),
            quote_date=date(2027, 3, 1),
            price=50.0,
            previous_close=49.0,
            change_pct=2.04,
            pe=7.0,
            pb=0.95,
            source="tencent",
            source_name="招商银行",
            source_snapshot_id=quote.source_snapshot_id,
            source_attempt_id=quote.source_attempt_id,
            raw={},
        )
    )
    session.commit()
    signal_date = date(2026, 12, 1)
    packet = build_valuation_packet(
        session,
        instrument_id=instrument.id,
        as_of=signal_date,
        run_id="run:point-in-time",
        storage_root=tmp_path,
    )
    assert packet.status == "accepted"
    assert packet.packet is not None
    book_values = [
        fact["value"]
        for fact in packet.packet["facts"]
        if fact["metric_code"] == "book_value_per_share"
    ]
    assert 999.0 not in book_values
    assert all(
        fact["available_at"] <= signal_date.isoformat()
        for fact in packet.packet["facts"]
    )

    report = run_backtest(
        session,
        storage_root=tmp_path,
        config=BacktestConfig(
            start_date=signal_date,
            end_date=signal_date,
            rebalance_every_days=30,
            holding_days=90,
            transaction_cost_bps=10,
            benchmark_listing_id=listing.id,
            max_positions=5,
            universe=(
                UniversePoint(
                    as_of=date(2026, 11, 1),
                    instrument_ids=(instrument.id,),
                ),
            ),
        ),
        strategy=lambda _as_of, candidates: [
            candidates[0].instrument_id
        ],
    )
    assert report["mode"] == "investment_backtest"
    assert report["historical_universe_required"] is True
    assert report["summary"]["llm_calls"] == 0
    position = report["periods"][0]["positions"][0]
    assert position["status"] == "completed"
    assert position["exit_date"] == "2027-03-01"
    assert position["gross_return_pct"] == pytest.approx((50 / 42.58 - 1) * 100)
    assert position["transaction_cost_pct"] == pytest.approx(0.2)
    assert position["net_return_pct"] < position["gross_return_pct"]


def test_shadow_pipeline_writes_audit_without_candidate_or_ranking(
    tmp_path: Path,
) -> None:
    session, instrument = create_dataset(tmp_path)
    job = JobRun(
        job_type="valuation_refresh",
        trigger="manual",
        scope=f"instrument:{instrument.id}",
        status="running",
        phase="valuing",
        idempotency_key="shadow-audit",
    )
    session.add(job)
    session.commit()
    report = SimpleNamespace(id=999)
    result = run_valuation_with_shadow(
        session,
        job,
        Settings(
            storage_root=tmp_path,
            valuation_pipeline_mode="shadow",
        ),
        legacy_runner=lambda _session, _job, _settings: report,
    )
    assert result is report
    session.refresh(job)
    shadow = job.details["shadow_pipeline"]
    assert job.details["pipeline_mode"] == "shadow"
    assert shadow["status"] == "awaiting_judgment"
    assert shadow["judgment_status"] == "awaiting_judgment"
    assert shadow["model_status"] == "not_run"
    assert shadow["candidate_created"] is False
    assert shadow["ranking_modified"] is False
    assert shadow["supplemental_refresh"]["enabled"] is False
    assert shadow["primary_report_id"] == 999
    assert (Path(shadow["artifact_dir"]) / "shadow_result.json").is_file()
    assert (Path(shadow["artifact_dir"]) / "valuation_packet.json").is_file()
    assert session.query(ValuationReport).count() == 0


class FakeShadowJudgmentExecutor:
    def run(
        self,
        *,
        cwd: Path,
        prompt: str,
        output_schema: Path,
        output_path: Path,
    ) -> JudgmentExecutorResult:
        del prompt
        assert output_schema.is_file()
        summary = json.loads(
            (cwd / "valuation_packet_summary.json").read_text(encoding="utf-8")
        )
        roe_ref = next(
            item["ref"]
            for item in summary["evidence_index"]
            if "roe" in item["label"]
        )
        fixture = Path(__file__).parent / "fixtures" / "valuation" / "llm_judgment.json"
        judgment = json.loads(fixture.read_text(encoding="utf-8"))
        judgment["packet_sha256"] = summary["packet_sha256"]
        judgment["path_decision"]["evidence_refs"] = [roe_ref]
        base_assessment = judgment["market_assessments"][0]
        judgment["market_assessments"] = [
            {**base_assessment, "market": market}
            for market in sorted(summary["instrument"]["codes"])
        ]
        for dimension in judgment["quality_judgment"]["dimensions"]:
            dimension["evidence_refs"] = [roe_ref]
        for assumption in judgment["assumptions"]:
            assumption["evidence_refs"] = [roe_ref]
        output_path.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "status": "completed",
                    "payload": judgment,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return JudgmentExecutorResult(
            exit_code=0,
            stdout_path=cwd / "fake.stdout",
            stderr_path=cwd / "fake.stderr",
            output_path=output_path,
            usage=TokenUsage(
                input_tokens=100,
                cached_input_tokens=0,
                output_tokens=40,
            ),
        )


def test_shadow_pipeline_runs_judgment_and_selected_models_without_candidate(
    tmp_path: Path,
) -> None:
    session, instrument = create_dataset(tmp_path)
    job = JobRun(
        job_type="valuation_refresh",
        trigger="manual",
        scope=f"instrument:{instrument.id}",
        status="running",
        phase="valuing",
        idempotency_key="shadow-model-audit",
    )
    session.add(job)
    session.commit()
    report = SimpleNamespace(id=1000)
    result = run_valuation_with_shadow(
        session,
        job,
        Settings(
            storage_root=tmp_path,
            valuation_pipeline_mode="shadow",
            shadow_llm_enabled=True,
        ),
        legacy_runner=lambda _session, _job, _settings: report,
        judgment_executor=FakeShadowJudgmentExecutor(),
    )
    assert result is report
    session.refresh(job)
    shadow = job.details["shadow_pipeline"]
    assert shadow["status"] == "card_blocked"
    assert shadow["judgment_status"] == "completed"
    assert shadow["model_status"] == "completed"
    assert "pb_roe" in shadow["model_ids"]
    assert shadow["card_status"] == "blocked"
    indexed = session.scalar(
        select(ValuationRun).where(
            ValuationRun.run_id == shadow["valuation_run_id"]
        )
    )
    assert indexed is not None
    assert indexed.status == "shadow_card_blocked"
    assert job.related_valuation_run_id == indexed.id
    assert shadow["llm_calls"] == 1
    assert shadow["candidate_created"] is False
    assert (Path(shadow["artifact_dir"]) / "llm_judgment.json").is_file()
    assert (Path(shadow["artifact_dir"]) / "model_results.json").is_file()
    assert (Path(shadow["artifact_dir"]) / "calculation_trace.json").is_file()
    assert (Path(shadow["artifact_dir"]) / "shadow_card_errors.json").is_file()
    assert session.query(ValuationReport).count() == 0


def test_shadow_pipeline_assembles_complete_card_without_publishing(
    tmp_path: Path,
) -> None:
    session, instrument = create_dataset(tmp_path)
    listing = session.scalar(
        select(Listing).where(Listing.instrument_id == instrument.id)
    )
    h_listing = Listing(
        instrument_id=instrument.id,
        market="H",
        code="03968.HK",
        currency="HKD",
    )
    session.add(h_listing)
    session.flush()
    quote = session.scalar(
        select(QuoteObservation).where(QuoteObservation.listing_id == listing.id)
    )
    assert quote is not None
    for index, (metric_code, unit, value, period_type) in enumerate(
        (
            ("valuation.pe_ttm", "x", 7.02, "point_in_time"),
            ("dividend.yield_after_tax", "%", 4.2, "point_in_time"),
            ("dividend.cash_per_share_pretax", "CNY/share", 1.2, "point_in_time"),
            ("eps_basic", "CNY/share", 5.8, "ytd"),
            ("valuation.pb_percentile", "%", 30.0, "point_in_time"),
        ),
        start=1,
    ):
        session.add(
            FactObservation(
                fact_key=f"shadow-card-{index}",
                instrument_id=instrument.id,
                provider="test",
                adapter_id="shadow.card",
                metric_code=metric_code,
                period_start=None,
                period_end=AS_OF,
                period_type=period_type,
                frequency="daily",
                basis="reported",
                currency="CNY",
                unit=unit,
                numeric_value=value,
                observed_at=AS_OF,
                available_at=AS_OF,
                available_at_basis="fetched_at",
                backtest_eligible=True,
                source_snapshot_id=quote.source_snapshot_id,
                source_attempt_id=quote.source_attempt_id,
                source_locator=f"shadow.{metric_code}",
                parser_version="shadow.card.1.0.0",
                quality_status="verified",
            )
        )
    for key, value, unit in (
        ("rf_cny", 1.65, "%"),
        ("rf_usd", 4.2, "%"),
        ("usd_cny", 7.1, "CNY/USD"),
        ("hkd_cny", 0.91, "CNY/HKD"),
    ):
        session.add(
            MacroObservation(
                key=key,
                as_of=AS_OF,
                observed_at=datetime.combine(AS_OF, datetime.min.time()),
                value=value,
                unit=unit,
                source="test.macro",
                raw={},
            )
        )
    session.add(
        QuoteObservation(
            listing_id=h_listing.id,
            observed_at=datetime.combine(AS_OF, datetime.min.time()),
            quote_date=AS_OF,
            price=48.0,
            previous_close=47.5,
            change_pct=1.05,
            pe=6.5,
            pb=0.82,
            source="tencent",
            source_name="招商银行H",
            source_snapshot_id=quote.source_snapshot_id,
            source_attempt_id=quote.source_attempt_id,
            raw={},
        )
    )
    session.add(
        FactObservation(
            fact_key="shadow-card-h-percentile",
            instrument_id=instrument.id,
            provider="test",
            adapter_id="shadow.card",
            metric_code="valuation.h.pb_percentile",
            period_start=None,
            period_end=AS_OF,
            period_type="point_in_time",
            frequency="daily",
            basis="reported",
            currency="HKD",
            unit="%",
            numeric_value=40.0,
            observed_at=AS_OF,
            available_at=AS_OF,
            available_at_basis="fetched_at",
            backtest_eligible=True,
            source_snapshot_id=quote.source_snapshot_id,
            source_attempt_id=quote.source_attempt_id,
            source_locator="shadow.h.pb_percentile",
            parser_version="shadow.card.1.0.0",
            quality_status="verified",
        )
    )
    job = JobRun(
        job_type="valuation_refresh",
        trigger="manual",
        scope=f"instrument:{instrument.id}",
        status="running",
        phase="valuing",
        idempotency_key="shadow-card-complete",
    )
    session.add(job)
    session.commit()
    report = SimpleNamespace(id=1001)
    run_valuation_with_shadow(
        session,
        job,
        Settings(
            storage_root=tmp_path,
            valuation_pipeline_mode="shadow",
            shadow_llm_enabled=True,
        ),
        legacy_runner=lambda _session, _job, _settings: report,
        judgment_executor=FakeShadowJudgmentExecutor(),
    )
    session.refresh(job)
    shadow = job.details["shadow_pipeline"]
    assert shadow["status"] == "card_completed"
    assert shadow["card_status"] == "completed"
    artifact_dir = Path(shadow["artifact_dir"])
    assert (artifact_dir / "card_assembly_input.json").is_file()
    assert (artifact_dir / "card.json").is_file()
    assert (artifact_dir / "validation_report.json").is_file()
    bundle = shadow["bundle"]
    assert bundle["status"] == "completed"
    replay = replay_publication(
        tmp_path / bundle["path"],
        output_dir=tmp_path / "shadow-replay",
    )
    assert replay.report["status"] == "passed"
    assert replay.card == json.loads(
        (artifact_dir / "card.json").read_text(encoding="utf-8")
    )
    assert shadow["replayable"] is True
    indexed = session.scalar(
        select(ValuationRun).where(
            ValuationRun.run_id == shadow["valuation_run_id"]
        )
    )
    assert indexed is not None
    assert indexed.status == "shadow_completed"
    assert indexed.bundle_sha256 == bundle["sha256"]
    assert job.related_valuation_run_id == indexed.id
    assert shadow["candidate_created"] is False
    assert shadow["ranking_modified"] is False
    assert session.query(ValuationReport).count() == 0


def test_new_mode_publishes_candidate_without_ranking_until_review(
    tmp_path: Path,
) -> None:
    session, instrument = create_dataset(tmp_path)
    listing = session.scalar(
        select(Listing).where(Listing.instrument_id == instrument.id)
    )
    quote = session.scalar(
        select(QuoteObservation).where(QuoteObservation.listing_id == listing.id)
    )
    assert quote is not None
    for index, (metric_code, unit, value, period_type) in enumerate(
        (
            ("valuation.pe_ttm", "x", 7.02, "point_in_time"),
            ("dividend.cash_per_share_pretax", "CNY/share", 1.2, "point_in_time"),
            ("eps_basic", "CNY/share", 5.8, "ytd"),
            ("valuation.pb_percentile", "%", 30.0, "point_in_time"),
        ),
        start=1,
    ):
        session.add(
            FactObservation(
                fact_key=f"new-mode-{index}",
                instrument_id=instrument.id,
                provider="test",
                adapter_id="new.card",
                metric_code=metric_code,
                period_start=None,
                period_end=AS_OF,
                period_type=period_type,
                frequency="daily",
                basis="reported",
                currency="CNY",
                unit=unit,
                numeric_value=value,
                observed_at=AS_OF,
                available_at=AS_OF,
                available_at_basis="fetched_at",
                backtest_eligible=True,
                source_snapshot_id=quote.source_snapshot_id,
                source_attempt_id=quote.source_attempt_id,
                source_locator=f"new.{metric_code}",
                parser_version="new.card.1.0.0",
                quality_status="verified",
            )
        )
    for key, value, unit in (
        ("rf_cny", 1.65, "%"),
        ("rf_usd", 4.2, "%"),
        ("usd_cny", 7.1, "CNY/USD"),
        ("hkd_cny", 0.91, "CNY/HKD"),
    ):
        session.add(
            MacroObservation(
                key=key,
                as_of=AS_OF,
                observed_at=datetime.combine(AS_OF, datetime.min.time()),
                value=value,
                unit=unit,
                source="test.macro",
                raw={},
            )
        )
    job = JobRun(
        job_type="valuation_refresh",
        trigger="manual",
        scope=f"instrument:{instrument.id}",
        status="running",
        phase="valuing",
        idempotency_key="new-candidate",
    )
    session.add(job)
    session.commit()

    report = run_new_valuation(
        session,
        job,
        Settings(
            storage_root=tmp_path,
            valuation_pipeline_mode="new",
            shadow_llm_enabled=True,
        ),
        judgment_executor=FakeShadowJudgmentExecutor(),
    )
    session.refresh(job)
    assert report.status == "needs_review"
    assert report.source == "new"
    assert job.details["data_policy"] == "stored_snapshot"
    run = session.get(ValuationRun, report.valuation_run_id)
    assert run is not None
    assert run.status == "awaiting_review"
    assert run.bundle_path is not None
    assert job.related_valuation_run_id == run.id
    model_results = json.loads(
        (tmp_path / str(run.model_results_path)).read_text(encoding="utf-8")
    )
    a_metrics = next(
        result
        for result in model_results
        if result["model_id"] == "market_valuation_metrics"
        and result.get("market") == "A"
    )
    assert a_metrics["input_values"]["tax_rate"] == 0
    assert a_metrics["outputs"]["dividend_yield_after_tax"] == pytest.approx(
        1.2 / quote.price * 100
    )
    assert job.details["pipeline_mode"] == "new"
    assert job.details["new_pipeline"]["candidate_created"] is True
    assert job.details["new_pipeline"]["ranking_modified"] is False
    assert session.query(RankingEntry).count() == 0


def test_shadow_audit_preserves_primary_block_without_creating_candidate(
    tmp_path: Path,
) -> None:
    session, instrument = create_dataset(tmp_path)
    job = JobRun(
        job_type="valuation_refresh",
        trigger="manual",
        scope=f"instrument:{instrument.id}",
        status="running",
        phase="valuing",
        idempotency_key="shadow-blocked",
    )
    session.add(job)
    session.commit()

    def blocked_legacy(_session, _job, _settings):
        raise ValuationBlocked(
            "primary legacy blocked",
            error_code="source_timeout",
        )

    with pytest.raises(ValuationBlocked, match="primary legacy blocked"):
        run_valuation_with_shadow(
            session,
            job,
            Settings(
                storage_root=tmp_path,
                valuation_pipeline_mode="shadow",
            ),
            legacy_runner=blocked_legacy,
        )
    session.refresh(job)
    shadow = job.details["shadow_pipeline"]
    assert shadow["primary_error"] == "primary legacy blocked"
    assert shadow["candidate_created"] is False
    assert session.query(ValuationReport).count() == 0
