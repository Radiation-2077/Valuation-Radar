from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.orm import Session

from app.data.attempts import AttemptRecorder
from app.data.policies import DEFAULT_QUOTE_LIMITS, SnapshotLimits
from app.providers.tencent import ListingRef, QuoteBatch, QuoteData


@dataclass(frozen=True)
class QuoteCollectionResult:
    batch: QuoteBatch
    status: str
    attempt_ids: list[int]
    missing_listing_ids: list[int]
    used_fallbacks: list[dict[str, str]] = field(default_factory=list)
    blocking_errors: list[dict[str, object]] = field(default_factory=list)
    source_snapshot_ids: dict[str, int] = field(default_factory=dict)
    source_attempt_ids: dict[str, int] = field(default_factory=dict)


def collect_quote_batch(
    session: Session,
    storage_root: Path,
    provider: object,
    listings: list[ListingRef],
    *,
    run_id: str,
    instrument_id: int | None = None,
    market: str | None = None,
    limits: SnapshotLimits = DEFAULT_QUOTE_LIMITS,
) -> QuoteCollectionResult:
    fetch = getattr(provider, "fetch", None)
    if fetch is None or not callable(fetch):
        raise TypeError("quote provider must define fetch()")
    batch = fetch(listings)
    if not isinstance(batch, QuoteBatch):
        raise TypeError("quote provider must return QuoteBatch")

    recorder = AttemptRecorder(session, storage_root, limits)
    attempts = [
        recorder.record_capture(
            capture,
            run_id=run_id,
            metric_group="quote",
            instrument_id=instrument_id,
            market=market,
        )
        for capture in batch.captures
    ]
    source_snapshot_ids: dict[str, int] = {}
    source_attempt_ids: dict[str, int] = {}
    for capture, attempt in zip(batch.captures, attempts, strict=True):
        if attempt.outcome != "accepted":
            continue
        source_attempt_ids[capture.provider] = attempt.id
        if attempt.snapshot_id is not None:
            source_snapshot_ids[capture.provider] = attempt.snapshot_id

    quote_by_listing = {quote.listing_id: quote for quote in batch.quotes}
    missing = [
        listing.listing_id
        for listing in listings
        if listing.listing_id not in quote_by_listing
    ]
    if not missing:
        status = "accepted"
    elif batch.quotes:
        status = "partial"
    else:
        status = "blocked"

    blockers: list[dict[str, object]] = []
    if missing:
        blockers.append(
            {
                "error_code": "incomplete_batch",
                "retryable": False,
                "instrument_id": instrument_id,
                "market": market,
                "metric_codes": ["quote.price"],
                "message": f"缺少 {len(missing)} 个请求标的的有效行情",
            }
        )
    fallbacks = _fallback_decisions(batch.quotes)
    return QuoteCollectionResult(
        batch=batch,
        status=status,
        attempt_ids=[attempt.id for attempt in attempts],
        missing_listing_ids=missing,
        used_fallbacks=fallbacks,
        blocking_errors=blockers,
        source_snapshot_ids=source_snapshot_ids,
        source_attempt_ids=source_attempt_ids,
    )


def _fallback_decisions(quotes: list[QuoteData]) -> list[dict[str, str]]:
    return [
        {
            "listing_id": str(quote.listing_id),
            "primary": "tencent.quote",
            "used": quote.source,
            "reason": "primary_collection_incomplete",
        }
        for quote in quotes
        if quote.source != "tencent"
    ]
