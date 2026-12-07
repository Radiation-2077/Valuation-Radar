from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, selectinload

from app.data.listing_resolver import resolve_listing_by_name
from app.models import AiRun, Instrument, JobRun, Listing, ValuationReport
from app.services.ranking import RankingService
from app.services.schedule import queue_job

_PREFIXED_CODE = re.compile(r"^(SH|SZ|BJ|HK)(\d{5,6})$")
_SUFFIXED_CODE = re.compile(r"^(\d{5,6})\.(SH|SZ|BJ|HK)$")


class InstrumentConflictError(ValueError):
    pass


class InstrumentBusyError(ValueError):
    pass


class InstrumentStateError(ValueError):
    pass


def valuation_job_context(session: Session, instrument_id: int) -> tuple[str, int]:
    published_reports = (
        session.scalar(
            select(func.count())
            .select_from(ValuationReport)
            .where(
                ValuationReport.instrument_id == instrument_id,
                ValuationReport.status == "published",
            )
        )
        or 0
    )
    return (
        "revaluation" if published_reports else "initial",
        published_reports,
    )


@dataclass(frozen=True)
class InstrumentPurgeResult:
    instrument_id: int
    name: str
    deleted_listings: int
    deleted_reports: int
    deleted_jobs: int
    job_ids: tuple[int, ...]


def normalize_listing(code: str, asset_type: str) -> tuple[str, str, str]:
    raw = code.strip().upper().replace(" ", "")
    match = _PREFIXED_CODE.fullmatch(raw)
    if match:
        prefix, digits = match.groups()
        raw = f"{digits}.{prefix}"
    match = _SUFFIXED_CODE.fullmatch(raw)
    if match:
        digits, suffix = match.groups()
    elif re.fullmatch(r"\d{6}", raw):
        digits = raw
        suffix = (
            "SH"
            if raw.startswith(("5", "6", "9"))
            else "SZ"
            if raw.startswith(("0", "1", "2", "3"))
            else "BJ"
        )
    elif re.fullmatch(r"\d{5}", raw):
        digits = raw
        suffix = "HK"
    else:
        raise ValueError(
            "证券代码格式不支持，请使用 600036、600036.SH、sh600036 或 00700.HK"
        )

    if suffix == "HK":
        return "H", f"{digits.zfill(5)}.HK", "HKD"
    market = "CN" if asset_type == "etf" else "A"
    return market, f"{digits}.{suffix}", "CNY"


def create_instrument_and_queue(
    session: Session,
    *,
    name: str,
    code: str | None,
    asset_type: str,
) -> tuple[Instrument, Listing, JobRun, JobRun]:
    normalized_name = name.strip()
    if not normalized_name:
        raise ValueError("标的名称不能为空")
    if asset_type not in {"stock", "etf"}:
        raise ValueError("资产类型必须是 stock 或 etf")

    code_values = [
        item.strip()
        for item in (code or "").split(",")
        if item.strip()
    ]
    listing_specs: list[tuple[str, str, str]] = []
    resolved_industry = ""
    if code_values:
        resolved = [
            normalize_listing(code_value, asset_type)
            for code_value in code_values
        ]
    else:
        candidates = resolve_listing_by_name(
            normalized_name,
            asset_type,
        )
        resolved_industry = candidates[0].industry if candidates else ""
        resolved = [
            (candidate.market, candidate.code, candidate.currency)
            for candidate in candidates
        ]
    for market, normalized_code, currency in resolved:
        spec = (market, normalized_code, currency)
        if spec in listing_specs:
            continue
        listing_specs.append(spec)
        existing_listing = session.scalar(
            select(Listing).where(
                Listing.market == market,
                Listing.code == normalized_code,
            ).options(selectinload(Listing.instrument))
        )
        if existing_listing is not None:
            if existing_listing.instrument.archived_at is not None:
                raise InstrumentConflictError(
                    f"{market} {normalized_code} 已归档，请在标的库中恢复"
                )
            raise InstrumentConflictError(
                f"{market} {normalized_code} 已存在，无需重复添加"
            )
    existing_name = session.scalar(
        select(Instrument).where(Instrument.name == normalized_name)
    )
    if existing_name is not None:
        if existing_name.archived_at is not None:
            raise InstrumentConflictError(f"标的名 {normalized_name} 已归档，请在标的库中恢复")
        raise InstrumentConflictError(f"标的名 {normalized_name} 已存在")

    instrument = Instrument(
        name=normalized_name,
        asset_type=asset_type,
        path="etf" if asset_type == "etf" else "stable",
        industry=resolved_industry,
        cycle_stage="待估值",
    )
    session.add(instrument)
    session.flush()
    listings = [
        Listing(
            instrument_id=instrument.id,
            market=market,
            code=normalized_code,
            currency=currency,
        )
        for market, normalized_code, currency in listing_specs
    ]
    session.add_all(listings)
    session.flush()
    data_job, _ = queue_job(
        session,
        job_type="instrument_data_refresh",
        trigger="manual",
        scope=f"instrument:{instrument.id}",
        idempotency_key=f"instrument-data:{instrument.id}:{uuid.uuid4()}",
    )
    data_job.details = {
        **(data_job.details or {}),
        "instrument": instrument.name,
        "data_only": True,
    }
    valuation_job, _ = queue_job(
        session,
        job_type="valuation_refresh",
        trigger="manual",
        scope=f"instrument:{instrument.id}",
        idempotency_key=f"valuation-refresh:{instrument.id}:{uuid.uuid4()}",
    )
    valuation_job.details = {
        **(valuation_job.details or {}),
        "instrument": instrument.name,
        "data_policy": "stored_snapshot",
        "valuation_kind": "initial",
        "prior_report_count": 0,
    }
    return instrument, listings[0], data_job, valuation_job


