export type ProfileCode = "conservative" | "balanced" | "aggressive";

export interface Score {
  margin: number | null;
  base: number | null;
  risk: number | null;
  stability: number | null;
  total: number | null;
  band: string;
}

export interface RankingItem {
  valuation_market_id: number;
  report_id: number;
  instrument_id: number;
  name: string;
  market: string;
  code: string;
  currency: string;
  industry: string;
  path: string;
  analysis_date: string;
  stale_days: number;
  price: number;
  price_date: string;
  fair_low: number;
  fair_mid: number;
  fair_high: number;
  safety_margin_pct: number | null;
  expected_return: Record<string, number | null>;
  max_drawdown_pct: number | null;
  verdict: string;
  thesis: string;
  confidence: string;
  rank: number | null;
  score: Score;
  base_income: number | null;
  risk_adjusted_ratio: number | null;
  value_reliance: number;
  risk_flags: string[];
  excluded_reasons: string[];
  is_etf: boolean;
}

export interface Freshness {
  ranking_as_of: string;
  latest_analysis_date: string | null;
  latest_price_date: string | null;
  stale_after_days: number;
  stale_units: number;
  status: string;
}

export interface RankingResponse {
  profile: ProfileCode;
  profile_label: string;
  profile_description: string;
  profile_weights: {
    margin: number;
    base: number;
    risk: number;
    stability: number;
  };
  algorithm_version: string;
  main_board: RankingItem[];
  etfs: RankingItem[];
  excluded: RankingItem[];
  top_three: RankingItem[];
  counts: Record<string, number>;
  freshness: Freshness;
  available_industries: string[];
  available_paths: string[];
  available_markets: string[];
}

export interface ValuationDetail {
  valuation_market_id: number;
  latest_valuation_market_id: number;
  report_id: number;
  valuation_run_id: string | null;
  run_status: string | null;
  run_replayable: boolean;
  previous_published_run_id: string | null;
  instrument_id: number;
  name: string;
  market: string;
  code: string;
  currency: string;
  asset_type: string;
  assessment_status?: "valued" | "low_confidence" | "insufficient_data";
  risk_assessment?: {
    level: "low" | "medium" | "high" | "critical";
    flags: Array<{
      code: string;
      label: string;
      severity: "low" | "medium" | "high" | "critical";
    }>;
  };
  path: string;
  industry: string;
  analysis_date: string;
  generated_at: string | null;
  price_date: string;
  stale_days: number;
  quality: {
    rating: number;
    label: string;
    score: number | null;
    moat: string;
    summary: string;
  };
  cycle: {
    stage: string;
    position: number | null;
  };
  conclusion: {
    verdict: string;
    summary: string;
    thesis: string;
    confidence: string;
  };
  price: number;
  baseline_price: number;
  current_price: number;
  fair_low: number;
  fair_mid: number;
  fair_high: number;
  safety_margin_pct: number | null;
  effective_safety_margin_pct: number | null;
  valuation: Record<string, number | null>;
  gauges: Record<string, number>;
  expected_return: Record<string, number | null>;
  downside: {
    max_drawdown_pct?: number | null;
    scenario?: string;
  };
  position: {
    tranches?: Array<{
      level: number;
      price: number;
      allocation_pct: number;
      active: boolean;
    }>;
  };
  verdict: string;
  score: Score;
  risks: string[];
  missing: string[];
  notes: string;
  risk_flags: string[];
  excluded_reasons: string[];
  same_company: Array<{
    valuation_market_id: number;
    market: string;
    code: string;
    currency: string;
    price: number;
    fair_low: number;
    fair_mid: number;
    fair_high: number;
    safety_margin_pct: number | null;
    pe: number | null;
    pb: number | null;
    dividend_yield_after_tax: number | null;
    percentile: number | null;
    expected_total: number | null;
    expected_return: Record<string, number | null>;
    max_drawdown_pct: number | null;
    downside: {
      max_drawdown_pct?: number | null;
      scenario?: string;
    };
    position: {
      tranches?: Array<{
        level: number;
        price: number;
        allocation_pct: number;
        active: boolean;
      }>;
    };
    gauges: Record<string, number>;
    verdict: string;
  }>;
  macro: Record<string, number | string | null>;
  report_detail: {
    sections?: ReportDetailSection[];
    foot?: string;
  };
}

