from __future__ import annotations

import json
import re
import statistics
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.data.attempts import AttemptRecorder
from app.data.collectors.base import HttpCapture, fetch_with_retries
from app.data.errors import ErrorCode
from app.data.facts import FactDraft, FactStore
from app.data.policies import RetryPolicy, SnapshotLimits
from app.models import (
    FactObservation,
    Listing,
    MacroObservation,
    QuoteObservation,
    SourceFetchAttempt,
)

A_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
H_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/kline/kline"
FRANKFURTER_HISTORY_URL = "https://api.frankfurter.dev/v1"
HSAHP_URL = "https://hq.sinajs.cn/list=hkHSAHP"
AH_HISTORY_MONTHS = 60
AH_MIN_SAMPLE_MONTHS = 36
AH_FX_MAX_GAP_DAYS = 7


@dataclass(frozen=True)
class AhPremiumHistoryResult:
    status: str
    facts: list[FactObservation]
    attempt_ids: list[int]
    snapshot_ids: list[int]
    error_code: str | None = None
    message: str | None = None
    sample_size: int = 0


@dataclass(frozen=True)
class _MonthlyPremium:
    month_end: date
    close_a: float
    close_h: float
    hkd_cny: float
    premium_pct: float


def ingest_ah_premium_history(
    session: Session,
    *,
    storage_root: Path,
    instrument_id: int,
    a_security_code: str,
    h_security_code: str,
    run_id: str,
    limits: SnapshotLimits,
    retry_policy: RetryPolicy,
    as_of: date,
    client: httpx.Client | None = None,
) -> AhPremiumHistoryResult:
    with ExitStack() as stack:
        http = client or stack.enter_context(
            httpx.Client(timeout=20.0, follow_redirects=True)
        )
        a_captures = fetch_with_retries(
            http,
            url=A_KLINE_URL,
            provider="tencent",
            adapter_id="tencent.a_kline_month",
            adapter_version="1.0.0",
            limits=limits,
            retry_policy=retry_policy,
            params={
                "param": (
                    f"sh{a_security_code.lower()},month,,,{AH_HISTORY_MONTHS},qfq"
                ),
            },
        )
        h_captures = fetch_with_retries(
            http,
            url=H_KLINE_URL,
            provider="tencent",
            adapter_id="tencent.h_kline_month",
            adapter_version="1.0.0",
            limits=limits,
            retry_policy=retry_policy,
            params={
                "param": f"hk{h_security_code.lower()},month,,,{AH_HISTORY_MONTHS}",
            },
        )
        fx_start = (
            as_of.replace(year=as_of.year - 5)
            if as_of.month != 2 or as_of.day != 29
            else date(as_of.year - 5, 2, 28)
        )
        fx_captures = fetch_with_retries(
            http,
            url=f"{FRANKFURTER_HISTORY_URL}/{fx_start.isoformat()}..{as_of.isoformat()}",
            provider="frankfurter",
            adapter_id="frankfurter.ah_history",
            adapter_version="1.0.0",
            limits=limits,
            retry_policy=retry_policy,
            params={"from": "HKD", "to": "CNY"},
        )
        index_captures = fetch_with_retries(
            http,
            url=HSAHP_URL,
            provider="sina",
            adapter_id="sina.hsahp",
            adapter_version="1.0.0",
            limits=limits,
            retry_policy=retry_policy,
            headers={
                "Referer": "https://finance.sina.com.cn/",
                "User-Agent": "ValuationRadar/0.1",
            },
        )

        captures = a_captures + h_captures + fx_captures + index_captures
        a_final = a_captures[-1]
        h_final = h_captures[-1]
        fx_final = fx_captures[-1]
        index_final = index_captures[-1]
        if any(
            capture.error_code is not None
            for capture in (a_final, h_final, fx_final, index_final)
        ):
            failed = next(
                capture
                for capture in (a_final, h_final, fx_final, index_final)
                if capture.error_code is not None
            )
            assert failed.error_code is not None
            _, attempt_ids, snapshot_ids = _record_attempts(
                session,
                storage_root=storage_root,
                limits=limits,
                captures=captures,
                run_id=run_id,
                instrument_id=instrument_id,
            )
            return AhPremiumHistoryResult(
                status="blocked",
                facts=[],
                attempt_ids=attempt_ids,
                snapshot_ids=snapshot_ids,
                error_code=failed.error_code.value,
                message=failed.error_message,
            )

        try:
            a_prices = _parse_monthly_prices(a_final, "qfqmonth")
            h_prices = _parse_monthly_prices(h_final, "month")
            fx_rates = _parse_fx(fx_final)
            index_value, index_date = _parse_hsahp(index_final)
        except (KeyError, TypeError, ValueError) as exc:
            _, attempt_ids, snapshot_ids = _record_attempts(
                session,
                storage_root=storage_root,
                limits=limits,
                captures=captures,
                run_id=run_id,
                instrument_id=instrument_id,
            )
            return AhPremiumHistoryResult(
                status="blocked",
                facts=[],
                attempt_ids=attempt_ids,
                snapshot_ids=snapshot_ids,
                error_code=ErrorCode.RESPONSE_SCHEMA_CHANGED.value,
                message=f"invalid A/H premium source payload: {exc}",
            )

        _mark_accepted(
            a_final,
            observed_at=max(item[0] for item in a_prices.values()),
            available_at=as_of,
            parser_version="tencent.a_kline_month.1.0.0",
        )
        _mark_accepted(
            h_final,
            observed_at=max(item[0] for item in h_prices.values()),
            available_at=as_of,
            parser_version="tencent.h_kline_month.1.0.0",
        )
        _mark_accepted(
            fx_final,
            observed_at=max(fx_rates),
            available_at=max(fx_rates),
            parser_version="frankfurter.ah_history.1.0.0",
        )
        _mark_accepted(
            index_final,
            observed_at=index_date,
            available_at=index_date,
            parser_version="sina.hsahp.1.0.0",
        )
        attempts, attempt_ids, snapshot_ids = _record_attempts(
            session,
            storage_root=storage_root,
            limits=limits,
            captures=captures,
            run_id=run_id,
            instrument_id=instrument_id,
        )
        final_attempts = (
            attempts[len(a_captures) - 1],
            attempts[len(a_captures) + len(h_captures) - 1],
            attempts[
                len(a_captures)
                + len(h_captures)
                + len(fx_captures)
                - 1
            ],
            attempts[-1],
        )
        if any(attempt.snapshot_id is None for attempt in final_attempts):
            return AhPremiumHistoryResult(
                status="blocked",
                facts=[],
                attempt_ids=attempt_ids,
                snapshot_ids=snapshot_ids,
                error_code=ErrorCode.ADAPTER_OUTPUT_CONTRACT_ERROR.value,
                message="A/H premium inputs lack accepted source snapshots",
            )

        history = _derive_premium_history(a_prices, h_prices, fx_rates)
        if len(history) < AH_MIN_SAMPLE_MONTHS:
            return AhPremiumHistoryResult(
                status="blocked",
                facts=[],
                attempt_ids=attempt_ids,
                snapshot_ids=snapshot_ids,
                error_code=ErrorCode.INCOMPLETE_BATCH.value,
                message=(
                    "insufficient A/H premium history: "
                    f"{len(history)} < {AH_MIN_SAMPLE_MONTHS} monthly points"
                ),
                sample_size=len(history),
            )

        current = _current_market_values(
            session,
            instrument_id=instrument_id,
            as_of=as_of,
        )
        if current is None:
            return AhPremiumHistoryResult(
                status="blocked",
                facts=[],
                attempt_ids=attempt_ids,
                snapshot_ids=snapshot_ids,
                error_code=ErrorCode.INCOMPLETE_BATCH.value,
                message="current A/H prices or HKD/CNY are missing",
                sample_size=len(history),
            )
        price_a, price_h, current_fx = current
        current_premium = (
            price_a / (price_h * current_fx) - 1
        ) * 100
        premiums = [point.premium_pct for point in history]
        median_premium = statistics.median(premiums)
        p25_premium = _quantile(premiums, 0.25)
        p75_premium = _quantile(premiums, 0.75)
        percentile = (
            sum(value <= current_premium for value in premiums)
            / len(premiums)
            * 100
        )
        a_attempt, h_attempt, fx_attempt, index_attempt = final_attempts
        assert a_attempt.snapshot_id is not None
        assert h_attempt.snapshot_id is not None
        assert fx_attempt.snapshot_id is not None
        assert index_attempt.snapshot_id is not None
        drafts = _premium_fact_drafts(
            instrument_id=instrument_id,
            as_of=as_of,
            current_premium=current_premium,
            median_premium=median_premium,
            p25_premium=p25_premium,
            p75_premium=p75_premium,
            percentile=percentile,
            index_value=index_value,
            history=history,
            a_snapshot_id=a_attempt.snapshot_id,
            a_attempt_id=a_attempt.id,
            h_snapshot_id=h_attempt.snapshot_id,
            h_attempt_id=h_attempt.id,
            fx_snapshot_id=fx_attempt.snapshot_id,
            fx_attempt_id=fx_attempt.id,
            index_snapshot_id=index_attempt.snapshot_id,
            index_attempt_id=index_attempt.id,
        )
        drafts.extend(
            _market_structure_drafts(
                session,
                instrument_id=instrument_id,
                as_of=as_of,
            )
        )
        facts = FactStore(session, storage_root).save_many(drafts)
        return AhPremiumHistoryResult(
            status="accepted",
            facts=facts,
            attempt_ids=attempt_ids,
            snapshot_ids=snapshot_ids,
            sample_size=len(history),
        )


