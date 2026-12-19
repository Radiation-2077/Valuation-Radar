from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class ProfileOut(BaseModel):
    code: str
    label: str
    description: str
    weights: dict[str, float]


class MetaResponse(BaseModel):
    profiles: list[ProfileOut]
    default_profile: str
    algorithm_version: str


class FreshnessOut(BaseModel):
    ranking_as_of: datetime
    latest_analysis_date: date | None
    latest_price_date: date | None
    stale_after_days: int
    stale_units: int
    status: str


class ScoreOut(BaseModel):
    margin: float | None = None
    base: float | None = None
    risk: float | None = None
    stability: float | None = None
    total: float | None = None
    band: str = "D"


class RankingItemOut(BaseModel):
    valuation_market_id: int
    report_id: int
    instrument_id: int
    name: str
    market: str
    code: str
    currency: str
    industry: str
    path: str
    analysis_date: date
    stale_days: int
    price: float
    price_date: date
    fair_low: float
    fair_mid: float
    fair_high: float
    safety_margin_pct: float | None
    expected_return: dict[str, Any]
    max_drawdown_pct: float | None
    verdict: str
    thesis: str
    confidence: str
    rank: int | None
    score: ScoreOut
    base_income: float | None
    risk_adjusted_ratio: float | None
    value_reliance: float
    risk_flags: list[str]
    excluded_reasons: list[str]
    is_etf: bool


class RankingResponse(BaseModel):
    profile: str
    profile_label: str
    profile_description: str
    profile_weights: dict[str, float]
    algorithm_version: str
    main_board: list[RankingItemOut]
    etfs: list[RankingItemOut]
    excluded: list[RankingItemOut]
    top_three: list[RankingItemOut]
    counts: dict[str, int]
    freshness: FreshnessOut
    available_industries: list[str]
    available_paths: list[str]
    available_markets: list[str]


class QualityOut(BaseModel):
    rating: int
    label: str
    score: float | None
    moat: str
    summary: str


class CycleOut(BaseModel):
    stage: str
    position: float | None


class MarketSummaryOut(BaseModel):
    valuation_market_id: int
    market: str
    code: str
    currency: str
    price: float
    fair_low: float
    fair_mid: float
    fair_high: float
    safety_margin_pct: float | None
    pe: float | None
    pb: float | None
    dividend_yield_after_tax: float | None
    percentile: float | None
    expected_total: float | None
    expected_return: dict[str, Any]
    max_drawdown_pct: float | None
    downside: dict[str, Any]
    position: dict[str, Any]
    gauges: dict[str, Any]
    verdict: str


class ValuationDetailOut(BaseModel):
    valuation_market_id: int
    latest_valuation_market_id: int
    report_id: int
    valuation_run_id: str | None = None
    run_status: str | None = None
    run_replayable: bool = False
    previous_published_run_id: str | None = None
    instrument_id: int
    name: str
    market: str
    code: str
    currency: str
    asset_type: str
    assessment_status: str
    risk_assessment: dict[str, Any]
    path: str
    industry: str
    analysis_date: date
    generated_at: datetime | None
    price_date: date
    stale_days: int
    quality: QualityOut
    cycle: CycleOut
    conclusion: dict[str, str]
    price: float
    baseline_price: float
    current_price: float
    fair_low: float
    fair_mid: float
    fair_high: float
    safety_margin_pct: float | None
    effective_safety_margin_pct: float | None
    valuation: dict[str, float | None]
    gauges: dict[str, Any]
    expected_return: dict[str, Any]
    downside: dict[str, Any]
    position: dict[str, Any]
    verdict: str
    score: ScoreOut
    risks: list[str]
    missing: list[str] = Field(default_factory=list)
    notes: str
    risk_flags: list[str]
    excluded_reasons: list[str]
    same_company: list[MarketSummaryOut]
    macro: dict[str, Any]
    report_detail: dict[str, Any]


class InstrumentListingOut(BaseModel):
    market: str
    code: str
    currency: str
    enabled: bool


class InstrumentOut(BaseModel):
    id: int
    name: str
    asset_type: str
    path: str
    industry: str
    verdict: str
    enabled: bool
    archived_at: datetime | None
    archive_reason: str
    markets: list[str]
    listings: list[InstrumentListingOut]
    report_count: int
    latest_analysis_date: date | None


