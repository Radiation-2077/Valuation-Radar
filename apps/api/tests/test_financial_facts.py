from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.data.collectors.financials import EastmoneyFinancialAdapter
from app.data.collectors.forecasts import EastmoneyForecastAdapter
from app.data.errors import ValuationDataError
from app.data.facts import FactStore
from app.data.financial_ingest import ingest_eastmoney_financials
from app.data.normalizers.dividends import normalize_dividend_rows
from app.data.normalizers.financials import (
    normalize_financial_rows,
    period_for_report_date,
    quarter_single_value,
    ttm_value,
)
from app.data.normalizers.valuation_history import normalize_component_rows
from app.data.policies import RetryPolicy, SnapshotLimits
from app.data.supplemental_ingest import (
    ingest_eastmoney_dividends,
    ingest_eastmoney_forecasts,
    ingest_eastmoney_valuation_history,
)
from app.db.base import Base
from app.models import FactObservation, Instrument, SourceSnapshot

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "eastmoney"
REPORT_FILES = {
    "RPT_F10_FINANCE_MAINFINADATA": "indicators.json",
    "RPT_DMSK_FN_INCOME": "income.json",
    "RPT_DMSK_FN_BALANCE": "balance.json",
    "RPT_SHAREBONUS_DET": "dividends.json",
    "RPT_VALUEANALYSIS_DET": "valuation_history.json",
}
LIMITS = SnapshotLimits(
    max_response_bytes=2_097_152,
    max_decompressed_bytes=2_097_152,
    max_total_run_snapshot_bytes=8_388_608,
    snapshot_snippet_bytes=8192,
    snapshot_retention_days=365,
)
RETRY = RetryPolicy(max_attempts=1, backoff_seconds=(0,))


def load_report(name: str) -> dict[str, Any]:
    return json.loads((FIXTURE_DIR / REPORT_FILES[name]).read_text(encoding="utf-8"))


def eastmoney_client(
    *,
    transform: dict[str, Any] | None = None,
    failures: set[str] | None = None,
) -> httpx.Client:
    transformed = transform or {}
    failed = failures or set()

    def handler(request: httpx.Request) -> httpx.Response:
        report_name = request.url.params.get("reportName")
        assert report_name in REPORT_FILES
        if report_name in failed:
            return httpx.Response(
                200,
                content=b"<!doctype html><html>challenge</html>",
                headers={"content-type": "text/html"},
            )
        payload = transformed.get(report_name) or load_report(report_name)
        return httpx.Response(
            200,
            content=json.dumps(payload, ensure_ascii=False).encode(),
            headers={"content-type": "application/json; charset=utf-8"},
        )

    return httpx.Client(transport=httpx.MockTransport(handler))


def eastmoney_client_with_raw_report(report_name: str, body: bytes) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        current = request.url.params.get("reportName")
        if current == report_name:
            return httpx.Response(
                200,
                content=body,
                headers={"content-type": "application/json"},
            )
        assert current in REPORT_FILES
        payload = load_report(current)
        return httpx.Response(
            200,
            content=json.dumps(payload).encode(),
            headers={"content-type": "application/json"},
        )

    return httpx.Client(transport=httpx.MockTransport(handler))


def session_for(tmp_path: Path) -> tuple[Session, Instrument]:
    engine = create_engine(f"sqlite:///{tmp_path / 'facts.db'}")
    Base.metadata.create_all(engine)
    session = Session(engine)
    instrument = Instrument(name="招商银行")
    session.add(instrument)
    session.commit()
    return session, instrument


def test_eastmoney_financials_ingest_ytd_facts_and_crosschecks(
    tmp_path: Path,
) -> None:
    session, instrument = session_for(tmp_path)
    adapter = EastmoneyFinancialAdapter(
        client=eastmoney_client(),
        limits=LIMITS,
        retry_policy=RETRY,
    )
    with session:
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
        session.commit()

        assert result.status == "accepted"
        assert all(report.status == "accepted" for report in result.reports)
        q3_revenue = session.scalars(
            select(FactObservation).where(
                FactObservation.metric_code == "revenue",
            )
        ).all()
        q3_revenue = [
            fact
            for fact in q3_revenue
            if fact.period_end.isoformat() == "2026-09-30"
        ]
        assert len(q3_revenue) == 2
        assert {fact.quality_status for fact in q3_revenue} == {"crosschecked"}
        assert {fact.adapter_id for fact in q3_revenue} == {
            "eastmoney.financials.indicators",
            "eastmoney.financials.income",
        }
        assert all(fact.period_type == "ytd" for fact in q3_revenue)
        assert all(fact.period_start.isoformat() == "2026-01-01" for fact in q3_revenue)
        assert all(fact.available_at.isoformat() == "2026-10-31" for fact in q3_revenue)
        assert all(fact.backtest_eligible for fact in q3_revenue)
        assert all(fact.source_snapshot_id for fact in q3_revenue)
        assert all(fact.source_attempt_id for fact in q3_revenue)
        assert all(
            ".TOTAL" in fact.source_locator or ".PARENT" in fact.source_locator
            for fact in q3_revenue
        )

        roe = session.scalar(
            select(FactObservation).where(
                FactObservation.metric_code == "roe_weighted",
                FactObservation.period_end == date(2026, 9, 30),
            )
        )
        assert roe is not None
        assert roe.quality_status == "single_source"


