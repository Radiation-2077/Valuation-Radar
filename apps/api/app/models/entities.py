from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
    )


class Instrument(TimestampMixin, Base):
    __tablename__ = "instruments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    asset_type: Mapped[str] = mapped_column(String(20), default="stock")
    path: Mapped[str] = mapped_column(String(20), default="stable")
    industry: Mapped[str] = mapped_column(String(100), default="")
    cycle_stage: Mapped[str] = mapped_column(String(200), default="")
    cycle_position: Mapped[float | None] = mapped_column(Float)
    quality_rating: Mapped[int] = mapped_column(Integer, default=0)
    quality_label: Mapped[str] = mapped_column(String(50), default="")
    quality_score: Mapped[float] = mapped_column(Float, default=0)
    moat: Mapped[str] = mapped_column(String(20), default="")
    gate_pass: Mapped[bool] = mapped_column(Boolean, default=False)
    gate_reason: Mapped[str] = mapped_column(Text, default="")
    verdict: Mapped[str] = mapped_column(String(20), default="")
    thesis: Mapped[str] = mapped_column(Text, default="")
    confidence: Mapped[str] = mapped_column(String(20), default="中")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    archive_reason: Mapped[str] = mapped_column(String(200), default="")

    listings: Mapped[list[Listing]] = relationship(
        back_populates="instrument",
        cascade="all, delete-orphan",
    )
    reports: Mapped[list[ValuationReport]] = relationship(
        back_populates="instrument",
        cascade="all, delete-orphan",
    )


class Listing(TimestampMixin, Base):
    __tablename__ = "listings"
    __table_args__ = (UniqueConstraint("market", "code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id", ondelete="CASCADE"))
    market: Mapped[str] = mapped_column(String(10), index=True)
    code: Mapped[str] = mapped_column(String(30), index=True)
    currency: Mapped[str] = mapped_column(String(10), default="CNY")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)

    instrument: Mapped[Instrument] = relationship(back_populates="listings")
    market_snapshots: Mapped[list[ValuationMarket]] = relationship(back_populates="listing")
    quote_observations: Mapped[list[QuoteObservation]] = relationship(
        back_populates="listing",
        cascade="all, delete-orphan",
    )


class ValuationReport(TimestampMixin, Base):
    __tablename__ = "valuation_reports"
    __table_args__ = (UniqueConstraint("instrument_id", "analysis_date", "revision"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id", ondelete="CASCADE"))
    valuation_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("valuation_runs.id", ondelete="SET NULL"),
        index=True,
    )
    analysis_date: Mapped[date] = mapped_column(Date, index=True)
    generated_at: Mapped[datetime | None] = mapped_column(DateTime)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    schema_version: Mapped[str] = mapped_column(String(20), default="1.0")
    source: Mapped[str] = mapped_column(String(30), default="valuation")
    macro: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    risks: Mapped[list[str]] = mapped_column(JSON, default=list)
    missing: Mapped[list[str]] = mapped_column(JSON, default=list)
    notes: Mapped[str] = mapped_column(Text, default="")
    raw_card: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    detail_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=dict)
    card_sha256: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(30), default="published", index=True)

    instrument: Mapped[Instrument] = relationship(back_populates="reports")
    valuation_run: Mapped[ValuationRun | None] = relationship(back_populates="report")
    markets: Mapped[list[ValuationMarket]] = relationship(
        back_populates="report",
        cascade="all, delete-orphan",
    )


