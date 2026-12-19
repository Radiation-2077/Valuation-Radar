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
import app.services.pipeline as pipeline_module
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
    AiRun,
    FactObservation,
    Instrument,
    JobRun,
    Listing,
    MacroObservation,
    QuoteObservation,
    RankingEntry,
    SourceSnapshot,
    ValuationRun,
)
from app.services.backtest import BacktestConfig, UniversePoint, run_backtest
from app.services.pipeline import (
    _normalize_previous_judgment,
    _normalize_stress_assumptions,
    run_valuation,
)
from app.services.valuation_errors import ValuationBlocked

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
    for index, (metric_code, value, period_type) in enumerate(
        (
            (
                "company.profile",
                "招商银行经营零售金融、公司金融和财富管理业务，通过存贷款、结算、银行卡和资产管理服务服务个人与企业客户。",
                "point_in_time",
            ),
            (
                "business.main_business",
                "公司以零售银行和财富管理为核心，同时经营公司金融与资金业务，通过存贷款、手续费及财富管理服务获取收入。",
                "point_in_time",
            ),
            (
                "business.competitive_advantage",
                "零售客户基础、低成本活期存款、财富管理品牌和数字化渠道共同构成客户黏性与低成本负债优势。",
                "point_in_time",
            ),
            (
                "business.segment_mix",
                "2026年中报 按产品或服务：零售金融，"
                "占主营业务收入55.0%；批发金融，占主营业务收入40.0%。",
                "ytd",
            ),
        ),
        start=1,
    ):
        session.add(
            FactObservation(
                fact_key=f"business-{index}",
                instrument_id=instrument.id,
                provider="test",
                adapter_id="eastmoney.business.test",
                metric_code=metric_code,
                period_start=None,
                period_end=AS_OF,
                period_type=period_type,
                frequency="event",
                basis="reported",
                currency="N/A",
                unit="text",
                numeric_value=None,
                text_value=value,
                observed_at=AS_OF,
                available_at=AS_OF,
                available_at_basis="fetched_at",
                backtest_eligible=False,
                source_snapshot_id=attempt.snapshot_id,
                source_attempt_id=attempt.id,
                source_locator=f"test.{metric_code}",
                parser_version="test.1.0.0",
                quality_status="single_source",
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


def test_stale_optional_metric_is_omitted_instead_of_blocking(
    tmp_path: Path,
) -> None:
    session, instrument = create_dataset(tmp_path)
    with session:
        instrument.path = "cyclical"
        instrument.industry = "煤炭行业"
        source_fact = session.scalar(
            select(FactObservation).where(
                FactObservation.instrument_id == instrument.id,
            )
        )
        assert source_fact is not None
        session.add(
            FactObservation(
                fact_key="stale-normalized-roe",
                instrument_id=instrument.id,
                provider="test",
                adapter_id="test.cyclical",
                metric_code="normalized_roe_3y",
                period_start=date(2023, 1, 1),
                period_end=date(2024, 12, 31),
                period_type="annual",
                frequency="annual",
                basis="derived",
                currency="CNY",
                unit="%",
                numeric_value=10.0,
                observed_at=date(2024, 12, 31),
                available_at=date(2025, 3, 1),
                available_at_basis="notice_date",
                source_snapshot_id=source_fact.source_snapshot_id,
                source_attempt_id=source_fact.source_attempt_id,
                source_locator="test.normalized_roe_3y",
                parser_version="1.0.0",
                quality_status="single_source",
                metadata_json={},
            )
        )
        session.commit()

        result = build_valuation_packet(
            session,
            instrument_id=instrument.id,
            as_of=AS_OF,
            run_id="run:stale-optional",
            storage_root=tmp_path,
        )

        assert result.status == "accepted"
        assert result.packet is not None
        assert not any(
            issue.metric_code == "normalized_roe_3y"
            for issue in result.quality.issues
        )
        assert any(
            omission["metric_code"] == "normalized_roe_3y"
            and "已过期" in omission["reason"]
            for omission in result.quality.omissions
        )


def test_negative_book_value_builds_packet_without_fake_pb(
    tmp_path: Path,
) -> None:
    session, instrument = create_dataset(tmp_path)
    with session:
        bps = session.scalar(
            select(FactObservation).where(
                FactObservation.instrument_id == instrument.id,
                FactObservation.metric_code == "book_value_per_share",
            )
        )
        assert bps is not None
        bps.numeric_value = -1.0
        session.commit()

        result = build_valuation_packet(
            session,
            instrument_id=instrument.id,
            as_of=AS_OF,
            run_id="run:negative-book",
            storage_root=tmp_path,
        )

        assert result.status == "accepted"
        assert result.packet is not None
        assert not any(
            metric["metric_code"] == "pb"
            for metric in result.packet["derived_metrics"]
        )


def test_new_h_listing_is_excluded_while_a_market_still_builds(
    tmp_path: Path,
) -> None:
    session, instrument = create_dataset(tmp_path)
    with session:
        session.add(
            Listing(
                instrument_id=instrument.id,
                market="H",
                code="03750.HK",
                currency="HKD",
            )
        )
        session.commit()

        result = build_valuation_packet(
            session,
            instrument_id=instrument.id,
            as_of=AS_OF,
            run_id="run:new-h-listing",
            storage_root=tmp_path,
        )

        assert result.status == "accepted"
        assert result.packet is not None
        assert result.packet["codes"] == {"A": "600036.SH"}
        assert any(
            "H 市场上市时间或历史样本不足" in warning
            for warning in result.packet["data_quality"]["warnings"]
        )
        assert "ah.premium_current_pct" not in result.collection_result[
            "required_metric_codes"
        ]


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


def test_old_single_source_duplicate_is_ignored_after_crosscheck(
    tmp_path: Path,
) -> None:
    session, instrument = create_dataset(tmp_path)
    with session:
        source = session.scalar(
            select(FactObservation).where(
                FactObservation.metric_code == "revenue",
                FactObservation.adapter_id == "eastmoney.financials.indicators",
            )
        )
        assert source is not None
        session.add(
            FactObservation(
                fact_key="old-reported-revenue",
                instrument_id=instrument.id,
                provider="eastmoney",
                adapter_id="old.reported.financials",
                metric_code="revenue",
                period_start=source.period_start,
                period_end=source.period_end,
                period_type=source.period_type,
                frequency=source.frequency,
                basis="reported",
                currency="CNY",
                unit="CNY",
                numeric_value=source.numeric_value,
                text_value=None,
                observed_at=source.observed_at,
                available_at=source.available_at,
                available_at_basis="fetched_at",
                backtest_eligible=False,
                source_snapshot_id=source.source_snapshot_id,
                source_attempt_id=source.source_attempt_id,
                source_locator="old.reported.revenue",
                parser_version="old.1.0.0",
                quality_status="single_source",
            )
        )
        session.commit()

        result = build_valuation_packet(
            session,
            instrument_id=instrument.id,
            as_of=AS_OF,
            run_id="run:old-duplicate",
            storage_root=tmp_path,
        )

        assert result.status == "accepted"
        assert result.packet is not None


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
    broker = Instrument(name="券商", asset_type="stock", industry="证券")
    coal = Instrument(name="煤炭", asset_type="stock", industry="煤炭行业")
    etf = Instrument(name="ETF", asset_type="etf", industry="")
    explicit_bank = Instrument(name="招商银行", asset_type="stock", industry="")
    explicit_insurer = Instrument(name="中国平安", asset_type="stock", industry="")
    non_insurer_with_pingan_name = Instrument(
        name="平安电工",
        asset_type="stock",
        industry="电工机械",
    )
    fuyao = Instrument(
        name="福耀玻璃",
        asset_type="stock",
        industry="汽车零部件",
        path="cyclical",
    )
    building_glass = Instrument(
        name="玻璃制造公司",
        asset_type="stock",
        industry="建材-玻璃制造",
    )
    assert classify_path(bank) == "financial"
    assert classify_path(broker) == "financial"
    assert classify_path(coal) == "cyclical"
    assert classify_path(etf) == "etf"
    assert classify_path(explicit_bank) == "financial"
    assert classify_path(explicit_insurer) == "financial"
    assert classify_path(non_insurer_with_pingan_name) == "stable"
    assert classify_path(fuyao) == "stable"
    assert classify_path(building_glass) == "cyclical"
    financial_codes = {
        requirement.metric_code for requirement in requirements_for("financial")
    }
    assert {"revenue", "net_profit_parent", "roe_weighted"} <= financial_codes
    cyclical_codes = {
        requirement.metric_code for requirement in requirements_for("cyclical")
    }
    assert {
        "revenue",
        "net_profit_parent",
        "normalized_roe_3y",
        "total_assets",
        "total_liabilities",
    } <= cyclical_codes
    for path in ("financial", "stable", "cyclical", "etf"):
        codes = [item.metric_code for item in requirements_for(path)]
        assert len(codes) == len(set(codes))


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
            "valuation-api",
            "valuation",
            "prepare",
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
        Listing(
            instrument_id=instrument.id,
            market="H",
            code="03750.HK",
            currency="HKD",
        )
    )
    session.commit()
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



class FakeJudgmentExecutor:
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
        business_refs = [
            item["ref"]
            for item in summary["evidence_index"]
            if item["label"].startswith(("business.", "company."))
        ]
        fixture = Path(__file__).parent / "fixtures" / "valuation" / "llm_judgment.json"
        judgment = json.loads(fixture.read_text(encoding="utf-8"))
        judgment["packet_sha256"] = summary["packet_sha256"]
        judgment["path_decision"]["evidence_refs"] = [roe_ref]
        judgment["business_analysis"]["evidence_refs"] = business_refs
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


def test_valuation_publishes_and_rebuilds_ranking_immediately(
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

    report = run_valuation(
        session,
        job,
        Settings(
            storage_root=tmp_path,
            valuation_llm_enabled=True,
        ),
        judgment_executor=FakeJudgmentExecutor(),
    )
    session.refresh(job)
    assert report.status == "published"
    assert report.source == "valuation"
    assert job.details["data_policy"] == "stored_snapshot"
    run = session.get(ValuationRun, report.valuation_run_id)
    assert run is not None
    assert run.status == "published"
    assert run.bundle_path is not None
    assert job.related_valuation_run_id == run.id
    assert [market.listing.market for market in report.markets] == ["A"]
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
    assert job.details["valuation_pipeline"]["valuation_published"] is True
    assert job.details["valuation_pipeline"]["ranking_modified"] is True
    assert job.phase == "published"
    ai_run = session.scalar(select(AiRun).where(AiRun.job_id == job.id))
    assert ai_run is not None
    assert ai_run.status == "completed"
    assert ai_run.model == "deepseek-flash"
    assert ai_run.input_tokens == 100
    assert ai_run.cached_input_tokens == 0
    assert ai_run.output_tokens == 40
    event_phases = [
        event["phase"] for event in job.details["debug_events"]
    ]
    assert "loading_evidence" in event_phases
    assert "building_packet" in event_phases
    assert "judgment" in event_phases
    assert "calculating" in event_phases
    assert "assembling" in event_phases
    assert "published" in event_phases
    assert session.query(RankingEntry).count() > 0


def test_blocked_judgment_error_surfaces_in_job_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session, instrument = create_dataset(tmp_path)
    job = JobRun(
        job_type="valuation_refresh",
        trigger="manual",
        scope=f"instrument:{instrument.id}",
        status="running",
        phase="valuing",
        idempotency_key="judgment-blocked-detail",
    )
    session.add(job)
    session.commit()
    monkeypatch.setattr(
        pipeline_module,
        "_run_valuation_pipeline",
        lambda *args, **kwargs: {
            "status": "blocked",
            "judgment_status": "blocked",
            "judgment_error": {
                "error_code": "judgment_execution_error",
                "message": "assumption has no configured range: dividend_tax_rate_a",
            },
            "blocking_errors": [],
            "card_errors": [],
            "model_errors": [],
        },
    )

    with pytest.raises(ValuationBlocked) as raised:
        run_valuation(
            session,
            job,
            Settings(storage_root=tmp_path),
        )

    assert "dividend_tax_rate_a" in str(raised.value)
    assert raised.value.details["judgment_error"]["error_code"] == (
        "judgment_execution_error"
    )


def test_pb_stress_assumption_is_converted_to_share_price() -> None:
    packet = {
        "facts": [
            {
                "metric_code": "book_value_per_share",
                "value": 46.87,
            },
            {"metric_code": "quote.price_a", "value": 100.0},
            {"metric_code": "quote.price_h", "value": 100.0},
            {"metric_code": "macro.hkd_cny", "value": 1.0},
        ]
    }
    judgment = {
        "assumptions": [
            {
                "key": "stress_price",
                "value": 0.7,
                "unit": "倍PB",
                "reason": "压力情景",
            }
        ]
    }

    normalized = _normalize_stress_assumptions(judgment, packet)
    stress = normalized["assumptions"][0]
    assert stress["value"] == pytest.approx(32.809)
    assert stress["unit"] == "CNY/股"


def test_market_stress_prices_use_their_own_price_caps() -> None:
    packet = {
        "facts": [
            {
                "metric_code": "book_value_per_share",
                "value": 20.392,
            },
            {"metric_code": "quote.price_a", "value": 25.15},
            {"metric_code": "quote.price_h", "value": 20.18},
            {"metric_code": "macro.hkd_cny", "value": 0.8556},
        ]
    }
    judgment = {
        "assumptions": [
            {
                "key": "stress_price",
                "value": 18.35,
                "unit": "CNY/股",
                "reason": "A 股压力价",
            },
            {
                "key": "stress_price_h",
                "value": 14.68,
                "unit": "CNY/股",
                "reason": "H 股压力价",
            },
        ]
    }

    normalized = _normalize_stress_assumptions(judgment, packet)
    assumptions = {
        item["key"]: item["value"]
        for item in normalized["assumptions"]
    }

    assert assumptions["stress_price"] == pytest.approx(18.35)
    assert assumptions["stress_price_h"] == pytest.approx(
        round(20.18 * 0.8556 * 0.75, 4)
    )


def test_previous_judgment_drops_retired_quality_gate() -> None:
    judgment = json.loads(
        (
            Path(__file__).parent
            / "fixtures"
            / "valuation"
            / "llm_judgment.json"
        ).read_text(encoding="utf-8")
    )
    judgment["quality_judgment"]["gate_pass"] = True

    normalized = _normalize_previous_judgment(judgment)

    assert normalized is not None
    assert "gate_pass" not in normalized["quality_judgment"]


def test_negative_peg_growth_is_blocked_without_changing_value() -> None:
    judgment = {
        "model_selection": [{"model_id": "peg"}],
        "assumptions": [
            {"key": "growth_pct", "value": -3.3, "reason": "一致预期"},
        ],
    }

    error = pipeline_module._model_input_error(judgment)

    assert error == {
        "error_code": "peg_growth_nonpositive",
        "message": "PEG 不适用于非正增长：growth_pct=-3.30%",
    }
    assert judgment["assumptions"][0]["value"] == -3.3
