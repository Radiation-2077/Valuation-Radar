from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings, get_settings
from app.data.attempts import AttemptRecorder
from app.data.collection import collect_quote_batch
from app.data.collectors.base import HttpCapture
from app.models import Instrument, Listing, QuoteObservation
from app.providers.quotes import FallbackQuoteProvider
from app.providers.sina import SinaQuoteProvider
from app.providers.tencent import ListingRef, QuoteBatch, QuoteData, TencentQuoteProvider
from app.services.macro import load_common_macro_report
from app.services.ranking import RankingService


@dataclass(frozen=True)
class RefreshSummary:
    listings: int
    quotes_fetched: int
    quotes_saved: int
    quotes_unchanged: int
    quote_errors: list[str]
    macro_observations: int
    ranking_runs: int
    ranking_reused: bool
    latest_quote_at: datetime | None
    quote_warnings: list[str] = field(default_factory=list)
    macro_warnings: list[str] = field(default_factory=list)
    attempt_ids: list[int] = field(default_factory=list)


@dataclass(frozen=True)
class InstrumentQuoteRefresh:
    listings: int
    quotes_fetched: int
    quotes_saved: int
    quotes_unchanged: int
    quote_errors: list[str]
    quote_warnings: list[str] = field(default_factory=list)
    attempt_ids: list[int] = field(default_factory=list)


class QuoteProvider(Protocol):
    def fetch(self, listings: list[ListingRef]) -> QuoteBatch: ...


def refresh_market_data(
    session: Session,
    settings: Settings,
    provider: QuoteProvider | None = None,
    on_phase: Callable[[str], None] | None = None,
    run_id: str | None = None,
) -> RefreshSummary:
    listings = session.scalars(
        select(Listing)
        .join(Instrument, Instrument.id == Listing.instrument_id)
        .where(
            Listing.enabled.is_(True),
            Instrument.enabled.is_(True),
            Instrument.archived_at.is_(None),
        )
        .options(selectinload(Listing.instrument))
        .order_by(Listing.market, Listing.code)
    ).all()
    refs = [
        ListingRef(listing_id=listing.id, market=listing.market, code=listing.code)
        for listing in listings
    ]
    quote_provider = provider or _default_quote_provider(settings)
    resolved_run_id = run_id or f"market-refresh:{uuid4()}"
    collection = collect_quote_batch(
        session,
        settings.storage_root,
        provider=quote_provider,
        listings=refs,
        run_id=resolved_run_id,
        limits=settings.snapshot_limits,
    )
    batch = collection.batch
    if on_phase:
        on_phase("saving_quotes")
    saved = 0
    unchanged = 0
    for quote in batch.quotes:
        if _save_quote(
            session,
            quote,
            source_attempt_id=collection.source_attempt_ids.get(quote.source),
            source_snapshot_id=collection.source_snapshot_ids.get(quote.source),
        ):
            saved += 1
        else:
            unchanged += 1

    if on_phase:
        on_phase("loading_macro")
    macro_report = load_common_macro_report(session, settings.common_dir)
    macro_attempts = _record_macro_captures(
        session,
        settings,
        macro_report.captures,
        run_id=resolved_run_id,
    )
    macro_count = macro_report.imported
    session.flush()
    ranking_runs = 0
    data_changed = saved > 0 or macro_count > 0
    if data_changed:
        if on_phase:
            on_phase("rebuilding_ranking")
        ranking_runs = RankingService().rebuild(session)
    elif on_phase:
        on_phase("finalizing")
    return RefreshSummary(
        listings=len(listings),
        quotes_fetched=len(batch.quotes),
        quotes_saved=saved,
        quotes_unchanged=unchanged,
        quote_errors=batch.errors,
        quote_warnings=batch.warnings,
        macro_warnings=macro_report.errors,
        attempt_ids=[*collection.attempt_ids, *macro_attempts],
        macro_observations=macro_count,
        ranking_runs=ranking_runs,
        ranking_reused=not data_changed,
        latest_quote_at=max(
            (quote.observed_at for quote in batch.quotes),
            default=None,
        ),
    )