class ValuationRun(Base):
    __tablename__ = "valuation_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    instrument_id: Mapped[int] = mapped_column(
        ForeignKey("instruments.id", ondelete="CASCADE"),
        index=True,
    )
    analysis_date: Mapped[date] = mapped_column(Date, index=True)
    as_of: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[str] = mapped_column(String(30), default="initialized", index=True)
    stage: Mapped[str] = mapped_column(String(50), default="initialized", index=True)
    code_commit: Mapped[str | None] = mapped_column(String(100))
    registry_version: Mapped[str] = mapped_column(String(30), default="1.0.0")
    collection_result_path: Mapped[str | None] = mapped_column(String(500))
    collection_result_sha256: Mapped[str | None] = mapped_column(String(100))
    collection_config_sha256: Mapped[str | None] = mapped_column(String(100))
    blocked_stage: Mapped[str | None] = mapped_column(String(50))
    blocking_error_code: Mapped[str | None] = mapped_column(String(64), index=True)
    blocking_errors_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON,
        default=list,
    )
    retryable: Mapped[bool] = mapped_column(Boolean, default=False)
    packet_path: Mapped[str | None] = mapped_column(String(500))
    packet_sha256: Mapped[str | None] = mapped_column(String(100))
    packet_summary_path: Mapped[str | None] = mapped_column(String(500))
    packet_summary_sha256: Mapped[str | None] = mapped_column(String(100))
    judgment_path: Mapped[str | None] = mapped_column(String(500))
    judgment_sha256: Mapped[str | None] = mapped_column(String(100))
    model_results_path: Mapped[str | None] = mapped_column(String(500))
    model_results_sha256: Mapped[str | None] = mapped_column(String(100))
    trace_path: Mapped[str | None] = mapped_column(String(500))
    trace_sha256: Mapped[str | None] = mapped_column(String(100))
    bundle_path: Mapped[str | None] = mapped_column(String(500))
    bundle_sha256: Mapped[str | None] = mapped_column(String(100))
    previous_published_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("valuation_runs.id", ondelete="SET NULL"),
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    error: Mapped[str] = mapped_column(Text, default="")

    instrument: Mapped[Instrument] = relationship()
    report: Mapped[ValuationReport | None] = relationship(back_populates="valuation_run")