export interface ReportDetailBlock {
  type: string;
  [key: string]: unknown;
}

export interface ReportDetailSection {
  id?: string;
  role?: string;
  module?: string;
  title: string;
  market?: string;
  blocks: ReportDetailBlock[];
}

export interface RankingFilters {
  profile: ProfileCode;
  market?: string;
  path?: string;
  industry?: string;
}

export interface InstrumentCreatePayload {
  name: string;
  code?: string;
  asset_type: "stock" | "etf";
}

export interface InstrumentCreateResult {
  instrument_id: number;
  job_id: number;
  valuation_job_id: number;
  name: string;
  market: string;
  code: string;
  currency: string;
  asset_type: string;
  status: string;
}

export interface InstrumentListing {
  market: string;
  code: string;
  currency: string;
  enabled: boolean;
}

export interface Instrument {
  id: number;
  name: string;
  asset_type: string;
  path: string;
  industry: string;
  verdict: string;
  enabled: boolean;
  archived_at: string | null;
  archive_reason: string;
  markets: string[];
  listings: InstrumentListing[];
  report_count: number;
  latest_analysis_date: string | null;
}

export interface InstrumentList {
  items: Instrument[];
}

export interface InstrumentLifecycleResult {
  instrument_id: number;
  name: string;
  status: "active" | "archived";
  archived_at: string | null;
  archive_reason: string;
}

export interface InstrumentPurgeResult {
  instrument_id: number;
  name: string;
  deleted_listings: number;
  deleted_reports: number;
  deleted_jobs: number;
}

export interface Schedule {
  enabled: boolean;
  frequency: "trading_daily" | "weekly" | "manual";
  run_time: string;
  timezone: string;
  calendar_mode: "CN" | "HK" | "ANY";
  scope: "all";
  revaluation_mode: "weekly_event" | "weekly" | "trading_daily" | "off";
  stale_after_days: number;
  next_run_at: string | null;
  updated_at: string;
}

export interface SchedulePatch {
  enabled?: boolean;
  frequency?: Schedule["frequency"];
  run_time?: string;
  calendar_mode?: Schedule["calendar_mode"];
  stale_after_days?: number;
  revaluation_mode?: Schedule["revaluation_mode"];
}

export interface DeepSeekSettings {
  provider: "deepseek";
  base_url: string;
  model: "deepseek-flash" | "deepseek-v4-pro";
  judgment_model: "deepseek-flash" | "deepseek-v4-pro";
  configured: boolean;
  token_hint: string;
  managed_by: "panel" | "environment" | "none";
  updated_at: string | null;
}

export interface DeepSeekSettingsPatch {
  model: DeepSeekSettings["model"];
  judgment_model?: DeepSeekSettings["judgment_model"] | null;
  token?: string | null;
  clear_token?: boolean;
}

export interface Job {
  id: number;
  job_type: string;
  trigger: string;
  scope: string;
  status: string;
  phase: string;
  scheduled_for: string | null;
  started_at: string | null;
  finished_at: string | null;
  error: string;
  error_code: string | null;
  error_json: Record<string, unknown> | null;
  valuation_run_id: string | null;
  details: Record<string, unknown>;
  created_at: string;
}

export interface JobList {
  items: Job[];
  total?: number;
  limit?: number;
  offset?: number;
}

export interface JobDebugEvent {
  at: string;
  phase: string;
  message: string;
}

export interface TokenUsage {
  input_tokens: number;
  cached_input_tokens: number;
  output_tokens: number;
  reasoning_output_tokens: number;
}

export interface AiCostEstimate {
  model: string;
  period: "peak" | "off_peak";
  period_label: string;
  amount_usd: number;
  amount_cny: number;
  usd_cny_rate: number;
  fx_source: string;
  cache_hit_input_usd_per_million: number;
  cache_miss_input_usd_per_million: number;
  output_usd_per_million: number;
}

