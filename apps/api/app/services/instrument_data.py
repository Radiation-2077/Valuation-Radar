from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import case, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.data.ah_premium_history import ingest_ah_premium_history
from app.data.bank_disclosure_ingest import ingest_eastmoney_bank_disclosures
from app.data.business_ingest import ingest_eastmoney_business
from app.data.facts import crosscheck_facts
from app.data.financial_ingest import ingest_eastmoney_financials
from app.data.hk_fundamentals import (
    ingest_hk_business,
    ingest_hk_financials,
)
from app.data.hk_pb_history import ingest_hk_pb_history
from app.data.macro_sources import refresh_macro_observations
from app.data.packet.requirements import (
    BUSINESS_EVIDENCE_MAX_AGE_DAYS,
    REQUIRED_BUSINESS_METRIC_CODES,
    classify_path,
)
from app.data.source_policies import FINANCIAL_CROSSCHECK_TOLERANCE_PCT
from app.data.supplemental_ingest import (
    ingest_eastmoney_dividends,
    ingest_eastmoney_forecasts,
    ingest_eastmoney_valuation_history,
)
from app.domain.quality_profiles import quality_profile_for
from app.models import FactObservation, Instrument, Listing
from app.services.refresh import QuoteProvider, refresh_instrument_quotes


def refresh_instrument_evidence(
    session: Session,
    *,
    settings: Settings,
    instrument_id: int,
    run_id: str,
    as_of: date,
) -> dict[str, Any]:
    instrument = session.get(Instrument, instrument_id)
    if instrument is None:
        raise ValueError(f"标的 {instrument_id} 不存在")
    listings = list(
        session.scalars(
            select(Listing)
            .where(Listing.instrument_id == instrument_id)
            .order_by(Listing.id)
        ).all()
    )
    a_listing = next(
        (listing for listing in listings if listing.market == "A"),
        None,
    )
    h_listing = next(
        (listing for listing in listings if listing.market == "H"),
        None,
    )
    if a_listing is None and h_listing is None:
        return {
            "status": "skipped",
            "sources": [],
            "attempt_ids": [],
            "message": "没有 A 股或 H 股上市记录，跳过基本面补充采集",
        }

    _sync_instrument_profile(session, instrument)
    sources: list[dict[str, Any]] = []

    def run_source(
        source_name: str,
        ingest: Any,
        *,
        market: str,
        security_code: str,
        limits: Any,
        scope_metric_codes: bool = False,
        extra: dict[str, Any] | None = None,
    ) -> None:
        try:
            call_extra = {"scope_metric_codes": True} if scope_metric_codes else {}
            call_extra.update(extra or {})
            result = ingest(
                session,
                storage_root=settings.storage_root,
                instrument_id=instrument_id,
                security_code=security_code,
                run_id=run_id,
                market=market,
                limits=limits,
                retry_policy=settings.quote_retry_policy,
                **call_extra,
            )
            attempt_ids = [
                attempt_id
                for report in getattr(result, "reports", [])
                for attempt_id in report.attempt_ids
            ] or list(getattr(result, "attempt_ids", []))
            sources.append(
                {
                    "source": source_name,
                    "status": result.status,
                    "fact_count": len(result.facts),
                    "attempt_ids": [f"attempt:{item}" for item in attempt_ids],
                    "error_code": getattr(result, "error_code", None),
                }
            )
        except Exception as exc:
            sources.append(
                {
                    "source": source_name,
                    "status": "failed",
                    "fact_count": 0,
                    "attempt_ids": [],
                    "error_code": "instrument_data_refresh_error",
                    "message": str(exc),
                }
            )

    macro_result = refresh_macro_observations(
        session,
        storage_root=settings.storage_root,
        run_id=run_id,
        as_of=as_of,
        limits=settings.snapshot_limits,
        retry_policy=settings.quote_retry_policy,
    )
    sources.append(
        {
            "source": "macro",
            "status": (
                "accepted"
                if not macro_result.issues
                else "partial"
                if macro_result.observations
                else "blocked"
            ),
            "fact_count": len(macro_result.observations),
            "reused_keys": list(macro_result.reused_keys),
            "attempt_ids": [
                f"attempt:{attempt_id}"
                for attempt_id in macro_result.attempt_ids
            ],
            "error_code": (
                macro_result.issues[0].error_code
                if macro_result.issues
                else None
            ),
            "message": (
                "; ".join(
                    f"{issue.source}: {issue.message}"
                    for issue in macro_result.issues
                )
                if macro_result.issues
                else None
            ),
        }
    )

    if a_listing is not None:
        run_source(
            "financials:A",
            ingest_eastmoney_financials,
            market="A",
            security_code=a_listing.code.split(".", 1)[0],
            limits=settings.financial_snapshot_limits,
        )
        run_source(
            "business:A",
            ingest_eastmoney_business,
            market="A",
            security_code=a_listing.code.split(".", 1)[0],
            limits=settings.business_snapshot_limits,
            extra={"as_of": as_of},
        )
        _sync_instrument_profile(session, instrument)
        if quality_profile_for(
            instrument.path,
            str(instrument.industry or ""),
        ) == "bank":
            run_source(
                "bank_disclosures:A",
                ingest_eastmoney_bank_disclosures,
                market="A",
                security_code=a_listing.code.split(".", 1)[0],
                limits=settings.bank_disclosure_snapshot_limits,
            )
        run_source(
            "dividends:A",
            ingest_eastmoney_dividends,
            market="A",
            security_code=a_listing.code.split(".", 1)[0],
            limits=settings.snapshot_limits,
        )
        run_source(
            "forecasts:A",
            ingest_eastmoney_forecasts,
            market="A",
            security_code=a_listing.code.split(".", 1)[0],
            limits=settings.snapshot_limits,
        )
    if h_listing is not None:
        h_code = h_listing.code.split(".", 1)[0]
        if a_listing is None:
            run_source(
                "financials:H",
                ingest_hk_financials,
                market="H",
                security_code=h_code,
                limits=settings.financial_snapshot_limits,
            )
        else:
            _supersede_h_market_fundamentals(session, instrument_id)
        run_source(
            "business:H",
            ingest_hk_business,
            market="H",
            security_code=h_code,
            limits=settings.business_snapshot_limits,
            extra={"as_of": as_of},
        )
        _sync_instrument_profile(session, instrument)
    for listing in listings:
        if listing.market not in {"A", "H"}:
            continue
        if listing.market == "H":
            run_source(
                "hk_pb_history:H",
                ingest_hk_pb_history,
                market="H",
                security_code=listing.code.split(".", 1)[0],
                limits=settings.snapshot_limits,
                extra={
                    "as_of": as_of,
                    "bps_security_code": listing.code.split(".", 1)[0],
                },
            )
            continue
        run_source(
            f"valuation_history:{listing.market}",
            ingest_eastmoney_valuation_history,
            market=listing.market,
            security_code=listing.code.split(".", 1)[0],
            limits=settings.snapshot_limits,
            scope_metric_codes=True,
        )

    if a_listing is not None and h_listing is not None:
        try:
            result = ingest_ah_premium_history(
                session,
                storage_root=settings.storage_root,
                instrument_id=instrument_id,
                a_security_code=a_listing.code.split(".", 1)[0],
                h_security_code=h_listing.code.split(".", 1)[0],
                run_id=run_id,
                limits=settings.snapshot_limits,
                retry_policy=settings.quote_retry_policy,
                as_of=as_of,
            )
            sources.append(
                {
                    "source": "ah_premium_history:A/H",
                    "status": result.status,
                    "fact_count": len(result.facts),
                    "attempt_ids": [
                        f"attempt:{item}"
                        for item in result.attempt_ids
                    ],
                    "error_code": result.error_code,
                    "message": result.message,
                }
            )
        except Exception as exc:
            sources.append(
                {
                    "source": "ah_premium_history:A/H",
                    "status": "failed",
                    "fact_count": 0,
                    "attempt_ids": [],
                    "error_code": "ah_premium_history_error",
                    "message": str(exc),
                }
            )
    crosscheck_facts(
        session,
        instrument_id,
        checks=FINANCIAL_CROSSCHECK_TOLERANCE_PCT,
    )
    session.flush()
    return {
        "status": (
            "accepted"
            if all(source["status"] == "accepted" for source in sources)
            else "partial"
        ),
        "sources": sources,
        "attempt_ids": [
            attempt_id
            for source in sources
            for attempt_id in source["attempt_ids"]
        ],
    }