class ValuationMarket(TimestampMixin, Base):
    __tablename__ = "valuation_markets"
    __table_args__ = (UniqueConstraint("report_id", "listing_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("valuation_reports.id", ondelete="CASCADE"))
    listing_id: Mapped[int] = mapped_column(ForeignKey("listings.id", ondelete="CASCADE"))
    price: Mapped[float] = mapped_column(Float)
    price_date: Mapped[date] = mapped_column(Date)
    fair_low: Mapped[float] = mapped_column(Float)
    fair_mid: Mapped[float] = mapped_column(Float)
    fair_high: Mapped[float] = mapped_column(Float)
    safety_margin_pct: Mapped[float | None] = mapped_column(Float)
    pe: Mapped[float | None] = mapped_column(Float)
    pb: Mapped[float | None] = mapped_column(Float)
    dividend_yield_after_tax: Mapped[float | None] = mapped_column(Float)
    percentile: Mapped[float | None] = mapped_column(Float)
    gauges: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    expected_return: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    downside: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    position: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    verdict: Mapped[str] = mapped_column(String(20), default="")

    report: Mapped[ValuationReport] = relationship(back_populates="markets")
    listing: Mapped[Listing] = relationship(back_populates="market_snapshots")


class RankingRun(Base):
    __tablename__ = "ranking_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    as_of: Mapped[datetime] = mapped_column(DateTime, index=True)
    profile: Mapped[str] = mapped_column(String(30), index=True)
    algorithm_version: Mapped[str] = mapped_column(String(20), default="1.0")
    config_hash: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(20), default="published")

    entries: Mapped[list[RankingEntry]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
    )


class RankingEntry(Base):
    __tablename__ = "ranking_entries"
    __table_args__ = (UniqueConstraint("run_id", "valuation_market_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("ranking_runs.id", ondelete="CASCADE"))
    valuation_market_id: Mapped[int] = mapped_column(
        ForeignKey("valuation_markets.id", ondelete="CASCADE")
    )
    rank: Mapped[int | None] = mapped_column(Integer)
    band: Mapped[str] = mapped_column(String(2), default="D")
    score: Mapped[float | None] = mapped_column(Float)
    score_margin: Mapped[float | None] = mapped_column(Float)
    score_base: Mapped[float | None] = mapped_column(Float)
    score_risk: Mapped[float | None] = mapped_column(Float)
    score_stability: Mapped[float | None] = mapped_column(Float)
    effective_safety_margin_pct: Mapped[float | None] = mapped_column(Float)
    current_price: Mapped[float | None] = mapped_column(Float)
    base_income: Mapped[float | None] = mapped_column(Float)
    expected_total: Mapped[float | None] = mapped_column(Float)
    max_drawdown_pct: Mapped[float | None] = mapped_column(Float)
    risk_adjusted_ratio: Mapped[float | None] = mapped_column(Float)
    value_reliance: Mapped[float] = mapped_column(Float, default=0)
    excluded_reasons: Mapped[list[str]] = mapped_column(JSON, default=list)
    risk_flags: Mapped[list[str]] = mapped_column(JSON, default=list)

    run: Mapped[RankingRun] = relationship(back_populates="entries")
    valuation_market: Mapped[ValuationMarket] = relationship()


class QuoteObservation(Base):
    __tablename__ = "quote_observations"
    __table_args__ = (UniqueConstraint("listing_id", "source", "observed_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    listing_id: Mapped[int] = mapped_column(ForeignKey("listings.id", ondelete="CASCADE"))
    observed_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    quote_date: Mapped[date] = mapped_column(Date, index=True)
    price: Mapped[float] = mapped_column(Float)
    previous_close: Mapped[float | None] = mapped_column(Float)
    change_pct: Mapped[float | None] = mapped_column(Float)
    pe: Mapped[float | None] = mapped_column(Float)
    pb: Mapped[float | None] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(30))
    source_name: Mapped[str] = mapped_column(String(100), default="")
    source_snapshot_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_snapshots.id", ondelete="RESTRICT"),
        index=True,
    )
    source_attempt_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_fetch_attempts.id", ondelete="SET NULL"),
        index=True,
    )
    raw: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    listing: Mapped[Listing] = relationship(back_populates="quote_observations")


class MacroObservation(Base):
    __tablename__ = "macro_observations"
    __table_args__ = (UniqueConstraint("key", "source", "as_of"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(40), index=True)
    as_of: Mapped[date] = mapped_column(Date, index=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    value: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(20), default="")
    source: Mapped[str] = mapped_column(String(200))
    raw: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class SourceSnapshot(Base):
    __tablename__ = "source_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "provider",
            "adapter_id",
            "adapter_version",
            "content_sha256",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id", ondelete="SET NULL"),
        index=True,
    )
    provider: Mapped[str] = mapped_column(String(50), index=True)
    adapter_id: Mapped[str] = mapped_column(String(100), index=True)
    adapter_version: Mapped[str] = mapped_column(String(30))
    retrieved_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    observed_at: Mapped[date | None] = mapped_column(Date, index=True)
    available_at: Mapped[date | None] = mapped_column(Date, index=True)
    available_at_basis: Mapped[str] = mapped_column(String(30), default="fetched_at")
    content_type: Mapped[str] = mapped_column(String(100), default="")
    content_encoding: Mapped[str] = mapped_column(String(30), default="")
    content_bytes: Mapped[int] = mapped_column(Integer)
    content_complete: Mapped[bool] = mapped_column(Boolean, default=True)
    content_sha256: Mapped[str] = mapped_column(String(64), index=True)
    storage_path: Mapped[str] = mapped_column(String(500))
    validation_passed: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    validation_errors_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    parser_version: Mapped[str] = mapped_column(String(100), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class SourceFetchAttempt(Base):
    __tablename__ = "source_fetch_attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[str] = mapped_column(String(100), index=True)
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id", ondelete="SET NULL"),
        index=True,
    )
    metric_group: Mapped[str] = mapped_column(String(50), index=True)
    market: Mapped[str | None] = mapped_column(String(10))
    provider: Mapped[str] = mapped_column(String(50), index=True)
    adapter_id: Mapped[str] = mapped_column(String(100))
    adapter_version: Mapped[str] = mapped_column(String(30))
    request_fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    request_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    attempt_number: Mapped[int] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    finished_at: Mapped[datetime] = mapped_column(DateTime)
    http_status: Mapped[int | None] = mapped_column(Integer)
    outcome: Mapped[str] = mapped_column(String(30), index=True)
    error_code: Mapped[str | None] = mapped_column(String(50), index=True)
    error_message: Mapped[str] = mapped_column(Text, default="")
    retryable: Mapped[bool] = mapped_column(Boolean, default=False)
    snapshot_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_snapshots.id", ondelete="SET NULL"),
        index=True,
    )


class AdapterHealth(Base):
    __tablename__ = "adapter_health"
    __table_args__ = (
        UniqueConstraint("provider", "adapter_id", "adapter_version"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(50), index=True)
    adapter_id: Mapped[str] = mapped_column(String(100), index=True)
    adapter_version: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20), default="healthy", index=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    last_error_code: Mapped[str | None] = mapped_column(String(50))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime)
    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class FactObservation(Base):
    __tablename__ = "fact_observations"
    __table_args__ = (UniqueConstraint("fact_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fact_key: Mapped[str] = mapped_column(String(64), index=True)
    instrument_id: Mapped[int] = mapped_column(
        ForeignKey("instruments.id", ondelete="CASCADE"),
        index=True,
    )
    provider: Mapped[str] = mapped_column(String(50), index=True)
    adapter_id: Mapped[str] = mapped_column(String(100), index=True)
    metric_code: Mapped[str] = mapped_column(String(100), index=True)
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date, index=True)
    period_type: Mapped[str] = mapped_column(String(30), index=True)
    frequency: Mapped[str] = mapped_column(String(30))
    basis: Mapped[str] = mapped_column(String(30))
    currency: Mapped[str] = mapped_column(String(10))
    unit: Mapped[str] = mapped_column(String(30))
    numeric_value: Mapped[float | None] = mapped_column(Float)
    text_value: Mapped[str | None] = mapped_column(Text)
    observed_at: Mapped[date] = mapped_column(Date, index=True)
    available_at: Mapped[date] = mapped_column(Date, index=True)
    available_at_basis: Mapped[str] = mapped_column(String(30))
    backtest_eligible: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    source_snapshot_id: Mapped[int] = mapped_column(
        ForeignKey("source_snapshots.id", ondelete="RESTRICT"),
        index=True,
    )
    source_attempt_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_fetch_attempts.id", ondelete="SET NULL"),
        index=True,
    )
    source_locator: Mapped[str] = mapped_column(String(300))
    parser_version: Mapped[str] = mapped_column(String(100))
    quality_status: Mapped[str] = mapped_column(String(30), index=True)
    revision_of_id: Mapped[int | None] = mapped_column(
        ForeignKey("fact_observations.id", ondelete="SET NULL"),
        index=True,
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class AnalysisSectionCache(Base):
    __tablename__ = "analysis_section_cache"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(
        ForeignKey("instruments.id", ondelete="CASCADE"),
        index=True,
    )
    section_key: Mapped[str] = mapped_column(String(100), index=True)
    content_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    input_refs_json: Mapped[list[str]] = mapped_column(JSON)
    input_hashes_json: Mapped[dict[str, str]] = mapped_column(JSON)
    model_versions_json: Mapped[dict[str, str]] = mapped_column(JSON)
    text_sha256: Mapped[str] = mapped_column(String(64))
    created_from_run_id: Mapped[str] = mapped_column(String(100), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    invalidation_reason: Mapped[str] = mapped_column(String(300), default="")


class AskCodexConversation(Base):
    __tablename__ = "ask_codex_conversations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(
        ForeignKey("instruments.id", ondelete="CASCADE"),
        index=True,
    )
    title: Mapped[str] = mapped_column(String(120))
    latest_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("valuation_runs.id", ondelete="SET NULL"),
        index=True,
    )
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)

    messages: Mapped[list[AskCodexMessage]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
    )


