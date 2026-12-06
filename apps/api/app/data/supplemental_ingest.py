from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from sqlalchemy.orm import Session

from app.data.attempts import AttemptRecorder
from app.data.collectors.base import HttpCapture
from app.data.collectors.dividends import EastmoneyDividendAdapter
from app.data.collectors.eastmoney import EastmoneyReportBatch
from app.data.collectors.forecasts import EastmoneyForecastAdapter
from app.data.collectors.valuation_history import EastmoneyValuationHistoryAdapter
from app.data.errors import ErrorCode
from app.data.facts import FactDraft, FactStore
from app.data.normalizers.dividends import normalize_dividend_rows
from app.data.normalizers.forecasts import normalize_forecast_rows
from app.data.normalizers.valuation_history import normalize_valuation_history_rows
from app.data.policies import RetryPolicy, SnapshotLimits
from app.models import FactObservation, SourceFetchAttempt

Normalizer = Callable[
    [tuple[int, int | None], date],
    list[FactDraft],
]


@dataclass(frozen=True)
class SingleSourceIngestionResult:
    status: str
    facts: list[FactObservation]
    attempt_ids: list[int]
    snapshot_id: int | None
    error_code: str | None = None


def ingest_eastmoney_dividends(
    session: Session,
    *,
    storage_root: Path,
    instrument_id: int,
    security_code: str,
    run_id: str,
    market: str = "A",
    limits: SnapshotLimits,
    retry_policy: RetryPolicy,
    adapter: EastmoneyDividendAdapter | None = None,
) -> SingleSourceIngestionResult:
    collector = adapter or EastmoneyDividendAdapter(
        limits=limits,
        retry_policy=retry_policy,
    )
    report = collector.fetch(security_code)
    return _ingest_single_source(
        session,
        storage_root=storage_root,
        instrument_id=instrument_id,
        run_id=run_id,
        metric_group="dividends",
        market=market,
        report=report,
        limits=limits,
        normalize=lambda ids, fallback: normalize_dividend_rows(
            list(report.rows),
            instrument_id=instrument_id,
            source_snapshot_id=ids[0],
            source_attempt_id=ids[1],
            fallback_available_at=fallback,
            fallback_available_at_basis=report.capture.available_at_basis,
        ),
    )


def ingest_eastmoney_valuation_history(
    session: Session,
    *,
    storage_root: Path,
    instrument_id: int,
    security_code: str,
    run_id: str,
    market: str = "A",
    limits: SnapshotLimits,
    retry_policy: RetryPolicy,
    adapter: EastmoneyValuationHistoryAdapter | None = None,
    scope_metric_codes: bool = False,
) -> SingleSourceIngestionResult:
    collector = adapter or EastmoneyValuationHistoryAdapter(
        limits=limits,
        retry_policy=retry_policy,
    )
    report = collector.fetch(security_code)
    return _ingest_single_source(
        session,
        storage_root=storage_root,
        instrument_id=instrument_id,
        run_id=run_id,
        metric_group="valuation_history",
        market=market,
        report=report,
        limits=limits,
        normalize=lambda ids, fallback: normalize_valuation_history_rows(
            list(report.rows),
            instrument_id=instrument_id,
            source_snapshot_id=ids[0],
            source_attempt_id=ids[1],
            fetched_at=fallback,
            market=market if scope_metric_codes else None,
        ),
    )


def ingest_eastmoney_forecasts(
    session: Session,
    *,
    storage_root: Path,
    instrument_id: int,
    security_code: str,
    run_id: str,
    market: str = "A",
    limits: SnapshotLimits,
    retry_policy: RetryPolicy,
    adapter: EastmoneyForecastAdapter | None = None,
) -> SingleSourceIngestionResult:
    collector = adapter or EastmoneyForecastAdapter(
        limits=limits,
        retry_policy=retry_policy,
    )
    report = collector.fetch(security_code)
    return _ingest_single_source(
        session,
        storage_root=storage_root,
        instrument_id=instrument_id,
        run_id=run_id,
        metric_group="forecasts",
        market=market,
        report=report,
        limits=limits,
        normalize=lambda ids, fallback: normalize_forecast_rows(
            list(report.rows),
            instrument_id=instrument_id,
            source_snapshot_id=ids[0],
            source_attempt_id=ids[1],
            fallback_available_at=fallback,
            fallback_available_at_basis=report.capture.available_at_basis,
        ),
    )


def _ingest_single_source(
    session: Session,
    *,
    storage_root: Path,
    instrument_id: int,
    run_id: str,
    metric_group: str,
    market: str,
    report: EastmoneyReportBatch,
    limits: SnapshotLimits,
    normalize: Normalizer,
) -> SingleSourceIngestionResult:
    normalize_drafts = normalize
    try:
        normalize_drafts((0, None), _fallback_date(report.capture))
    except ValueError as exc:
        report.capture.mark_invalid(
            ErrorCode.RESPONSE_SCHEMA_CHANGED,
            str(exc),
        )
    recorder = AttemptRecorder(session, storage_root, limits)
    attempts = [
        recorder.record_capture(
            capture,
            run_id=run_id,
            metric_group=metric_group,
            instrument_id=instrument_id,
            market=market,
        )
        for capture in report.captures
    ]
    final_attempt = attempts[-1]
    if report.capture.error_code is not None or final_attempt.snapshot_id is None:
        return SingleSourceIngestionResult(
            status="blocked",
            facts=[],
            attempt_ids=[attempt.id for attempt in attempts],
            snapshot_id=final_attempt.snapshot_id,
            error_code=(
                final_attempt.error_code or "adapter_output_contract_error"
            ),
        )
    drafts = normalize_drafts(
        (final_attempt.snapshot_id, final_attempt.id),
        _fallback_date(final_attempt),
    )
    facts = FactStore(session, storage_root).save_many(drafts)
    return SingleSourceIngestionResult(
        status="accepted",
        facts=facts,
        attempt_ids=[attempt.id for attempt in attempts],
        snapshot_id=final_attempt.snapshot_id,
    )


def _fallback_date(source: HttpCapture | SourceFetchAttempt) -> date:
    return source.finished_at.date()