def _supersede_h_market_fundamentals(
    session: Session,
    instrument_id: int,
) -> None:
    facts = session.scalars(
        select(FactObservation).where(
            FactObservation.instrument_id == instrument_id,
            FactObservation.adapter_id.like("eastmoney.hk_financials.%"),
            FactObservation.quality_status != "superseded",
        )
    ).all()
    for fact in facts:
        fact.quality_status = "superseded"
        fact.metadata_json = {
            **(fact.metadata_json or {}),
            "superseded_by_market": "A",
            "superseded_reason": (
                "A/H 公司基本面统一采用 A 股披露口径，港股 F10 不作为独立财务来源"
            ),
        }
    if facts:
        session.flush()


def _sync_instrument_profile(
    session: Session,
    instrument: Instrument,
) -> None:
    if not instrument.industry:
        fact = session.scalar(
            select(FactObservation)
            .where(
                FactObservation.instrument_id == instrument.id,
                FactObservation.metric_code == "company.industry",
                FactObservation.text_value.is_not(None),
            )
            .order_by(
                FactObservation.period_end.desc(),
                FactObservation.id.desc(),
            )
            .limit(1)
        )
        if fact is not None and fact.text_value:
            instrument.industry = fact.text_value.strip()
    instrument.path = classify_path(instrument)
    session.flush()