class AskCodexMessage(Base):
    __tablename__ = "ask_codex_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("ask_codex_conversations.id", ondelete="CASCADE"),
        index=True,
    )
    role: Mapped[str] = mapped_column(String(20))
    content_blocks_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON,
        default=list,
    )
    valuation_run_id: Mapped[int] = mapped_column(
        ForeignKey("valuation_runs.id", ondelete="RESTRICT"),
        index=True,
    )
    selected_ref: Mapped[str] = mapped_column(String(300), default="")
    explanation_modes_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    grounding_status: Mapped[str] = mapped_column(String(30), default="")
    skill_name: Mapped[str] = mapped_column(String(100), default="")
    skill_version: Mapped[str] = mapped_column(String(30), default="")
    context_manifest_path: Mapped[str] = mapped_column(String(500), default="")
    context_manifest_sha256: Mapped[str] = mapped_column(String(100), default="")
    prompt_sha256: Mapped[str] = mapped_column(String(100), default="")
    explanation_sha256: Mapped[str] = mapped_column(String(100), default="")
    model_name: Mapped[str] = mapped_column(String(100), default="")
    model_version: Mapped[str] = mapped_column(String(100), default="")
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    first_token_ms: Mapped[int | None] = mapped_column(Integer)
    stream_duration_ms: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="completed")
    error_code: Mapped[str | None] = mapped_column(String(50))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)

    conversation: Mapped[AskCodexConversation] = relationship(
        back_populates="messages"
    )


