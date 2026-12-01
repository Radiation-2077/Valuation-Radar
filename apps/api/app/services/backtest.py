from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.data.packet.builder import build_valuation_packet, summarize_packet
from app.models import Instrument, Listing, QuoteObservation


@dataclass(frozen=True)
class UniversePoint:
    as_of: date
    instrument_ids: tuple[int, ...]


@dataclass(frozen=True)
class BacktestConfig:
    start_date: date
    end_date: date
    rebalance_every_days: int
    holding_days: int
    transaction_cost_bps: float
    benchmark_listing_id: int
    max_positions: int
    universe: tuple[UniversePoint, ...]

    def validate(self) -> None:
        if self.end_date < self.start_date:
            raise ValueError("backtest end_date must not precede start_date")
        if self.rebalance_every_days < 1:
            raise ValueError("rebalance_every_days must be positive")
        if self.holding_days < 1:
            raise ValueError("holding_days must be positive")
        if self.transaction_cost_bps < 0:
            raise ValueError("transaction_cost_bps cannot be negative")
        if self.max_positions < 1:
            raise ValueError("max_positions must be positive")
        if not self.universe:
            raise ValueError("historical universe snapshots are required")


@dataclass(frozen=True)
class BacktestCandidate:
    instrument_id: int
    name: str
    path: str
    packet_sha256: str
    as_of: date
    key_metrics: tuple[dict[str, Any], ...]


BacktestStrategy = Callable[
    [date, tuple[BacktestCandidate, ...]],
    Sequence[int],
]


def run_backtest(
    session: Session,
    *,
    storage_root: Path,
    config: BacktestConfig,
    strategy: BacktestStrategy | None = None,
) -> dict[str, Any]:
    config.validate()
    selector = strategy or _default_strategy(config.max_positions)
    periods: list[dict[str, Any]] = []
    cumulative = 1.0
    benchmark_cumulative = 1.0
    current = config.start_date
    while current <= config.end_date:
        universe = _universe_at(config.universe, current)
        candidates: list[BacktestCandidate] = []
        blocked: list[dict[str, Any]] = []
        packet_hashes: dict[int, str] = {}
        if universe is None:
            blocked.append(
                {
                    "instrument_id": None,
                    "error_code": "historical_universe_missing",
                    "message": "no universe snapshot exists on or before rebalance date",
                }
            )
        else:
            for instrument_id in universe.instrument_ids:
                result = build_valuation_packet(
                    session,
                    instrument_id=instrument_id,
                    as_of=current,
                    run_id=f"backtest:{current.isoformat()}:{instrument_id}",
                    storage_root=storage_root,
                    fixture_provenance="backtest",
                )
                if result.status != "accepted" or result.packet is None:
                    blocked.append(
                        {
                            "instrument_id": instrument_id,
                            "error_code": "packet_blocked",
                            "message": (
                                result.collection_result["blocking_errors"][0]["message"]
                                if result.collection_result["blocking_errors"]
                                else "quality gate blocked packet"
                            ),
                        }
                    )
                    continue
                summary = summarize_packet(result.packet)
                packet_hashes[instrument_id] = result.packet["packet_sha256"]
                candidates.append(
                    BacktestCandidate(
                        instrument_id=instrument_id,
                        name=result.packet["instrument"]["name"],
                        path=result.packet["path_candidates"][0]["path"],
                        packet_sha256=result.packet["packet_sha256"],
                        as_of=current,
                        key_metrics=tuple(summary["key_metrics"]),
                    )
                )

        selected = list(dict.fromkeys(selector(current, tuple(candidates))))
        candidate_ids = {candidate.instrument_id for candidate in candidates}
        invalid = sorted(set(selected) - candidate_ids)
        if invalid:
            raise ValueError(
                "strategy selected instruments outside the point-in-time "
                f"candidate set: {invalid}"
            )
        outcomes = [
            _position_outcome(
                session,
                instrument_id=instrument_id,
                signal_date=current,
                exit_target=current + timedelta(days=config.holding_days),
                transaction_cost_bps=config.transaction_cost_bps,
                packet_sha256=packet_hashes[instrument_id],
            )
            for instrument_id in selected
        ]
        complete = [item for item in outcomes if item["status"] == "completed"]
        portfolio_return = (
            sum(item["net_return_pct"] for item in complete) / len(complete)
            if complete
            else None
        )
        benchmark_return = _benchmark_return(
            session,
            listing_id=config.benchmark_listing_id,
            signal_date=current,
            exit_target=current + timedelta(days=config.holding_days),
        )
        if portfolio_return is not None:
            cumulative *= 1 + portfolio_return / 100
        if benchmark_return is not None:
            benchmark_cumulative *= 1 + benchmark_return / 100
        periods.append(
            {
                "signal_date": current.isoformat(),
                "exit_target": (
                    current + timedelta(days=config.holding_days)
                ).isoformat(),
                "universe_instrument_ids": (
                    list(universe.instrument_ids) if universe is not None else []
                ),
                "eligible_candidates": len(candidates),
                "selected_instrument_ids": selected,
                "positions": outcomes,
                "portfolio_return_pct": portfolio_return,
                "benchmark_return_pct": benchmark_return,
                "excess_return_pct": (
                    portfolio_return - benchmark_return
                    if portfolio_return is not None and benchmark_return is not None
                    else None
                ),
                "blocked_candidates": blocked,
                "llm_calls": 0,
            }
        )
        current += timedelta(days=config.rebalance_every_days)

    return {
        "schema_version": "1.0",
        "mode": "investment_backtest",
        "audit_boundary": (
            "selection uses only packets whose facts were available at signal_date; "
            "exit prices are used only to calculate subsequent outcomes"
        ),
        "config": {
            "start_date": config.start_date.isoformat(),
            "end_date": config.end_date.isoformat(),
            "rebalance_every_days": config.rebalance_every_days,
            "holding_days": config.holding_days,
            "transaction_cost_bps": config.transaction_cost_bps,
            "benchmark_listing_id": config.benchmark_listing_id,
            "max_positions": config.max_positions,
            "universe_snapshots": len(config.universe),
        },
        "historical_universe_required": True,
        "look_ahead_guard": {
            "fact_available_at_lte_signal": True,
            "quote_observed_at_lte_signal": True,
            "universe_uses_explicit_snapshots": True,
        },
        "summary": {
            "periods": len(periods),
            "cumulative_return_pct": (cumulative - 1) * 100,
            "benchmark_cumulative_return_pct": (benchmark_cumulative - 1) * 100,
            "excess_cumulative_return_pct": (
                cumulative - benchmark_cumulative
            )
            * 100,
            "llm_calls": 0,
        },
        "periods": periods,
    }