def _parse_monthly_prices(
    capture: HttpCapture,
    series_key: str,
) -> dict[str, tuple[date, float]]:
    payload = json.loads(_capture_text(capture))
    data = next(iter(payload["data"].values()))
    rows = data.get(series_key) or data.get("month")
    if not isinstance(rows, list):
        raise ValueError(f"{series_key} series is missing")
    result: dict[str, tuple[date, float]] = {}
    for row in rows:
        observed = date.fromisoformat(str(row[0]))
        result[observed.strftime("%Y-%m")] = (observed, float(row[2]))
    return result


def _parse_fx(capture: HttpCapture) -> dict[date, float]:
    payload = json.loads(_capture_text(capture))
    rates = payload["rates"]
    return {
        date.fromisoformat(day): float(values["CNY"])
        for day, values in rates.items()
        if isinstance(values, dict) and values.get("CNY") is not None
    }


def _parse_hsahp(capture: HttpCapture) -> tuple[float, date]:
    text = _capture_text(capture)
    match = re.search(r'="([^"]*)"', text)
    if match is None:
        raise ValueError("HSAHP payload has no quote body")
    fields = match.group(1).split(",")
    value = float(fields[2])
    date_match = re.search(r"(\d{4})/(\d{2})/(\d{2})", text)
    if date_match is None:
        raise ValueError("HSAHP payload has no observation date")
    observed = date(
        int(date_match.group(1)),
        int(date_match.group(2)),
        int(date_match.group(3)),
    )
    return value, observed