def test_financial_ingestion_is_idempotent(tmp_path: Path) -> None:
    session, instrument = session_for(tmp_path)
    adapter = EastmoneyFinancialAdapter(
        client=eastmoney_client(),
        limits=LIMITS,
        retry_policy=RETRY,
    )
    with session:
        first = ingest_eastmoney_financials(
            session,
            storage_root=tmp_path,
            instrument_id=instrument.id,
            security_code="600036",
            run_id="run:first",
            limits=LIMITS,
            retry_policy=RETRY,
            adapter=adapter,
        )
        session.commit()
        fact_count = session.scalar(select(func.count()).select_from(FactObservation))
        snapshot_count = session.scalar(select(func.count()).select_from(SourceSnapshot))

        second = ingest_eastmoney_financials(
            session,
            storage_root=tmp_path,
            instrument_id=instrument.id,
            security_code="600036",
            run_id="run:second",
            limits=LIMITS,
            retry_policy=RETRY,
            adapter=adapter,
        )
        session.commit()

        assert first.status == second.status == "accepted"
        assert session.scalar(select(func.count()).select_from(FactObservation)) == fact_count
        assert session.scalar(select(func.count()).select_from(SourceSnapshot)) == snapshot_count


def test_financial_normalizer_derives_ttm_eps_profit_and_roe() -> None:
    rows = [
        {
            "REPORT_DATE": "2026-09-30 00:00:00",
            "NOTICE_DATE": "2026-10-31 00:00:00",
            "CURRENCY": "CNY",
            "EPSJB": 4.57,
            "PARENTNETPROFIT": 116_476_000_000,
            "TOTAL_EQUITY_PK": 1_390_466_000_000,
        },
        {
            "REPORT_DATE": "2025-12-31 00:00:00",
            "NOTICE_DATE": "2026-03-28 00:00:00",
            "CURRENCY": "CNY",
            "EPSJB": 5.70,
            "PARENTNETPROFIT": 150_181_000_000,
            "TOTAL_EQUITY_PK": 1_280_899_000_000,
        },
        {
            "REPORT_DATE": "2025-09-30 00:00:00",
            "NOTICE_DATE": "2025-10-30 00:00:00",
            "CURRENCY": "CNY",
            "EPSJB": 4.43,
            "PARENTNETPROFIT": 113_772_000_000,
            "TOTAL_EQUITY_PK": 1_275_136_000_000,
        },
    ]
    drafts = normalize_financial_rows(
        rows,
        report_name="RPT_F10_FINANCE_MAINFINADATA",
        adapter_id="eastmoney.financials.indicators",
        instrument_id=1,
        source_snapshot_id=1,
        source_attempt_id=1,
        fallback_available_at=date(2026, 12, 1),
        fallback_available_at_basis="fetched_at",
    )
    derived = {
        draft.metric_code: draft
        for draft in drafts
        if draft.period_end == date(2026, 9, 30)
        and draft.period_type == "ttm"
    }
    assert derived["eps_ttm_basic"].numeric_value == pytest.approx(5.84)
    assert derived["net_profit_ttm"].numeric_value == pytest.approx(
        150_181_000_000 - 113_772_000_000 + 116_476_000_000
    )
    expected_roe = (
        (150_181_000_000 - 113_772_000_000 + 116_476_000_000)
        / ((1_390_466_000_000 + 1_275_136_000_000) / 2)
        * 100
    )
    assert derived["roe_ttm"].numeric_value == pytest.approx(expected_roe)
    assert derived["eps_ttm_basic"].available_at == date(2026, 10, 31)
    assert derived["eps_ttm_basic"].metadata["formula"] == (
        "prior_annual - prior_ytd + current_ytd"
    )


