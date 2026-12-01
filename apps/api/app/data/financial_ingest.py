from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path

from sqlalchemy.orm import Session

from app.data.attempts import AttemptRecorder
from app.data.collectors.base import HttpCapture
from app.data.collectors.eastmoney import EastmoneyReportBatch
from app.data.collectors.financials import EastmoneyFinancialAdapter
from app.data.errors import ErrorCode
from app.data.facts import CrosscheckResult, FactDraft, FactStore, crosscheck_facts
from app.data.normalizers.financials import normalize_financial_rows
from app.data.policies import RetryPolicy, SnapshotLimits
from app.data.source_policies import FINANCIAL_CROSSCHECK_TOLERANCE_PCT
from app.models import FactObservation, SourceFetchAttempt


@dataclass(frozen=True)
class ReportIngestion:
    report_name: str
    status: str
    attempt_ids: list[int]
    fact_ids: list[int]
    error_codes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class FinancialIngestionResult:
    status: str
    facts: list[FactObservation]
    crosschecks: list[CrosscheckResult]
    reports: list[ReportIngestion]


def ingest_eastmoney_financials(
    session: Session,
    *,
    storage_root: Path,
    instrument_id: int,
    security_code: str,
    run_id: str,
    market: str = "A",
    limits: SnapshotLimits,
    retry_policy: RetryPolicy,
    adapter: EastmoneyFinancialAdapter | None = None,
) -> FinancialIngestionResult:
    collector = adapter or EastmoneyFinancialAdapter(
        limits=limits,
        retry_policy=retry_policy,
    )
    report_set = collector.fetch(security_code)
    recorder = AttemptRecorder(session, storage_root, limits)
    all_drafts: list[FactDraft] = []
    reports: list[ReportIngestion] = []
    for report in report_set.reports:
        ingestion, drafts = _ingest_report(
            session,
            recorder=recorder,
            report=report,
            instrument_id=instrument_id,
            run_id=run_id,
            market=market,
        )
        reports.append(ingestion)
        all_drafts.extend(drafts)

    facts = FactStore(session, storage_root).save_many(all_drafts)
    fact_ids = sorted({fact.id for fact in facts})
    crosschecks = crosscheck_facts(
        session,
        instrument_id,
        checks=FINANCIAL_CROSSCHECK_TOLERANCE_PCT,
        fact_ids=fact_ids,
    )
    status = _ingestion_status(reports, crosschecks)
    reports = [
        replace(
            report,
            fact_ids=[
                fact.id
                for fact in facts
                if fact.adapter_id == _adapter_id_for_report(report.report_name)
            ],
        )
        for report in reports
    ]
    return FinancialIngestionResult(
        status=status,
        facts=facts,
        crosschecks=crosschecks,
        reports=reports,
    )


def _ingest_report(
    session: Session,
    *,
    recorder: AttemptRecorder,
    report: EastmoneyReportBatch,
    instrument_id: int,
    run_id: str,
    market: str,
) -> tuple[ReportIngestion, list[FactDraft]]:
    try:
        _validate_financial_rows(report, instrument_id)
    except ValueError as exc:
        report.capture.mark_invalid(
            ErrorCode.RESPONSE_SCHEMA_CHANGED,
            str(exc),
        )
    attempts = [
        recorder.record_capture(
            capture,
            run_id=run_id,
            metric_group="financials",
            instrument_id=instrument_id,
            market=market,
        )
        for capture in report.captures
    ]
    final_attempt = attempts[-1]
    if report.capture.error_code is not None or final_attempt.snapshot_id is None:
        return (
            ReportIngestion(
                report_name=report.report_name,
                status="blocked",
                attempt_ids=[attempt.id for attempt in attempts],
                fact_ids=[],
                error_codes=[
                    final_attempt.error_code
                    or "adapter_output_contract_error"
                ],
            ),
            [],
        )
    drafts = normalize_financial_rows(
        list(report.rows),
        report_name=report.report_name,
        adapter_id=report.adapter_id,
        instrument_id=instrument_id,
        source_snapshot_id=final_attempt.snapshot_id,
        source_attempt_id=final_attempt.id,
        fallback_available_at=_fallback_date(final_attempt),
        fallback_available_at_basis=report.capture.available_at_basis,
    )
    return (
        ReportIngestion(
            report_name=report.report_name,
            status="accepted",
            attempt_ids=[attempt.id for attempt in attempts],
            fact_ids=[],
        ),
        drafts,
    )


def _validate_financial_rows(
    report: EastmoneyReportBatch,
    instrument_id: int,
) -> None:
    if report.capture.error_code is not None:
        return
    normalize_financial_rows(
        list(report.rows),
        report_name=report.report_name,
        adapter_id=report.adapter_id,
        instrument_id=instrument_id,
        source_snapshot_id=0,
        source_attempt_id=None,
        fallback_available_at=_fallback_date(report.capture),
        fallback_available_at_basis=report.capture.available_at_basis,
    )


def _ingestion_status(
    reports: list[ReportIngestion],
    crosschecks: list[CrosscheckResult],
) -> str:
    if any(result.status == "conflicted" for result in crosschecks):
        return "blocked"
    passed_metrics = {
        result.metric_code
        for result in crosschecks
        if result.status == "passed"
    }
    if not {"revenue", "net_profit_parent"}.issubset(passed_metrics):
        return "blocked"
    if any(report.status != "accepted" for report in reports):
        return "partial"
    return "accepted"


def _fallback_date(source: HttpCapture | SourceFetchAttempt) -> date:
    return source.finished_at.date()


def _adapter_id_for_report(report_name: str) -> str:
    return {
        "RPT_F10_FINANCE_MAINFINADATA": "eastmoney.financials.indicators",
        "RPT_DMSK_FN_INCOME": "eastmoney.financials.income",
        "RPT_DMSK_FN_BALANCE": "eastmoney.financials.balance",
    }[report_name]