def _derive_premium_history(
    a_prices: dict[str, tuple[date, float]],
    h_prices: dict[str, tuple[date, float]],
    fx_rates: dict[date, float],
) -> list[_MonthlyPremium]:
    output: list[_MonthlyPremium] = []
    sorted_fx = sorted(fx_rates)
    for month in sorted(set(a_prices) & set(h_prices)):
        a_date, close_a = a_prices[month]
        _, close_h = h_prices[month]
        fx_date = _fx_on_or_before(sorted_fx, a_date)
        if fx_date is None or (a_date - fx_date).days > AH_FX_MAX_GAP_DAYS:
            continue
        hkd_cny = fx_rates[fx_date]
        output.append(
            _MonthlyPremium(
                month_end=a_date,
                close_a=close_a,
                close_h=close_h,
                hkd_cny=hkd_cny,
                premium_pct=(close_a / (close_h * hkd_cny) - 1) * 100,
            )
        )
    return output


def _fx_on_or_before(days: list[date], target: date) -> date | None:
    selected: date | None = None
    for day in days:
        if day > target:
            break
        selected = day
    return selected


def _quantile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    if not ordered:
        raise ValueError("quantile requires at least one observation")
    position = (len(ordered) - 1) * q
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def _current_market_values(
    session: Session,
    *,
    instrument_id: int,
    as_of: date,
) -> tuple[float, float, float] | None:
    listings = {
        listing.market: listing
        for listing in session.scalars(
            select(Listing).where(Listing.instrument_id == instrument_id)
        )
        if listing.market in {"A", "H"}
    }
    if set(listings) != {"A", "H"}:
        return None
    prices: dict[str, float] = {}
    for market, listing in listings.items():
        quote = session.scalar(
            select(QuoteObservation)
            .where(
                QuoteObservation.listing_id == listing.id,
                QuoteObservation.quote_date <= as_of,
            )
            .order_by(
                QuoteObservation.observed_at.desc(),
                QuoteObservation.id.desc(),
            )
            .limit(1)
        )
        if quote is None:
            return None
        prices[market] = float(quote.price)
    fx = session.scalar(
        select(MacroObservation)
        .where(
            MacroObservation.key == "hkd_cny",
            MacroObservation.as_of <= as_of,
        )
        .order_by(
            MacroObservation.observed_at.desc(),
            MacroObservation.id.desc(),
        )
        .limit(1)
    )
    if fx is None:
        return None
    return prices["A"], prices["H"], float(fx.value)