def test_dividend_normalizer_derives_trailing_cash_per_share() -> None:
    drafts = normalize_dividend_rows(
        load_report("RPT_SHAREBONUS_DET")["result"]["data"],
        instrument_id=1,
        source_snapshot_id=1,
        source_attempt_id=1,
        fallback_available_at=date(2026, 12, 1),
        fallback_available_at_basis="fetched_at",
    )
    ttm = next(
        draft
        for draft in drafts
        if draft.metric_code == "dividend.cash_per_share_ttm"
    )
    assert ttm.numeric_value == pytest.approx(1.003 + 1.013)
    assert ttm.period_type == "ttm"
    assert len(ttm.metadata["components"]) == 2


def test_dividend_normalizer_ignores_announced_but_not_ex_dividend_plans() -> None:
    rows = list(load_report("RPT_SHAREBONUS_DET")["result"]["data"])
    rows.insert(
        0,
        {
            "REPORT_DATE": "2026-06-30 00:00:00",
            "NOTICE_DATE": "2026-12-05 00:00:00",
            "EX_DIVIDEND_DATE": None,
            "ASSIGN_PROGRESS": "董事会决议通过",
            "PRETAX_BONUS_RMB": 10.43,
            "DIVIDENT_RATIO": 0.024727358938,
            "IMPL_PLAN_PROFILE": "10派10.43元(含税)",
        },
    )
    drafts = normalize_dividend_rows(
        rows,
        instrument_id=1,
        source_snapshot_id=1,
        source_attempt_id=1,
        fallback_available_at=date(2026, 12, 6),
        fallback_available_at_basis="fetched_at",
    )
    ttm = next(
        draft
        for draft in drafts
        if draft.metric_code == "dividend.cash_per_share_ttm"
    )

    assert ttm.numeric_value == pytest.approx(1.003 + 1.013)
    assert all(
        component["ex_dividend_date"] != "2026-12-05"
        for component in ttm.metadata["components"]
    )


def test_forecast_consensus_derives_company_growth(tmp_path: Path) -> None:
    session, instrument = session_for(tmp_path)
    payload = {
        "jgyc": [
            {
                "SECURITY_CODE": "002594",
                "ORG_NAME_ABBR": "近六月平均",
                "PUBLISH_DATE": "2026-12-06 00:00:00",
                "YEAR1": 2025,
                "YEAR_MARK1": "A",
                "EPS1": 3.5777,
                "YEAR2": 2026,
                "YEAR_MARK2": "E",
                "EPS2": 4.012,
                "YEAR3": 2027,
                "YEAR_MARK3": "E",
                "EPS3": 5.3481,
                "YEAR4": 2028,
                "YEAR_MARK4": "E",
                "EPS4": 6.4972,
            }
        ]
    }
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json=payload,
                headers={"content-type": "application/json"},
            )
        )
    )
    adapter = EastmoneyForecastAdapter(
        client=client,
        limits=LIMITS,
        retry_policy=RETRY,
    )

    with session:
        result = ingest_eastmoney_forecasts(
            session,
            storage_root=tmp_path,
            instrument_id=instrument.id,
            security_code="002594",
            run_id="run:forecasts",
            limits=LIMITS,
            retry_policy=RETRY,
            adapter=adapter,
        )
        session.commit()

        assert result.status == "accepted"
        growth = session.scalar(
            select(FactObservation).where(
                FactObservation.metric_code == "consensus.eps_growth_next_fy"
            )
        )
        cagr = session.scalar(
            select(FactObservation).where(
                FactObservation.metric_code == "consensus.eps_cagr_3y"
            )
        )
        assert growth is not None
        assert growth.numeric_value == pytest.approx(12.14, abs=0.02)
        assert cagr is not None
        assert cagr.numeric_value == pytest.approx(22.0, abs=0.05)
        assert cagr.available_at == date(2026, 12, 6)