def ensure_business_evidence(
    session: Session,
    *,
    settings: Settings,
    instrument_id: int,
    run_id: str,
    as_of: date,
) -> dict[str, Any]:
    instrument = session.get(Instrument, instrument_id)
    if instrument is not None:
        _sync_instrument_profile(session, instrument)
    available = {
        metric_code
        for metric_code, period_end in session.execute(
            select(
                FactObservation.metric_code,
                FactObservation.period_end,
            ).where(
                FactObservation.instrument_id == instrument_id,
                FactObservation.metric_code.in_(REQUIRED_BUSINESS_METRIC_CODES),
                FactObservation.observed_at <= as_of,
                FactObservation.available_at <= as_of,
            )
        )
        if (as_of - period_end).days <= BUSINESS_EVIDENCE_MAX_AGE_DAYS
    }
    missing = sorted(REQUIRED_BUSINESS_METRIC_CODES - available)
    if not missing:
        return {
            "enabled": True,
            "status": "cached",
            "sources": [],
            "message": "公司业务与护城河证据已存在，本轮复用本地证据",
        }
    fundamental_listing = session.scalar(
        select(Listing)
        .where(
            Listing.instrument_id == instrument_id,
            Listing.market.in_(("A", "H")),
        )
        .order_by(
            case((Listing.market == "A", 0), else_=1),
            Listing.id,
        )
        .limit(1)
    )
    if fundamental_listing is None:
        return {
            "enabled": True,
            "status": "blocked",
            "sources": [],
            "message": "缺少 A 股或 H 股上市记录，无法补取公司业务资料",
        }
    try:
        ingest = (
            ingest_eastmoney_business
            if fundamental_listing.market == "A"
            else ingest_hk_business
        )
        result = ingest(
            session,
            storage_root=settings.storage_root,
            instrument_id=instrument_id,
            security_code=fundamental_listing.code.split(".", 1)[0],
            run_id=run_id,
            market=fundamental_listing.market,
            as_of=as_of,
            limits=settings.business_snapshot_limits,
            retry_policy=settings.quote_retry_policy,
        )
    except Exception as exc:
        return {
            "enabled": True,
            "status": "failed",
            "sources": [],
            "attempt_ids": [],
            "message": str(exc),
            "missing": missing,
        }
    result_reports = getattr(result, "reports", None)
    source_reports = (
        [
            {
                "source": f"business:{report.report_name}",
                "status": report.status,
                "fact_count": len(report.fact_ids),
                "attempt_ids": [
                    f"attempt:{item}"
                    for item in report.attempt_ids
                ],
                "error_code": (
                    report.error_codes[0]
                    if report.error_codes
                    else None
                ),
            }
            for report in result_reports
        ]
        if result_reports
        else [
            {
                "source": f"business:{fundamental_listing.market}",
                "status": result.status,
                "fact_count": len(result.facts),
                "attempt_ids": [
                    f"attempt:{item}"
                    for item in getattr(result, "attempt_ids", [])
                ],
                "error_code": getattr(result, "error_code", None),
            }
        ]
    )
    if instrument is not None:
        _sync_instrument_profile(session, instrument)
    return {
        "enabled": True,
        "status": result.status,
        "sources": source_reports,
        "attempt_ids": [
            f"attempt:{item}"
            for item in (
                [
                    attempt_id
                    for report in (result_reports or [])
                    for attempt_id in report.attempt_ids
                ]
                or getattr(result, "attempt_ids", [])
            )
        ],
        "missing": missing,
    }