def _default_strategy(max_positions: int) -> BacktestStrategy:
    def select(
        _as_of: date,
        candidates: tuple[BacktestCandidate, ...],
    ) -> list[int]:
        return [
            candidate.instrument_id
            for candidate in sorted(
                candidates,
                key=lambda item: item.instrument_id,
            )[:max_positions]
        ]

    return select


def _universe_at(
    snapshots: tuple[UniversePoint, ...],
    as_of: date,
) -> UniversePoint | None:
    eligible = [
        snapshot
        for snapshot in snapshots
        if snapshot.as_of <= as_of
    ]
    return max(eligible, key=lambda item: item.as_of) if eligible else None


def _position_outcome(
    session: Session,
    *,
    instrument_id: int,
    signal_date: date,
    exit_target: date,
    transaction_cost_bps: float,
    packet_sha256: str,
) -> dict[str, Any]:
    instrument = session.get(Instrument, instrument_id)
    if instrument is None:
        return _missing_outcome(instrument_id, packet_sha256, "instrument_missing")
    listing = session.scalar(
        select(Listing)
        .where(Listing.instrument_id == instrument_id)
        .order_by(Listing.market, Listing.id)
        .limit(1)
    )
    if listing is None:
        return _missing_outcome(instrument_id, packet_sha256, "listing_missing")
    entry = _quote_at_or_before(session, listing.id, signal_date)
    exit_quote = _quote_at_or_before(session, listing.id, exit_target)
    if entry is None:
        return _missing_outcome(instrument_id, packet_sha256, "entry_quote_missing")
    if exit_quote is None or (exit_target - exit_quote.quote_date).days > 7:
        return _missing_outcome(instrument_id, packet_sha256, "exit_quote_missing")
    gross_return = (exit_quote.price / entry.price - 1) * 100
    round_trip_cost = 2 * transaction_cost_bps / 100
    return {
        "status": "completed",
        "instrument_id": instrument_id,
        "name": instrument.name,
        "market": listing.market,
        "code": listing.code,
        "packet_sha256": packet_sha256,
        "entry_date": entry.quote_date.isoformat(),
        "entry_price": entry.price,
        "exit_date": exit_quote.quote_date.isoformat(),
        "exit_price": exit_quote.price,
        "gross_return_pct": gross_return,
        "transaction_cost_pct": round_trip_cost,
        "net_return_pct": gross_return - round_trip_cost,
    }


def _benchmark_return(
    session: Session,
    *,
    listing_id: int,
    signal_date: date,
    exit_target: date,
) -> float | None:
    entry = _quote_at_or_before(session, listing_id, signal_date)
    exit_quote = _quote_at_or_before(session, listing_id, exit_target)
    if (
        entry is None
        or exit_quote is None
        or (exit_target - exit_quote.quote_date).days > 7
    ):
        return None
    return (exit_quote.price / entry.price - 1) * 100


def _quote_at_or_before(
    session: Session,
    listing_id: int,
    as_of: date,
) -> QuoteObservation | None:
    cutoff = datetime.combine(as_of, time.max)
    return session.scalar(
        select(QuoteObservation)
        .where(
            QuoteObservation.listing_id == listing_id,
            QuoteObservation.observed_at <= cutoff,
        )
        .order_by(QuoteObservation.observed_at.desc(), QuoteObservation.id.desc())
        .limit(1)
    )


def _missing_outcome(
    instrument_id: int,
    packet_sha256: str,
    reason: str,
) -> dict[str, Any]:
    return {
        "status": "incomplete",
        "instrument_id": instrument_id,
        "packet_sha256": packet_sha256,
        "reason": reason,
        "gross_return_pct": None,
        "transaction_cost_pct": None,
        "net_return_pct": None,
    }