def test_source_conflict_blocks_and_never_chooses_a_value(tmp_path: Path) -> None:
    session, instrument = session_for(tmp_path)
    income = load_report("RPT_DMSK_FN_INCOME")
    income["result"]["data"][0]["TOTAL_OPERATE_INCOME"] *= 1.02
    adapter = EastmoneyFinancialAdapter(
        client=eastmoney_client(transform={"RPT_DMSK_FN_INCOME": income}),
        limits=LIMITS,
        retry_policy=RETRY,
    )
    with session:
        result = ingest_eastmoney_financials(
            session,
            storage_root=tmp_path,
            instrument_id=instrument.id,
            security_code="600036",
            run_id="run:conflict",
            limits=LIMITS,
            retry_policy=RETRY,
            adapter=adapter,
        )
        session.commit()

        assert result.status == "blocked"
        assert any(check.status == "conflicted" for check in result.crosschecks)
        conflicted = session.scalars(
            select(FactObservation).where(
                FactObservation.metric_code == "revenue",
                FactObservation.quality_status == "conflicted",
            )
        ).all()
        assert len(conflicted) == 2
        assert len({fact.numeric_value for fact in conflicted}) == 2


def test_invalid_json_report_does_not_create_facts(tmp_path: Path) -> None:
    session, instrument = session_for(tmp_path)
    adapter = EastmoneyFinancialAdapter(
        client=eastmoney_client(failures={"RPT_DMSK_FN_INCOME"}),
        limits=LIMITS,
        retry_policy=RETRY,
    )
    with session:
        result = ingest_eastmoney_financials(
            session,
            storage_root=tmp_path,
            instrument_id=instrument.id,
            security_code="600036",
            run_id="run:html",
            limits=LIMITS,
            retry_policy=RETRY,
            adapter=adapter,
        )
        session.commit()

        assert result.status == "blocked"
        income_report = next(
            report
            for report in result.reports
            if report.report_name == "RPT_DMSK_FN_INCOME"
        )
        assert income_report.status == "blocked"
        assert income_report.fact_ids == []
        assert session.scalar(
            select(func.count())
            .select_from(FactObservation)
            .where(FactObservation.adapter_id == "eastmoney.financials.income")
        ) == 0


@pytest.mark.parametrize(
    ("body_name", "expected_code"),
    [
        ("empty.json", "empty_response"),
        ("truncated.json", "content_decode_error"),
    ],
)
def test_empty_or_truncated_financial_response_is_blocked(
    tmp_path: Path,
    body_name: str,
    expected_code: str,
) -> None:
    session, instrument = session_for(tmp_path)
    body = (FIXTURE_DIR / body_name).read_bytes()
    adapter = EastmoneyFinancialAdapter(
        client=eastmoney_client_with_raw_report(
            "RPT_F10_FINANCE_MAINFINADATA",
            body,
        ),
        limits=LIMITS,
        retry_policy=RETRY,
    )
    with session:
        result = ingest_eastmoney_financials(
            session,
            storage_root=tmp_path,
            instrument_id=instrument.id,
            security_code="600036",
            run_id=f"run:{body_name}",
            limits=LIMITS,
            retry_policy=RETRY,
            adapter=adapter,
        )
        session.commit()

        indicator = next(
            report
            for report in result.reports
            if report.report_name == "RPT_F10_FINANCE_MAINFINADATA"
        )
        assert result.status == "blocked"
        assert indicator.status == "blocked"
        assert indicator.error_codes == [expected_code]
        assert indicator.fact_ids == []


def test_financial_schema_drift_blocks_whole_required_report(
    tmp_path: Path,
) -> None:
    session, instrument = session_for(tmp_path)
    indicators = load_report("RPT_F10_FINANCE_MAINFINADATA")
    indicators["result"]["data"][0].pop("REPORT_DATE")
    adapter = EastmoneyFinancialAdapter(
        client=eastmoney_client(
            transform={"RPT_F10_FINANCE_MAINFINADATA": indicators}
        ),
        limits=LIMITS,
        retry_policy=RETRY,
    )
    with session:
        result = ingest_eastmoney_financials(
            session,
            storage_root=tmp_path,
            instrument_id=instrument.id,
            security_code="600036",
            run_id="run:schema-drift",
            limits=LIMITS,
            retry_policy=RETRY,
            adapter=adapter,
        )
        session.commit()

        indicator = next(
            report
            for report in result.reports
            if report.report_name == "RPT_F10_FINANCE_MAINFINADATA"
        )
        assert result.status == "blocked"
        assert indicator.error_codes == ["response_schema_changed"]


def test_period_helpers_preserve_ytd_and_compute_ttm() -> None:
    start, period_type, frequency = period_for_report_date(date(2026, 6, 30))
    assert start.isoformat() == "2026-01-01"
    assert period_type == "ytd"
    assert frequency == "quarterly"
    assert quarter_single_value(
        year=2026,
        quarter=2,
        ytd_by_quarter={1: 37.852, 2: 76.445},
    ) == pytest.approx(38.593)
    assert ttm_value(
        previous_annual=150.181,
        previous_ytd=76.445,
        current_ytd=116.476,
    ) == pytest.approx(190.212)


