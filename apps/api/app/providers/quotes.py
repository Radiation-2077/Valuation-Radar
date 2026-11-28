from __future__ import annotations

from typing import Protocol

from app.providers.sina import SinaQuoteProvider
from app.providers.tencent import ListingRef, QuoteBatch, TencentQuoteProvider


class QuoteSource(Protocol):
    def fetch(self, listings: list[ListingRef]) -> QuoteBatch: ...


class FallbackQuoteProvider:
    """Use a secondary quote source only for listings missing from the primary."""

    def __init__(
        self,
        primary: QuoteSource | None = None,
        fallback: QuoteSource | None = None,
    ) -> None:
        self.primary = primary or TencentQuoteProvider()
        self.fallback = fallback or SinaQuoteProvider()

    def fetch(self, listings: list[ListingRef]) -> QuoteBatch:
        primary = self.primary.fetch(listings)
        found_ids = {quote.listing_id for quote in primary.quotes}
        missing = [listing for listing in listings if listing.listing_id not in found_ids]
        if not missing:
            return primary

        fallback = self.fallback.fetch(missing)
        recovered_ids = {quote.listing_id for quote in fallback.quotes}
        unresolved_ids = {listing.listing_id for listing in missing} - recovered_ids
        warnings = [
            *primary.warnings,
            *fallback.warnings,
            *(
                primary.errors
                if recovered_ids
                else []
            ),
            *(
                [
                    "primary quote source failed for "
                    f"{len(recovered_ids)} listing(s); approved fallback used"
                ]
                if recovered_ids
                else []
            ),
        ]
        errors = [
            *(
                primary.errors
                if unresolved_ids
                else []
            ),
            *(
                fallback.errors
                if unresolved_ids
                else []
            ),
        ]
        return QuoteBatch(
            quotes=[*primary.quotes, *fallback.quotes],
            errors=errors,
            warnings=warnings,
            captures=[*primary.captures, *fallback.captures],
        )