class InstrumentListOut(BaseModel):
    items: list[InstrumentOut]


class InstrumentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    code: str | None = Field(default=None, min_length=5, max_length=80)
    asset_type: Literal["stock", "etf"] = "stock"


class InstrumentCreateOut(BaseModel):
    instrument_id: int
    job_id: int
    valuation_job_id: int
    name: str
    market: str
    code: str
    currency: str
    asset_type: str
    status: str


class InstrumentArchiveOut(BaseModel):
    instrument_id: int
    name: str
    status: Literal["archived", "active"]
    archived_at: datetime | None
    archive_reason: str


class InstrumentPurgeOut(BaseModel):
    instrument_id: int
    name: str
    deleted_listings: int
    deleted_reports: int
    deleted_jobs: int


class ScheduleOut(BaseModel):
    enabled: bool
    frequency: str
    run_time: str
    timezone: str
    calendar_mode: str
    scope: str
    revaluation_mode: str
    stale_after_days: int
    next_run_at: datetime | None
    updated_at: datetime


class SchedulePatch(BaseModel):
    enabled: bool | None = None
    frequency: Literal["trading_daily", "weekly", "manual"] | None = None
    run_time: str | None = Field(default=None, pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    calendar_mode: Literal["CN", "HK", "ANY"] | None = None
    scope: Literal["all"] | None = None
    revaluation_mode: Literal["weekly_event", "weekly", "trading_daily", "off"] | None = None
    stale_after_days: int | None = Field(default=None, ge=1, le=90)


class DeepSeekSettingsOut(BaseModel):
    provider: Literal["deepseek"] = "deepseek"
    base_url: str
    model: Literal["deepseek-flash", "deepseek-v4-pro"]
    judgment_model: Literal["deepseek-flash", "deepseek-v4-pro"]
    configured: bool
    token_hint: str
    managed_by: Literal["panel", "environment", "none"]
    updated_at: datetime | None


class DeepSeekSettingsPatch(BaseModel):
    model: Literal["deepseek-flash", "deepseek-v4-pro"] = "deepseek-flash"
    judgment_model: Literal["deepseek-flash", "deepseek-v4-pro"] | None = None
    token: str | None = Field(default=None, max_length=512)
    clear_token: bool = False


class JobOut(BaseModel):
    id: int
    job_type: str
    trigger: str
    scope: str
    status: str
    phase: str
    scheduled_for: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    error: str
    error_code: str | None = None
    error_json: dict[str, Any] | None = None
    valuation_run_id: str | None = None
    details: dict[str, Any]
    created_at: datetime


class JobCreate(BaseModel):
    job_type: Literal["market_refresh"] = "market_refresh"
    scope: Literal["all"] = "all"


class JobListOut(BaseModel):
    items: list[JobOut]
    total: int
    limit: int
    offset: int


class JobEventOut(BaseModel):
    at: str
    phase: str
    message: str


class TokenUsageOut(BaseModel):
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    reasoning_output_tokens: int = 0


class AiCostEstimateOut(BaseModel):
    model: str
    period: str
    period_label: str
    amount_usd: float
    amount_cny: float
    usd_cny_rate: float
    fx_source: str
    cache_hit_input_usd_per_million: float
    cache_miss_input_usd_per_million: float
    output_usd_per_million: float


class AiRunDebugOut(BaseModel):
    id: int
    status: str
    model: str
    cli_version: str
    exit_code: int | None
    prompt_path: str
    output_path: str
    stderr: str
    metadata: dict[str, Any]
    started_at: datetime
    finished_at: datetime | None
    token_usage: TokenUsageOut | None = None
    cost_estimate: AiCostEstimateOut | None = None


class AiMilestoneOut(BaseModel):
    sequence: int
    kind: str
    message: str


class JobDebugOut(BaseModel):
    job: JobOut
    events: list[JobEventOut]
    ai_runs: list[AiRunDebugOut]
    current_action: str
    ai_events: list[AiMilestoneOut]


class ClearJobsOut(BaseModel):
    deleted: int


class DeleteJobOut(BaseModel):
    job_id: int
    deleted: bool
    terminated: bool


class ValuationRunDetailOut(BaseModel):
    schema_version: str = "1.0"
    run_id: str
    database_id: int | None
    instrument_id: int
    instrument_name: str
    analysis_date: date
    as_of: date
    status: str
    stage: str
    error_code: str | None = None
    error_message: str = ""
    retryable: bool = False
    replayable: bool = False
    audit_boundary: str
    previous_published_run_id: str | None = None
    previous_version_available: bool = False
    packet: dict[str, Any] | None = None
    facts: list[dict[str, Any]] = Field(default_factory=list)
    metrics: list[dict[str, Any]] = Field(default_factory=list)
    source_snapshots: list[dict[str, Any]] = Field(default_factory=list)
    assumptions: list[dict[str, Any]] = Field(default_factory=list)
    model_results: list[dict[str, Any]] = Field(default_factory=list)
    calculation_trace: dict[str, Any] | None = None
    formula_cards: list[dict[str, Any]] = Field(default_factory=list)
    card: dict[str, Any] | None = None
    blocking_errors: list[dict[str, Any]] = Field(default_factory=list)
    attempt_chain: list[dict[str, Any]] = Field(default_factory=list)
    snapshot_chain: list[dict[str, Any]] = Field(default_factory=list)
    artifacts: dict[str, Any] = Field(default_factory=dict)


class ValuationRunDiffOut(BaseModel):
    schema_version: str = "1.0"
    from_run_id: str
    to_run_id: str
    from_bundle_sha256: str
    to_bundle_sha256: str
    summary: dict[str, int]
    facts: list[dict[str, Any]]
    metrics: list[dict[str, Any]]
    assumptions: list[dict[str, Any]]
    model_outputs: list[dict[str, Any]]
    card_text: list[dict[str, Any]]
    section_lineage: dict[str, Any]
    llm_usage: dict[str, Any]


class ValuationRunListItemOut(BaseModel):
    run_id: str
    instrument_id: int
    analysis_date: date
    as_of: date
    status: str
    stage: str
    replayable: bool
    bundle_available: bool
    previous_published_run_id: str | None
    created_at: datetime
    finished_at: datetime | None


class ValuationRunListOut(BaseModel):
    items: list[ValuationRunListItemOut]


class AssumptionSimulationRequest(BaseModel):
    overrides: dict[str, float] = Field(default_factory=dict)


class AssumptionControlOut(BaseModel):
    key: str
    label: str
    value: float
    unit: str
    minimum: float
    maximum: float
    step: float
    group: str
    model_id: str = ""
    model_label: str = ""
    reason: str


class AssumptionSimulationOut(BaseModel):
    schema_version: str = "1.0"
    basis_run_id: str
    instrument_id: int
    instrument_name: str
    market: str
    currency: str
    assumptions: list[AssumptionControlOut]
    model_ids: list[str]
    model_labels: list[str]
    baseline: dict[str, Any]
    simulated: dict[str, Any]
    conclusion: dict[str, Any]
    card: dict[str, Any]
    published: bool = False
    override_sha256: str


class AskAiConversationCreate(BaseModel):
    title: str | None = Field(default=None, max_length=120)
    valuation_run_id: str


class AskAiConversationOut(BaseModel):
    id: int
    instrument_id: int
    title: str
    latest_run_id: str | None
    latest_published_run_id: str | None
    version_outdated: bool
    status: str
    created_at: datetime
    updated_at: datetime


class AskAiMessageOut(BaseModel):
    id: int
    role: str
    content_blocks: list[dict[str, Any]]
    valuation_run_id: str
    selected_ref: str
    explanation_modes: list[str]
    grounding_status: str
    skill_name: str
    skill_version: str
    context_manifest_path: str
    context_manifest_sha256: str
    prompt_sha256: str
    explanation_sha256: str
    model_name: str
    model_version: str
    input_tokens: int
    output_tokens: int
    first_token_ms: int | None
    stream_duration_ms: int | None
    status: str
    error_code: str | None
    created_at: datetime


class AskAiConversationDetailOut(BaseModel):
    conversation: AskAiConversationOut
    messages: list[AskAiMessageOut]


class AskAiMessageCreate(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    valuation_run_id: str
    selected_refs: list[str] = Field(default_factory=list, max_length=20)
    retry_from_message_id: int | None = Field(default=None, ge=1)
    deep_thinking: bool = False
    web_search: bool = False
    mode_hint: Literal[
        "result_trace",
        "method",
        "data_quality",
        "assumption_review",
        "reasonableness",
        "what_if",
    ] | None = None