def _premium_fact_drafts(
    *,
    instrument_id: int,
    as_of: date,
    current_premium: float,
    median_premium: float,
    p25_premium: float,
    p75_premium: float,
    percentile: float,
    index_value: float,
    history: list[_MonthlyPremium],
    a_snapshot_id: int,
    a_attempt_id: int,
    h_snapshot_id: int,
    h_attempt_id: int,
    fx_snapshot_id: int,
    fx_attempt_id: int,
    index_snapshot_id: int,
    index_attempt_id: int,
) -> list[FactDraft]:
    metadata = {
        "method": "monthly_a_close_div_h_close_times_hkd_cny",
        "sample_size": len(history),
        "a_snapshot_id": a_snapshot_id,
        "a_attempt_id": a_attempt_id,
        "h_snapshot_id": h_snapshot_id,
        "h_attempt_id": h_attempt_id,
        "fx_snapshot_id": fx_snapshot_id,
        "fx_attempt_id": fx_attempt_id,
        "history_start": history[0].month_end.isoformat(),
        "history_end": history[-1].month_end.isoformat(),
    }

    def draft(
        metric_code: str,
        value: float,
        unit: str,
        *,
        snapshot_id: int,
        attempt_id: int,
        extra: dict[str, Any] | None = None,
    ) -> FactDraft:
        return FactDraft(
            instrument_id=instrument_id,
            provider="derived",
            adapter_id="derived.ah_premium_history",
            metric_code=metric_code,
            period_start=None,
            period_end=as_of,
            period_type="point_in_time",
            frequency="daily",
            basis="derived",
            currency="CNY",
            unit=unit,
            numeric_value=value,
            text_value=None,
            observed_at=as_of,
            available_at=as_of,
            available_at_basis="inferred",
            backtest_eligible=False,
            source_snapshot_id=snapshot_id,
            source_attempt_id=attempt_id,
            source_locator=f"derived.ah_premium.{metric_code}",
            parser_version="derived.ah_premium_history.1.0.0",
            quality_status="single_source",
            metadata={**metadata, **(extra or {})},
        )

    return [
        draft(
            "ah.premium_current_pct",
            current_premium,
            "%",
            snapshot_id=a_snapshot_id,
            attempt_id=a_attempt_id,
        ),
        draft(
            "ah.premium_median_pct",
            median_premium,
            "%",
            snapshot_id=a_snapshot_id,
            attempt_id=a_attempt_id,
            extra={"sample_size": len(history)},
        ),
        draft(
            "ah.premium_p25_pct",
            p25_premium,
            "%",
            snapshot_id=a_snapshot_id,
            attempt_id=a_attempt_id,
            extra={"sample_size": len(history)},
        ),
        draft(
            "ah.premium_p75_pct",
            p75_premium,
            "%",
            snapshot_id=a_snapshot_id,
            attempt_id=a_attempt_id,
            extra={"sample_size": len(history)},
        ),
        draft(
            "ah.premium_percentile",
            percentile,
            "%",
            snapshot_id=a_snapshot_id,
            attempt_id=a_attempt_id,
            extra={"sample_size": len(history)},
        ),
        draft(
            "ah.premium_sample_size",
            float(len(history)),
            "count",
            snapshot_id=a_snapshot_id,
            attempt_id=a_attempt_id,
            extra={"sample_size": len(history)},
        ),
        draft(
            "ah.premium_index",
            index_value,
            "index",
            snapshot_id=index_snapshot_id,
            attempt_id=index_attempt_id,
        ),
    ]