class ScheduleSetting(TimestampMixin, Base):
    __tablename__ = "schedule_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    frequency: Mapped[str] = mapped_column(String(30), default="trading_daily")
    run_time: Mapped[str] = mapped_column(String(5), default="18:30")
    timezone: Mapped[str] = mapped_column(String(50), default="Asia/Shanghai")
    calendar_mode: Mapped[str] = mapped_column(String(20), default="CN")
    scope: Mapped[str] = mapped_column(String(20), default="all")
    revaluation_mode: Mapped[str] = mapped_column(String(30), default="weekly_event")
    stale_after_days: Mapped[int] = mapped_column(Integer, default=7)


class JobRun(Base):
    __tablename__ = "job_runs"
    __table_args__ = (UniqueConstraint("idempotency_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_type: Mapped[str] = mapped_column(String(30), index=True)
    trigger: Mapped[str] = mapped_column(String(20), default="manual")
    scope: Mapped[str] = mapped_column(String(50), default="all")
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    phase: Mapped[str] = mapped_column(String(30), default="queued")
    idempotency_key: Mapped[str] = mapped_column(String(200))
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    error: Mapped[str] = mapped_column(Text, default="")
    error_code: Mapped[str | None] = mapped_column(String(50), index=True)
    error_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    related_valuation_run_id: Mapped[int | None] = mapped_column(Integer, index=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class AiRun(Base):
    __tablename__ = "ai_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("job_runs.id", ondelete="CASCADE"), index=True)
    instrument_id: Mapped[int] = mapped_column(
        ForeignKey("instruments.id", ondelete="CASCADE"),
        index=True,
    )
    status: Mapped[str] = mapped_column(String(30), default="running", index=True)
    cli_version: Mapped[str] = mapped_column(String(100), default="")
    model: Mapped[str] = mapped_column(String(100), default="")
    prompt_path: Mapped[str] = mapped_column(String(500), default="")
    output_path: Mapped[str] = mapped_column(String(500), default="")
    exit_code: Mapped[int | None] = mapped_column(Integer)
    stderr: Mapped[str] = mapped_column(Text, default="")
    error_code: Mapped[str | None] = mapped_column(String(50), index=True)
    error_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    input_packet_sha256: Mapped[str | None] = mapped_column(String(100))
    prompt_sha256: Mapped[str | None] = mapped_column(String(100))
    output_sha256: Mapped[str | None] = mapped_column(String(100))
    model_name: Mapped[str | None] = mapped_column(String(100))
    model_version: Mapped[str | None] = mapped_column(String(100))
    call_type: Mapped[str | None] = mapped_column(String(30))
    context_manifest_path: Mapped[str | None] = mapped_column(String(500))
    context_manifest_sha256: Mapped[str | None] = mapped_column(String(100))
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    cached_input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    affected_sections_json: Mapped[list[str] | None] = mapped_column(JSON)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
