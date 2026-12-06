from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.orm import Session

from app.data.attempts import AttemptRecorder
from app.data.collectors.bank_disclosures import EastmoneyBankDisclosureAdapter
from app.data.facts import FactStore
from app.data.normalizers.bank_disclosures import normalize_bank_disclosure_reports
from app.data.policies import RetryPolicy, SnapshotLimits
from app.models import FactObservation


@dataclass(frozen=True)
class BankDisclosureIngestionResult:
    status: str
    facts: list[FactObservation]
    attempt_ids: list[int]
    report_kinds: list[str] = field(default_factory=list)
    error_code: str | None = None


def ingest_eastmoney_bank_disclosures(
    session: Session,
    *,
    storage_root: Path,
    instrument_id: int,
    security_code: str,
    run_id: str,
    market: str = "A",
    limits: SnapshotLimits,
    retry_policy: RetryPolicy,
    adapter: EastmoneyBankDisclosureAdapter | None = None,
) -> BankDisclosureIngestionResult:
    collector = adapter or EastmoneyBankDisclosureAdapter(
        limits=limits,
        retry_policy=retry_policy,
    )
    report_set = collector.fetch(security_code)
    recorder = AttemptRecorder(session, storage_root, limits)
    attempt_ids = [
        recorder.record_capture(
            capture,
            run_id=run_id,
            metric_group="bank_disclosures",
            instrument_id=instrument_id,
            market=market,
        ).id
        for capture in report_set.listing_captures
    ]
    references: dict[str, tuple[int, int]] = {}
    accepted_kinds: list[str] = []
    for report in report_set.reports:
        report_attempts = [
            recorder.record_capture(
                capture,
                run_id=run_id,
                metric_group=f"bank_disclosures_{report.kind}",
                instrument_id=instrument_id,
                market=market,
            )
            for capture in report.captures
        ]
        attempt_ids.extend(attempt.id for attempt in report_attempts)
        pdf_attempt = report_attempts[-1]
        if (
            report.pdf_capture.error_code is not None
            or pdf_attempt.snapshot_id is None
        ):
            continue
        references[report.kind] = (pdf_attempt.snapshot_id, pdf_attempt.id)
        accepted_kinds.append(report.kind)

    drafts = normalize_bank_disclosure_reports(
        list(report_set.reports),
        instrument_id=instrument_id,
        snapshot_attempt_by_kind=references,
    )
    facts = FactStore(session, storage_root).save_many(drafts) if drafts else []
    expected_kinds = {"quarter", "interim", "annual_summary"}
    status = (
        "accepted"
        if expected_kinds.issubset(set(accepted_kinds)) and facts
        else "partial"
        if facts
        else "blocked"
    )
    return BankDisclosureIngestionResult(
        status=status,
        facts=facts,
        attempt_ids=attempt_ids,
        report_kinds=accepted_kinds,
        error_code=None if facts else "bank_disclosures_empty",
    )