def refresh_instrument_quotes(
    session: Session,
    instrument_id: int,
    provider: QuoteProvider | None = None,
    run_id: str | None = None,
    settings: Settings | None = None,
) -> InstrumentQuoteRefresh:
    listings = session.scalars(
        select(Listing)
        .join(Instrument, Instrument.id == Listing.instrument_id)
        .where(
            Listing.instrument_id == instrument_id,
            Listing.enabled.is_(True),
            Instrument.enabled.is_(True),
            Instrument.archived_at.is_(None),
        )
        .order_by(Listing.market, Listing.code)
    ).all()
    refs = [
        ListingRef(listing_id=listing.id, market=listing.market, code=listing.code)
        for listing in listings
    ]
    resolved_settings = settings or get_settings()
    markets = {listing.market for listing in listings}
    collection = collect_quote_batch(
        session,
        resolved_settings.storage_root,
        provider=provider or _default_quote_provider(resolved_settings),
        listings=refs,
        run_id=run_id or f"instrument-quotes:{instrument_id}:{uuid4()}",
        instrument_id=instrument_id,
        market=next(iter(markets)) if len(markets) == 1 else None,
        limits=resolved_settings.snapshot_limits,
    )
    batch = collection.batch
    saved = 0
    unchanged = 0
    for quote in batch.quotes:
        if _save_quote(
            session,
            quote,
            source_attempt_id=collection.source_attempt_ids.get(quote.source),
            source_snapshot_id=collection.source_snapshot_ids.get(quote.source),
        ):
            saved += 1
        else:
            unchanged += 1
    session.flush()
    return InstrumentQuoteRefresh(
        listings=len(listings),
        quotes_fetched=len(batch.quotes),
        quotes_saved=saved,
        quotes_unchanged=unchanged,
        quote_errors=batch.errors,
        quote_warnings=batch.warnings,
        attempt_ids=collection.attempt_ids,
    )


def _save_quote(
    session: Session,
    quote: QuoteData,
    *,
    source_attempt_id: int | None = None,
    source_snapshot_id: int | None = None,
) -> bool:
    existing = session.scalar(
        select(QuoteObservation).where(
            QuoteObservation.listing_id == quote.listing_id,
            QuoteObservation.source == quote.source,
            QuoteObservation.observed_at == quote.observed_at,
        )
    )
    if existing is not None:
        return False
    session.add(
        QuoteObservation(
            listing_id=quote.listing_id,
            observed_at=quote.observed_at,
            quote_date=quote.quote_date,
            price=quote.price,
            previous_close=quote.previous_close,
            change_pct=quote.change_pct,
            pe=quote.pe,
            pb=quote.pb,
            source=quote.source,
            source_name=quote.source_name,
            source_attempt_id=source_attempt_id,
            source_snapshot_id=source_snapshot_id,
            raw=quote.raw,
        )
    )
    return True


def _record_macro_captures(
    session: Session,
    settings: Settings,
    captures: list[HttpCapture],
    *,
    run_id: str,
) -> list[int]:
    recorder = AttemptRecorder(
        session,
        settings.storage_root,
        settings.snapshot_limits,
    )
    return [
        recorder.record_capture(
            capture,
            run_id=run_id,
            metric_group="macro",
        ).id
        for capture in captures
    ]


def _default_quote_provider(settings: Settings) -> FallbackQuoteProvider:
    return FallbackQuoteProvider(
        primary=TencentQuoteProvider(
            limits=settings.snapshot_limits,
            retry_policy=settings.quote_retry_policy,
        ),
        fallback=SinaQuoteProvider(
            limits=settings.snapshot_limits,
            retry_policy=settings.quote_retry_policy,
        ),
    )