def archive_instrument(
    session: Session,
    instrument_id: int,
    *,
    reason: str | None = None,
) -> Instrument:
    instrument = _get_instrument(session, instrument_id)
    if instrument.archived_at is not None:
        return instrument
    _ensure_no_active_jobs(session, instrument_id)

    instrument.archived_at = datetime.now(UTC).replace(tzinfo=None)
    instrument.archive_reason = (reason or "手动移出标的库").strip() or "手动移出标的库"
    instrument.enabled = False
    for listing in instrument.listings:
        listing.enabled = False
    session.flush()
    RankingService().rebuild(session)
    return instrument


def restore_instrument(session: Session, instrument_id: int) -> Instrument:
    instrument = _get_instrument(session, instrument_id)
    if instrument.archived_at is None:
        return instrument

    instrument.archived_at = None
    instrument.archive_reason = ""
    instrument.enabled = True
    for listing in instrument.listings:
        listing.enabled = True
    session.flush()
    RankingService().rebuild(session)
    return instrument


def purge_instrument(
    session: Session,
    instrument_id: int,
    *,
    confirmation: str,
) -> InstrumentPurgeResult:
    instrument = _get_instrument(session, instrument_id)
    if instrument.archived_at is None:
        raise InstrumentStateError("请先将标的移出标的库，再执行彻底删除")
    if confirmation.strip() != instrument.name:
        raise InstrumentStateError("确认名称与标的不一致")
    _ensure_no_active_jobs(session, instrument_id)

    scope = f"instrument:{instrument_id}"
    job_ids = tuple(
        session.scalars(
            select(JobRun.id)
            .where(JobRun.scope == scope)
            .order_by(JobRun.id)
        ).all()
    )
    deleted_listings = (
        session.scalar(
            select(func.count())
            .select_from(Listing)
            .where(Listing.instrument_id == instrument_id)
        )
        or 0
    )
    deleted_reports = (
        session.scalar(
            select(func.count())
            .select_from(ValuationReport)
            .where(ValuationReport.instrument_id == instrument_id)
        )
        or 0
    )
    name = instrument.name

    session.execute(delete(AiRun).where(AiRun.instrument_id == instrument_id))
    session.execute(delete(JobRun).where(JobRun.scope == scope))
    session.delete(instrument)
    session.flush()
    RankingService().rebuild(session)
    session.flush()
    return InstrumentPurgeResult(
        instrument_id=instrument_id,
        name=name,
        deleted_listings=deleted_listings,
        deleted_reports=deleted_reports,
        deleted_jobs=len(job_ids),
        job_ids=job_ids,
    )


def _get_instrument(session: Session, instrument_id: int) -> Instrument:
    instrument = session.scalar(
        select(Instrument)
        .where(Instrument.id == instrument_id)
        .options(selectinload(Instrument.listings))
    )
    if instrument is None:
        raise LookupError(f"标的 {instrument_id} 不存在")
    return instrument


def _ensure_no_active_jobs(session: Session, instrument_id: int) -> None:
    active = session.scalar(
        select(func.count())
        .select_from(JobRun)
        .where(
            JobRun.scope == f"instrument:{instrument_id}",
            JobRun.status.in_(("queued", "running", "cancelling")),
        )
    )
    if active:
        raise InstrumentBusyError("该标的仍有排队中或执行中的任务，请先取消或等待完成")
