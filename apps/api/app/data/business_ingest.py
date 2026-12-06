from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from sqlalchemy.orm import Session

from app.data.attempts import AttemptRecorder
from app.data.collectors.business import (
    BusinessPageBatch,
    EastmoneyBusinessAdapter,
)
from app.data.collectors.eastmoney import EastmoneyReportBatch
from app.data.errors import ErrorCode
from app.data.facts import FactDraft, FactStore
from app.data.normalizers.business import normalize_business_reports
from app.data.policies import RetryPolicy, SnapshotLimits
from app.models import FactObservation


@dataclass(frozen=True)
class BusinessReportIngestion:
    report_name: str
    status: str
    attempt_ids: list[int]
    snapshot_id: int | None = None
    fact_ids: list[int] = field(default_factory=list)
    error_codes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class BusinessIngestionResult:
    status: str
    facts: list[FactObservation]
    reports: list[BusinessReportIngestion]


def ingest_eastmoney_business(
    session: Session,
    *,
    storage_root: Path,
    instrument_id: int,
    security_code: str,
    run_id: str,
    market: str,
    as_of: date,
    limits: SnapshotLimits,
    retry_policy: RetryPolicy,
    adapter: EastmoneyBusinessAdapter | None = None,
) -> BusinessIngestionResult:
    collector = adapter or EastmoneyBusinessAdapter(
        limits=limits,
        retry_policy=retry_policy,
    )
    report_set = collector.fetch(security_code)
    recorder = AttemptRecorder(session, storage_root, limits)
    reports: list[BusinessReportIngestion] = []
    references: dict[str, tuple[int, int]] = {}
    for kind, report in (
        ("operations", report_set.operations),
        ("survey", report_set.survey),
        ("mainop", report_set.mainop),
    ):
        ingestion = _record_report(
            recorder,
            report,
            kind=kind,
            run_id=run_id,
            instrument_id=instrument_id,
            market=market,
        )
        reports.append(ingestion)
        if (
            ingestion.status == "accepted"
            and ingestion.attempt_ids
            and report.capture.validation_passed
            and ingestion.snapshot_id is not None
        ):
            references[kind] = (
                ingestion.snapshot_id,
                ingestion.attempt_ids[-1],
            )
    drafts: list[FactDraft] = []
    if references:
        drafts = normalize_business_reports(
            report_set,
            instrument_id=instrument_id,
            snapshot_attempt_by_kind=references,
            fallback_available_at=as_of,
            fallback_available_at_basis="fetched_at",
        )
    facts = FactStore(session, storage_root).save_many(drafts)
    by_adapter: dict[str, list[int]] = {}
    for fact in facts:
        by_adapter.setdefault(fact.adapter_id, []).append(fact.id)
    reports = [
        BusinessReportIngestion(
            report_name=report.report_name,
            status=report.status,
            attempt_ids=report.attempt_ids,
            snapshot_id=report.snapshot_id,
            fact_ids=by_adapter.get(_adapter_id(report.report_name), []),
            error_codes=report.error_codes,
        )
        for report in reports
    ]
    accepted_kinds = {
        report.report_name
        for report in reports
        if report.status == "accepted" and report.fact_ids
    }
    status = (
        "accepted"
        if {"operations", "survey", "mainop"}.issubset(accepted_kinds)
        else "partial"
        if accepted_kinds
        else "blocked"
    )
    return BusinessIngestionResult(status=status, facts=facts, reports=reports)


def _adapter_id(report_name: str) -> str:
    return {
        "operations": "eastmoney.business.operations",
        "survey": "eastmoney.business.survey",
        "mainop": "eastmoney.business.mainop",
    }.get(report_name, "")


def _record_report(
    recorder: AttemptRecorder,
    report: BusinessPageBatch | EastmoneyReportBatch,
    *,
    kind: str,
    run_id: str,
    instrument_id: int,
    market: str,
) -> BusinessReportIngestion:
    attempts = [
        recorder.record_capture(
            capture,
            run_id=run_id,
            metric_group="business",
            instrument_id=instrument_id,
            market=market,
        )
        for capture in report.captures
    ]
    final_attempt = attempts[-1]
    if report.capture.error_code is not None or final_attempt.snapshot_id is None:
        return BusinessReportIngestion(
            report_name=kind,
            status="blocked",
            attempt_ids=[attempt.id for attempt in attempts],
            error_codes=[
                final_attempt.error_code
                or ErrorCode.ADAPTER_OUTPUT_CONTRACT_ERROR.value
            ],
        )
    return BusinessReportIngestion(
        report_name=kind,
        status="accepted",
        attempt_ids=[attempt.id for attempt in attempts],
        snapshot_id=final_attempt.snapshot_id,
    )