export interface AiRunDebug {
  id: number;
  status: string;
  model: string;
  cli_version: string;
  exit_code: number | null;
  prompt_path: string;
  output_path: string;
  stderr: string;
  metadata: Record<string, unknown>;
  started_at: string;
  finished_at: string | null;
  token_usage: TokenUsage | null;
  cost_estimate: AiCostEstimate | null;
}

export interface AiMilestone {
  sequence: number;
  kind: string;
  message: string;
}

export interface JobDebug {
  job: Job;
  events: JobDebugEvent[];
  ai_runs: AiRunDebug[];
  current_action: string;
  ai_events: AiMilestone[];
}

export interface ClearJobsResult {
  deleted: number;
}

export interface DeleteJobResult {
  job_id: number;
  deleted: boolean;
  terminated: boolean;
}

export interface FormulaCard {
  model_id: string;
  model_version: string;
  formula_id: string;
  formula_version: string;
  latex: string;
  description: string;
  substitution: string;
  inputs: Record<string, string>;
  parameters: Record<string, unknown>;
  nodes: Array<Record<string, unknown>>;
}

export interface ValuationRunDetail {
  schema_version: string;
  run_id: string;
  database_id: number | null;
  instrument_id: number;
  instrument_name: string;
  analysis_date: string;
  as_of: string;
  status: string;
  stage: string;
  error_code: string | null;
  error_message: string;
  retryable: boolean;
  replayable: boolean;
  audit_boundary: string;
  previous_published_run_id: string | null;
  previous_version_available: boolean;
  packet: Record<string, unknown> | null;
  facts: Array<Record<string, unknown>>;
  metrics: Array<Record<string, unknown>>;
  source_snapshots: Array<Record<string, unknown>>;
  assumptions: Array<Record<string, unknown>>;
  model_results: Array<Record<string, unknown>>;
  calculation_trace: Record<string, unknown> | null;
  formula_cards: FormulaCard[];
  card: Record<string, unknown> | null;
  blocking_errors: Array<Record<string, unknown>>;
  attempt_chain: Array<Record<string, unknown>>;
  snapshot_chain: Array<Record<string, unknown>>;
  artifacts: Record<string, unknown>;
}

export interface AssumptionControl {
  key: string;
  label: string;
  value: number;
  unit: string;
  minimum: number;
  maximum: number;
  step: number;
  group: string;
  model_id: string;
  model_label: string;
  reason: string;
}

export interface AssumptionSimulation {
  schema_version: string;
  basis_run_id: string;
  instrument_id: number;
  instrument_name: string;
  market: string;
  currency: string;
  assumptions: AssumptionControl[];
  model_ids: string[];
  model_labels: string[];
  baseline: {
    price: number;
    fair_low: number;
    fair_mid: number;
    fair_high: number;
    safety_margin_pct: number;
    expected_return: Record<string, number>;
    downside: Record<string, unknown>;
    verdict: { code: string; label: string };
  };
  simulated: AssumptionSimulation["baseline"];
  conclusion: {
    verdict: { code: string; label: string };
    summary: string;
    thesis: string;
    confidence: { code: string; label: string };
  };
  card: Record<string, unknown>;
  published: boolean;
  override_sha256: string;
}

export interface AskAiConversation {
  id: number;
  instrument_id: number;
  title: string;
  latest_run_id: string | null;
  latest_published_run_id: string | null;
  version_outdated: boolean;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface AskAiMessage {
  id: number;
  role: "user" | "assistant";
  content_blocks: Array<Record<string, unknown>>;
  valuation_run_id: string;
  selected_ref: string;
  explanation_modes: string[];
  grounding_status: string;
  skill_name: string;
  skill_version: string;
  context_manifest_path: string;
  context_manifest_sha256: string;
  prompt_sha256: string;
  explanation_sha256: string;
  model_name: string;
  model_version: string;
  input_tokens: number;
  output_tokens: number;
  first_token_ms: number | null;
  stream_duration_ms: number | null;
  status: string;
  error_code: string | null;
  created_at: string;
}

export interface AskAiConversationDetail {
  conversation: AskAiConversation;
  messages: AskAiMessage[];
}