def refresh_instrument_data(
    session: Session,
    *,
    settings: Settings,
    instrument_id: int,
    run_id: str | None = None,
    quote_provider: QuoteProvider | None = None,
    on_phase: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    instrument = session.get(Instrument, instrument_id)
    if instrument is None:
        raise ValueError(f"标的 {instrument_id} 不存在")
    if instrument.archived_at is not None:
        raise ValueError(f"标的 {instrument.name} 已归档，不能更新数据")

    resolved_run_id = run_id or f"instrument-data:{instrument_id}:{uuid4()}"
    if on_phase:
        on_phase("fetching")
    quotes = refresh_instrument_quotes(
        session,
        instrument_id,
        provider=quote_provider,
        run_id=resolved_run_id,
        settings=settings,
    )
    if on_phase:
        on_phase("loading_evidence")
    evidence = (
        refresh_instrument_evidence(
            session,
            settings=settings,
            instrument_id=instrument_id,
            run_id=resolved_run_id,
            as_of=datetime.now(ZoneInfo(settings.timezone)).date(),
        )
        if instrument.asset_type != "etf" and instrument.path != "etf"
        else {
            "status": "skipped",
            "sources": [],
            "attempt_ids": [],
            "message": "ETF 新链尚未接入，当前只更新行情",
        }
    )
    if on_phase:
        on_phase("finalizing")
    quote_incomplete = (
        quotes.listings > 0 and quotes.quotes_fetched < quotes.listings
    )
    status = (
        "blocked"
        if quote_incomplete and quotes.quotes_fetched == 0
        else "partial"
        if quote_incomplete
        or quotes.quote_errors
        or evidence["status"] not in {"accepted", "skipped"}
        else "succeeded"
    )
    return {
        "schema_version": "1.0",
        "run_id": resolved_run_id,
        "instrument_id": instrument.id,
        "instrument": instrument.name,
        "asset_type": instrument.asset_type,
        "status": status,
        "listings": quotes.listings,
        "quotes_fetched": quotes.quotes_fetched,
        "quotes_saved": quotes.quotes_saved,
        "quotes_unchanged": quotes.quotes_unchanged,
        "quote_errors": list(quotes.quote_errors),
        "quote_warnings": list(quotes.quote_warnings),
        "attempt_ids": [
            *[f"attempt:{item}" for item in quotes.attempt_ids],
            *evidence.get("attempt_ids", []),
        ],
        "evidence": evidence,
    }