def _market_structure_drafts(
    session: Session,
    *,
    instrument_id: int,
    as_of: date,
) -> list[FactDraft]:
    listings = {
        listing.market: listing
        for listing in session.scalars(
            select(Listing).where(Listing.instrument_id == instrument_id)
        )
        if listing.market in {"A", "H"}
    }
    output: list[FactDraft] = []
    for market in ("A", "H"):
        listing = listings.get(market)
        if listing is None:
            continue
        quote = session.scalar(
            select(QuoteObservation)
            .where(
                QuoteObservation.listing_id == listing.id,
                QuoteObservation.quote_date <= as_of,
            )
            .order_by(
                QuoteObservation.observed_at.desc(),
                QuoteObservation.id.desc(),
            )
            .limit(1)
        )
        if (
            quote is None
            or quote.source_snapshot_id is None
            or quote.source_attempt_id is None
        ):
            continue
        raw = quote.raw
        if market == "A":
            metric_code = "ah.free_float_ratio_a"
            value = _float_or_none(raw.get("74"))
        else:
            total_shares = _float_or_none(raw.get("69"))
            h_shares = _float_or_none(raw.get("70"))
            metric_code = "ah.h_share_ratio"
            value = (
                h_shares / total_shares * 100
                if h_shares is not None
                and total_shares is not None
                and total_shares > 0
                else None
            )
        if value is None:
            continue
        output.append(
            FactDraft(
                instrument_id=instrument_id,
                provider="derived",
                adapter_id="derived.ah_market_structure",
                metric_code=metric_code,
                period_start=None,
                period_end=as_of,
                period_type="point_in_time",
                frequency="daily",
                basis="derived",
                currency="CNY",
                unit="%",
                numeric_value=value,
                text_value=None,
                observed_at=as_of,
                available_at=as_of,
                available_at_basis="inferred",
                backtest_eligible=False,
                source_snapshot_id=quote.source_snapshot_id,
                source_attempt_id=quote.source_attempt_id,
                source_locator=f"quote.raw.{market}.market_structure",
                parser_version="derived.ah_market_structure.1.0.0",
                quality_status="single_source",
            )
        )
    return output


def _float_or_none(value: Any) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _record_attempts(
    session: Session,
    *,
    storage_root: Path,
    limits: SnapshotLimits,
    captures: list[HttpCapture],
    run_id: str,
    instrument_id: int,
) -> tuple[list[SourceFetchAttempt], list[int], list[int]]:
    recorder = AttemptRecorder(session, storage_root, limits)
    attempts = [
        recorder.record_capture(
            capture,
            run_id=run_id,
            metric_group="ah_premium_history",
            instrument_id=None,
            market="A/H",
        )
        for capture in captures
    ]
    return (
        attempts,
        [attempt.id for attempt in attempts],
        [
            attempt.snapshot_id
            for attempt in attempts
            if attempt.snapshot_id is not None
        ],
    )


def _mark_accepted(
    capture: HttpCapture,
    *,
    observed_at: date,
    available_at: date,
    parser_version: str,
) -> None:
    capture.observed_at = observed_at
    capture.available_at = available_at
    capture.available_at_basis = "source_publication"
    capture.validation_passed = True
    capture.metadata["parser_version"] = parser_version


def _capture_text(capture: HttpCapture) -> str:
    if capture.body is None:
        raise ValueError("response body is missing")
    return capture.body.decode("utf-8", errors="strict")