def test_valuation_history_and_component_normalization(tmp_path: Path) -> None:
    session, instrument = session_for(tmp_path)
    from app.data.collectors.dividends import EastmoneyDividendAdapter
    from app.data.collectors.valuation_history import EastmoneyValuationHistoryAdapter

    dividend_adapter = EastmoneyDividendAdapter(
        client=eastmoney_client(),
        limits=LIMITS,
        retry_policy=RETRY,
    )
    valuation_adapter = EastmoneyValuationHistoryAdapter(
        client=eastmoney_client(),
        limits=LIMITS,
        retry_policy=RETRY,
    )
    with session:
        dividends = ingest_eastmoney_dividends(
            session,
            storage_root=tmp_path,
            instrument_id=instrument.id,
            security_code="600036",
            run_id="run:dividends",
            limits=LIMITS,
            retry_policy=RETRY,
            adapter=dividend_adapter,
        )
        valuation = ingest_eastmoney_valuation_history(
            session,
            storage_root=tmp_path,
            instrument_id=instrument.id,
            security_code="600036",
            run_id="run:valuation",
            limits=LIMITS,
            retry_policy=RETRY,
            adapter=valuation_adapter,
        )
        session.commit()

        assert dividends.status == "accepted"
        assert valuation.status == "accepted"
        cash = session.scalar(
            select(FactObservation).where(
                FactObservation.metric_code == "dividend.cash_per_share_pretax",
                FactObservation.period_end == date(2025, 12, 31),
            )
        )
        assert cash is not None
        assert cash.numeric_value == pytest.approx(1.003)
        preliminary_cash = session.scalar(
            select(FactObservation).where(
                FactObservation.metric_code == "dividend.cash_per_share_pretax",
                FactObservation.period_end == date(2026, 6, 30),
            )
        )
        assert preliminary_cash is None
        pb = session.scalar(
            select(FactObservation).where(
                FactObservation.metric_code == "valuation.pb_mrq",
                FactObservation.period_end == date(2026, 12, 1),
            )
        )
        assert pb is not None
        percentile = session.scalar(
            select(FactObservation).where(
                FactObservation.metric_code == "valuation.pb_percentile",
                FactObservation.period_end == date(2026, 12, 1),
            )
        )
        assert percentile is not None
        assert percentile.numeric_value == pytest.approx(200 / 3)
        assert pb.backtest_eligible is False
        assert pb.available_at_basis == "fetched_at"

        component_drafts = normalize_component_rows(
            [
                {
                    "COMPONENT_CODE": "600036",
                    "TRADE_DATE": "2026-12-01",
                    "WEIGHT_PCT": 4.5,
                    "PB": 0.9,
                }
            ],
            subject_kind="index",
            instrument_id=instrument.id,
            source_snapshot_id=pb.source_snapshot_id,
            source_attempt_id=pb.source_attempt_id,
            fallback_available_at=pb.available_at,
        )
        assert {draft.metric_code for draft in component_drafts} == {
            "index.component_weight",
            "index.component_pb",
        }
        assert component_drafts[0].metadata["component_code"] == "600036"


def test_fact_store_rejects_invalid_snapshot(tmp_path: Path) -> None:
    session, instrument = session_for(tmp_path)
    with session:
        snapshot = SourceSnapshot(
            instrument_id=instrument.id,
            provider="test",
            adapter_id="test",
            adapter_version="1.0.0",
            retrieved_at=datetime.now(),
            observed_at=None,
            available_at=None,
            available_at_basis="fetched_at",
            content_type="application/json",
            content_encoding="utf-8",
            content_bytes=2,
            content_complete=True,
            content_sha256="bad",
            storage_path="bad.json",
            validation_passed=False,
            validation_errors_json=["invalid"],
            parser_version="test",
        )
        session.add(snapshot)
        session.commit()
        drafts = normalize_component_rows(
            [
                {
                    "COMPONENT_CODE": "600036",
                    "TRADE_DATE": "2026-12-01",
                    "WEIGHT_PCT": 1,
                }
            ],
            subject_kind="index",
            instrument_id=instrument.id,
            source_snapshot_id=snapshot.id,
            source_attempt_id=None,
            fallback_available_at=date(2026, 12, 1),
        )
        with pytest.raises(ValuationDataError, match="not accepted"):
            FactStore(session, tmp_path).save_many(drafts)
