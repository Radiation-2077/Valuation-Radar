import type {
  AiCostEstimate,
  AiMilestone,
  AiRunDebug,
  AskAiConversation,
  AskAiConversationDetail,
  AskAiMessage,
  AssumptionControl,
  AssumptionSimulation,
  ClearJobsResult,
  DeepSeekSettings,
  DeepSeekSettingsPatch,
  DeleteJobResult,
  Instrument,
  InstrumentCreatePayload,
  InstrumentCreateResult,
  InstrumentLifecycleResult,
  InstrumentList,
  InstrumentPurgeResult,
  Job,
  JobDebug,
  JobDebugEvent,
  JobList,
  ProfileCode,
  RankingFilters,
  RankingItem,
  RankingResponse,
  Schedule,
  SchedulePatch,
  TokenUsage,
  ValuationDetail,
  ValuationRunDetail,
} from "@/api/types";

import { buildDemoAnswer } from "./demoAi";
import {
  activeInstrumentIds,
  addableInstrumentIds,
  clone,
  getDemoData,
  getDemoState,
  instrumentCatalog,
  nowIso,
  saveDemoState,
} from "./store";

const MODEL_LABELS: Record<string, string> = {
  pb_roe: "PB-ROE",
  gordon_reverse: "Gordon",
  peg: "PEG",
  normalized_earnings_pe: "正常化 PE",
  pev_sensitivity: "P/EV",
};

const ASSUMPTION_ORDER = [
  "long_term_growth",
  "required_return_a",
  "growth_pct",
  "normalized_roe",
  "fair_pe_low",
  "fair_pe_mid",
  "fair_pe_high",
  "pev_low",
  "pev_mid",
  "pev_high",
  "expected_dividend",
  "expected_growth",
  "expected_fx",
  "expected_valuation",
  "stress_price",
] as const;

type AssumptionKey = (typeof ASSUMPTION_ORDER)[number];

const ASSUMPTION_META: Record<
  AssumptionKey,
  {
    label: string;
    group: "model" | "common";
    minimum: number;
    maximum: number;
    step: number;
    unit: string;
  }
> = {
  long_term_growth: {
    label: "长期增长",
    group: "model",
    minimum: -5,
    maximum: 20,
    step: 0.5,
    unit: "%/年",
  },
  required_return_a: {
    label: "A 股必要回报率",
    group: "model",
    minimum: 0,
    maximum: 30,
    step: 0.5,
    unit: "%/年",
  },
  growth_pct: {
    label: "PEG 增长率",
    group: "model",
    minimum: -100,
    maximum: 500,
    step: 1,
    unit: "%/年",
  },
  normalized_roe: {
    label: "正常化 ROE",
    group: "model",
    minimum: 0,
    maximum: 100,
    step: 0.5,
    unit: "%",
  },
  fair_pe_low: {
    label: "合理 PE 下限",
    group: "model",
    minimum: 0,
    maximum: 100,
    step: 1,
    unit: "x",
  },
  fair_pe_mid: {
    label: "合理 PE 中枢",
    group: "model",
    minimum: 0,
    maximum: 100,
    step: 1,
    unit: "x",
  },
  fair_pe_high: {
    label: "合理 PE 上限",
    group: "model",
    minimum: 0,
    maximum: 100,
    step: 1,
    unit: "x",
  },
  pev_low: {
    label: "合理 P/EV 下限",
    group: "model",
    minimum: 0,
    maximum: 5,
    step: 0.1,
    unit: "x",
  },
  pev_mid: {
    label: "合理 P/EV 中枢",
    group: "model",
    minimum: 0,
    maximum: 5,
    step: 0.1,
    unit: "x",
  },
  pev_high: {
    label: "合理 P/EV 上限",
    group: "model",
    minimum: 0,
    maximum: 5,
    step: 0.1,
    unit: "x",
  },
  expected_dividend: {
    label: "预期股息贡献",
    group: "common",
    minimum: -20,
    maximum: 30,
    step: 0.5,
    unit: "%/年",
  },
  expected_growth: {
    label: "预期增长贡献",
    group: "common",
    minimum: -20,
    maximum: 30,
    step: 0.5,
    unit: "%/年",
  },
  expected_fx: {
    label: "预期汇率贡献",
    group: "common",
    minimum: -30,
    maximum: 30,
    step: 0.5,
    unit: "%/年",
  },
  expected_valuation: {
    label: "预期估值修复",
    group: "common",
    minimum: -80,
    maximum: 80,
    step: 1,
    unit: "%/年",
  },
  stress_price: {
    label: "压力价格",
    group: "common",
    minimum: 0,
    maximum: 10_000_000,
    step: 0.1,
    unit: "元/股",
  },
};

export async function fetchRanking(
  filters: RankingFilters,
): Promise<RankingResponse> {
  const data = getDemoData();
  const base = clone(
    data.rankings[filters.profile] ?? data.rankings.balanced,
  );
  const active = new Set(activeInstrumentIds());
  const activeMain = base.main_board.filter((item) =>
    active.has(item.instrument_id),
  );
  const activeEtfs = base.etfs.filter((item) =>
    active.has(item.instrument_id),
  );
  const activeExcluded = base.excluded.filter((item) =>
    active.has(item.instrument_id),
  );
  const applyFilters = (items: RankingItem[]) =>
    items
      .filter((item) => !filters.market || item.market === filters.market)
      .filter((item) => !filters.path || item.path === filters.path)
      .filter(
        (item) => !filters.industry || item.industry === filters.industry,
      );
  const mainBoard = applyFilters(activeMain).map((item, index) => ({
    ...item,
    rank: index + 1,
    stale_days: 0,
  }));
  const etfs =
    filters.market && filters.market !== "CN"
      ? []
      : applyFilters(activeEtfs).map((item) => ({ ...item, stale_days: 0 }));
  const excluded = applyFilters(activeExcluded).map((item) => ({
    ...item,
    stale_days: 0,
  }));
  const activeAll = [...activeMain, ...activeEtfs, ...activeExcluded];
  const industries = new Set(activeAll.map((item) => item.industry));
  const paths = new Set(activeAll.map((item) => item.path));
  const markets = new Set(activeAll.map((item) => item.market));
  return {
    ...base,
    algorithm_version: "static_demo",
    freshness: {
      ...base.freshness,
      stale_units: 0,
      status: "demo",
    },
    main_board: mainBoard,
    etfs,
    excluded,
    top_three: mainBoard.slice(0, 3),
    counts: {
      main_board: mainBoard.length,
      etfs: etfs.length,
      excluded: excluded.length,
    },
    available_industries: base.available_industries.filter((item) =>
      industries.has(item),
    ),
    available_paths: base.available_paths.filter((item) => paths.has(item)),
    available_markets: base.available_markets.filter((item) =>
      markets.has(item),
    ),
  };
}

export async function fetchValuation(
  valuationMarketId: number,
  profile: string,
): Promise<ValuationDetail> {
  const data = getDemoData();
  const source = data.valuations[String(valuationMarketId)];
  if (!source) {
    throwError("当前静态演示没有这份估值详情");
  }
  const valuation = clone(source);
  const profileCode = normalizeProfile(profile);
  const rankingItem = data.rankings[profileCode]?.main_board.find(
    (item) => item.valuation_market_id === valuationMarketId,
  );
  if (rankingItem) {
    valuation.score = clone(rankingItem.score);
  }
  return valuation;
}

export async function simulateValuationAssumptions(
  valuationMarketId: number,
  overrides: Record<string, number>,
): Promise<AssumptionSimulation> {
  const data = getDemoData();
  const valuation = data.valuations[String(valuationMarketId)];
  if (!valuation) {
    throwError("当前静态演示没有这份估值详情");
  }
  const run = valuation.valuation_run_id
    ? data.runs[valuation.valuation_run_id] ?? null
    : null;
  const modelId = primaryModelId(valuation, run);
  const modelLabel = MODEL_LABELS[modelId] ?? modelId;
  const runAssumptions = new Map<string, Record<string, unknown>>();
  for (const item of run?.assumptions ?? []) {
    const key = String(item.key ?? "");
    if (key) runAssumptions.set(key, item);
  }
  const controls = ASSUMPTION_ORDER.flatMap((key) => {
    const meta = ASSUMPTION_META[key];
    const existing = runAssumptions.get(key);
    const fallback = fallbackAssumptionValue(key, valuation);
    const value = asNumber(existing?.value, fallback);
    if (existing === undefined && fallback === null) {
      return [];
    }
    const control: AssumptionControl = {
      key,
      label: meta.label,
      value: value ?? 0,
      unit: meta.unit,
      minimum: meta.minimum,
      maximum: meta.maximum,
      step: meta.step,
      group: meta.group,
      model_id: modelId,
      model_label: meta.group === "model" ? modelLabel : "",
      reason: cleanAssumptionReason(
        String(existing?.reason ?? `静态演示参数：${meta.label}`),
      ),
    };
    return [control];
  });
  const controlByKey = new Map(
    controls.map((control) => [control.key, control]),
  );
  const effective = (key: AssumptionKey): number => {
    const override = overrides[key];
    if (typeof override === "number" && Number.isFinite(override)) {
      return override;
    }
    return controlByKey.get(key)?.value ?? fallbackAssumptionValue(key, valuation) ?? 0;
  };
  const baseline = simulationBaseline(valuation);
  const modelFactor = simulationFactor(
    modelId,
    controls,
    effective,
  );
  const fairMid = baseline.fair_mid * modelFactor;
  const fairLow =
    fairMid * (baseline.fair_low / Math.max(baseline.fair_mid, 0.0001));
  const fairHigh =
    fairMid * (baseline.fair_high / Math.max(baseline.fair_mid, 0.0001));
  const safetyMargin =
    fairMid > 0 ? ((fairMid - valuation.price) / fairMid) * 100 : null;
  const expectedReturn = {
    dividend: effective("expected_dividend"),
    growth: effective("expected_growth"),
    fx: effective("expected_fx"),
    valuation: effective("expected_valuation"),
  };
  const expectedTotal = Object.values(expectedReturn).reduce(
    (total, value) => total + value,
    0,
  );
  const stressPrice =
    controlByKey.has("stress_price")
      ? effective("stress_price")
      : valuation.price;
  const drawdown =
    valuation.price > 0
      ? ((stressPrice - valuation.price) / valuation.price) * 100
      : baseline.downside.max_drawdown_pct;
  const verdict = verdictForMargin(safetyMargin);
  const simulated = {
    price: valuation.price,
    fair_low: fairLow,
    fair_mid: fairMid,
    fair_high: fairHigh,
    safety_margin_pct: safetyMargin ?? 0,
    expected_return: {
      dividend: expectedReturn.dividend,
      growth: expectedReturn.growth,
      valuation: expectedReturn.valuation,
      fx: expectedReturn.fx,
      total: expectedTotal,
    },
    downside: {
      ...valuation.downside,
      max_drawdown_pct: drawdown,
      scenario: "静态演示：按压力价格估算的下行空间。",
    },
    verdict,
  };
  return {
    schema_version: "1.0",
    basis_run_id: valuation.valuation_run_id ?? "run:static_demo",
    instrument_id: valuation.instrument_id,
    instrument_name: valuation.name,
    market: valuation.market,
    currency: valuation.currency,
    assumptions: controls,
    model_ids: [modelId],
    model_labels: [modelLabel],
    baseline,
    simulated,
    conclusion: {
      verdict,
      summary: `按当前静态演示参数，合理中枢约为 ${simulated.fair_mid.toFixed(2)} ${valuation.currency}，当前判断为“${verdict.label}”。`,
      thesis: valuation.conclusion.thesis,
      confidence: { code: "medium", label: "中等" },
    },
    card: { path: valuation.path, market: valuation.market },
    published: false,
    override_sha256: `demo:${hashString(JSON.stringify(overrides))}`,
  };
}

export async function fetchValuationRun(
  runId: string,
  filters: {
    factId?: string;
    metricId?: string;
    modelId?: string;
  } = {},
): Promise<ValuationRunDetail> {
  const data = getDemoData();
  const source = data.runs[runId];
  if (!source) {
    throwError("当前静态演示没有这份运行记录");
  }
  const detail = clone(source);
  if (filters.factId) {
    const needle = filters.factId.toLowerCase();
    detail.facts = detail.facts.filter((item) =>
      ["fact_id", "metric_code", "source_snapshot_id"].some((key) =>
        String(item[key] ?? "").toLowerCase().includes(needle),
      ),
    );
  }
  if (filters.metricId) {
    const needle = filters.metricId.toLowerCase();
    detail.metrics = detail.metrics.filter((item) =>
      ["metric_id", "metric_code"].some((key) =>
        String(item[key] ?? "").toLowerCase().includes(needle),
      ),
    );
  }
  if (filters.modelId) {
    const needle = filters.modelId.toLowerCase();
    detail.model_results = detail.model_results.filter((item) =>
      String(item.model_id ?? "").toLowerCase().includes(needle),
    );
    detail.formula_cards = detail.formula_cards.filter((item) =>
      item.model_id.toLowerCase().includes(needle),
    );
  }
  return detail;
}

export async function fetchSchedule(): Promise<Schedule> {
  return clone(getDemoState().schedule);
}

export async function updateSchedule(payload: SchedulePatch): Promise<Schedule> {
  const state = getDemoState();
  state.schedule = {
    ...state.schedule,
    ...payload,
    next_run_at:
      payload.enabled === false || payload.frequency === "manual"
        ? null
        : state.schedule.next_run_at ?? "2026-12-21T10:30:00.000Z",
    updated_at: nowIso(),
  };
  saveDemoState();
  return clone(state.schedule);
}

export async function fetchDeepSeekSettings(): Promise<DeepSeekSettings> {
  return clone(getDemoState().deepSeekSettings);
}

export async function updateDeepSeekSettings(
  payload: DeepSeekSettingsPatch,
): Promise<DeepSeekSettings> {
  const state = getDemoState();
  const settings = state.deepSeekSettings;
  settings.model = payload.model;
  if (payload.judgment_model) {
    settings.judgment_model = payload.judgment_model;
  }
  if (payload.clear_token) {
    settings.configured = false;
    settings.token_hint = "";
    settings.managed_by = "none";
  } else if (payload.token?.trim()) {
    const token = payload.token.trim();
    settings.configured = true;
    settings.token_hint = `••••${token.slice(-4)}`;
    settings.managed_by = "panel";
  }
  settings.updated_at = nowIso();
  saveDemoState();
  return clone(settings);
}

export async function fetchJobs(): Promise<JobList> {
  const items = clone(
    [...getDemoState().jobs].sort((left, right) => right.id - left.id),
  );
  return { items, total: items.length, limit: items.length, offset: 0 };
}

export async function fetchAllJobs(): Promise<JobList> {
  return fetchJobs();
}

export async function fetchJobDebug(jobId: number): Promise<JobDebug> {
  const job = getDemoState().jobs.find((item) => item.id === jobId);
  if (!job) throwError("任务不存在", 404);
  const events = jobEvents(job);
  const aiRuns =
    job.job_type === "valuation_refresh"
    && job.status === "succeeded"
    && job.valuation_run_id
      ? [demoAiRun(job)]
      : [];
  const aiEvents: AiMilestone[] = aiRuns.length
    ? [
        {
          sequence: 1,
          kind: "info",
          message: "DeepSeek API 演示请求已发送 · POST /chat/completions · deepseek-flash",
        },
        {
          sequence: 2,
          kind: "info",
          message: "静态演示：上下文按证据预算裁剪，不发送原始网页",
        },
        {
          sequence: 3,
          kind: "success",
          message: "判断结果已通过本地结构、引用和参数边界校验",
        },
      ]
    : [];
  return {
    job: clone(job),
    events,
    ai_runs: aiRuns,
    current_action: currentAction(job),
    ai_events: aiEvents,
  };
}

export async function clearJobs(): Promise<ClearJobsResult> {
  const state = getDemoState();
  const deleted = state.jobs.length;
  state.jobs = [];
  saveDemoState();
  return { deleted };
}

export async function deleteJob(jobId: number): Promise<DeleteJobResult> {
  const state = getDemoState();
  const job = state.jobs.find((item) => item.id === jobId);
  if (!job) throwError("任务不存在", 404);
  const terminated = ["queued", "running"].includes(job.status);
  state.jobs = state.jobs.filter((item) => item.id !== jobId);
  saveDemoState();
  return { job_id: jobId, deleted: true, terminated };
}

export async function createRefreshJob(): Promise<Job> {
  const job = createJob({
    job_type: "market_refresh",
    scope: "all",
    details: { scope: "all" },
  });
  scheduleMarketRefresh(job.id);
  return clone(job);
}

export async function requestRevaluation(instrumentId: number): Promise<Job> {
  const instrument = requireActiveInstrument(instrumentId);
  const job = createJob({
    job_type: "valuation_refresh",
    scope: `instrument:${instrumentId}`,
    details: {
      instrument: instrument.name,
      data_policy: "refresh_evidence",
      valuation_kind: "revaluation",
      prior_report_count: instrument.report_count,
    },
  });
  scheduleValuationJob(job.id, instrumentId);
  return clone(job);
}

export async function requestInstrumentDataRefresh(
  instrumentId: number,
): Promise<Job> {
  const instrument = requireActiveInstrument(instrumentId);
  const job = createJob({
    job_type: "instrument_data_refresh",
    scope: `instrument:${instrumentId}`,
    details: {
      instrument: instrument.name,
      data_only: true,
    },
  });
  scheduleDataRefresh(job.id, instrumentId);
  return clone(job);
}

export async function resumeJob(jobId: number): Promise<Job> {
  const state = getDemoState();
  const job = state.jobs.find((item) => item.id === jobId);
  if (!job) throwError("任务不存在", 404);
  if (job.job_type !== "valuation_refresh") {
    throwError("只有估值任务支持恢复", 409);
  }
  if (!["blocked", "failed", "interrupted", "cancelled"].includes(job.status)) {
    throwError("当前任务状态不能恢复", 409);
  }
  const instrumentId = scopeInstrumentId(job.scope);
  if (instrumentId === null) {
    throwError("估值任务缺少有效的标的", 409);
  }
  const now = nowIso();
  job.status = "queued";
  job.phase = "queued";
  job.started_at = null;
  job.finished_at = null;
  job.error = "";
  job.error_code = null;
  job.error_json = null;
  job.valuation_run_id = null;
  job.details = {
    instrument: job.details.instrument ?? "演示标的",
    valuation_kind: job.details.valuation_kind ?? "revaluation",
    prior_report_count: job.details.prior_report_count ?? 0,
    debug_events: [
      {
        at: now,
        phase: "queued",
        message: "任务已重新开始，等待演示 worker 执行",
      },
    ],
  };
  saveDemoState();
  scheduleValuationJob(job.id, instrumentId);
  return clone(job);
}

export async function createInstrument(
  payload: InstrumentCreatePayload,
): Promise<InstrumentCreateResult> {
  const state = getDemoState();
  const catalog = instrumentCatalog();
  const name = payload.name.trim();
  if (payload.asset_type !== "stock") {
    throwError("静态演示仅支持添加股票“美的集团”", 422);
  }
  const codes = (payload.code ?? "")
    .split(",")
    .map((item) => item.trim().toUpperCase())
    .filter(Boolean);
  const match = catalog.find(
    (item) =>
      item.name === name
      || item.listings.some((listing) => codes.includes(listing.code)),
  );
  if (!match) {
    throwError("静态演示仅支持添加“美的集团”（000333.SZ / 00300.HK）", 422);
  }
  const isVisible = state.visibleInstrumentIds.includes(match.id);
  const isDeleted = state.deletedInstrumentIds.includes(match.id);
  if (isVisible && !isDeleted) {
    if (state.archived[String(match.id)]) {
      throwError(`${match.name} 已归档，请在标的库中恢复`, 409);
    }
    throwError(`${match.name} 已存在，无需重复添加`, 409);
  }
  if (!addableInstrumentIds().includes(match.id)) {
    throwError("静态演示仅支持添加“美的集团”", 422);
  }

  state.visibleInstrumentIds.push(match.id);
  state.deletedInstrumentIds = state.deletedInstrumentIds.filter(
    (id) => id !== match.id,
  );
  delete state.archived[String(match.id)];

  const dataJob = createJob({
    job_type: "instrument_data_refresh",
    scope: `instrument:${match.id}`,
    details: {
      instrument: match.name,
      data_only: true,
    },
  });
  const valuationJob = createJob({
    job_type: "valuation_refresh",
    scope: `instrument:${match.id}`,
    details: {
      instrument: match.name,
      data_policy: "stored_snapshot",
      valuation_kind: "initial",
      prior_report_count: match.report_count,
    },
  });
  saveDemoState();
  scheduleDataRefresh(dataJob.id, match.id);
  scheduleValuationJob(valuationJob.id, match.id);
  const listing =
    match.listings.find((item) => item.market === "A") ?? match.listings[0];
  return {
    instrument_id: match.id,
    job_id: dataJob.id,
    valuation_job_id: valuationJob.id,
    name: match.name,
    market: listing?.market ?? "A",
    code: listing?.code ?? "",
    currency: listing?.currency ?? "CNY",
    asset_type: match.asset_type,
    status: dataJob.status,
  };
}

export async function fetchInstruments(): Promise<InstrumentList> {
  const state = getDemoState();
  const visible = new Set(state.visibleInstrumentIds);
  const deleted = new Set(state.deletedInstrumentIds);
  return {
    items: instrumentCatalog()
      .filter((item) => visible.has(item.id) && !deleted.has(item.id))
      .map((item) => {
        const archived = state.archived[String(item.id)];
        return {
          ...clone(item),
          archived_at: archived?.archived_at ?? null,
          archive_reason: archived?.archive_reason ?? "",
        };
      }),
  };
}

export async function archiveInstrument(
  instrumentId: number,
): Promise<InstrumentLifecycleResult> {
  const state = getDemoState();
  const instrument = requireVisibleInstrument(instrumentId);
  const archivedAt = state.archived[String(instrumentId)]?.archived_at ?? nowIso();
  state.archived[String(instrumentId)] = {
    archived_at: archivedAt,
    archive_reason: "静态演示：移出榜单",
  };
  saveDemoState();
  return {
    instrument_id: instrumentId,
    name: instrument.name,
    status: "archived",
    archived_at: archivedAt,
    archive_reason: "静态演示：移出榜单",
  };
}

export async function restoreInstrument(
  instrumentId: number,
): Promise<InstrumentLifecycleResult> {
  const state = getDemoState();
  const instrument = requireVisibleInstrument(instrumentId);
  delete state.archived[String(instrumentId)];
  saveDemoState();
  return {
    instrument_id: instrumentId,
    name: instrument.name,
    status: "active",
    archived_at: null,
    archive_reason: "",
  };
}

export async function purgeInstrument(
  instrument: Pick<Instrument, "id" | "name">,
): Promise<InstrumentPurgeResult> {
  const state = getDemoState();
  const catalogItem = requireVisibleInstrument(instrument.id);
  if (instrument.name !== catalogItem.name) {
    throwError("确认名称不匹配", 409);
  }
  const deletedJobs = state.jobs.filter(
    (job) => job.scope === `instrument:${instrument.id}`,
  ).length;
  state.jobs = state.jobs.filter(
    (job) => job.scope !== `instrument:${instrument.id}`,
  );
  state.visibleInstrumentIds = state.visibleInstrumentIds.filter(
    (id) => id !== instrument.id,
  );
  delete state.archived[String(instrument.id)];
  if (!state.deletedInstrumentIds.includes(instrument.id)) {
    state.deletedInstrumentIds.push(instrument.id);
  }
  saveDemoState();
  return {
    instrument_id: instrument.id,
    name: catalogItem.name,
    deleted_listings: catalogItem.listings.length,
    deleted_reports: catalogItem.report_count,
    deleted_jobs: deletedJobs,
  };
}

export async function fetchAskAiConversations(
  instrumentId: number,
): Promise<AskAiConversation[]> {
  const state = getDemoState();
  return clone(
    (state.conversations[String(instrumentId)] ?? [])
      .filter((item) => item.status === "active")
      .sort((left, right) => right.updated_at.localeCompare(left.updated_at)),
  );
}

export async function createAskAiConversation(
  instrumentId: number,
  valuationRunId: string,
  title?: string,
): Promise<AskAiConversation> {
  const state = getDemoState();
  const instrument = instrumentCatalog().find((item) => item.id === instrumentId);
  const now = nowIso();
  state.counters.conversation += 1;
  const conversation: AskAiConversation = {
    id: state.counters.conversation,
    instrument_id: instrumentId,
    title: (title || `${instrument?.name ?? "标的"} · 估值解释`).slice(0, 120),
    latest_run_id: valuationRunId,
    latest_published_run_id: valuationRunId,
    version_outdated: false,
    status: "active",
    created_at: now,
    updated_at: now,
  };
  const key = String(instrumentId);
  state.conversations[key] = [
    ...(state.conversations[key] ?? []),
    conversation,
  ];
  saveDemoState();
  return clone(conversation);
}

export async function fetchAskAiConversation(
  instrumentId: number,
  conversationId: number,
): Promise<AskAiConversationDetail> {
  return conversationDetail(instrumentId, conversationId);
}

export async function sendAskAiMessage(
  instrumentId: number,
  conversationId: number,
  payload: {
    question: string;
    valuation_run_id: string;
    selected_refs: string[];
    retry_from_message_id?: number | null;
    deep_thinking?: boolean;
    web_search?: boolean;
    mode_hint?: string;
  },
): Promise<AskAiConversationDetail> {
  const started = Date.now();
  const answer = addDemoExchange(instrumentId, conversationId, payload, started);
  return answer;
}

export async function streamAskAiMessage(
  instrumentId: number,
  conversationId: number,
  payload: {
    question: string;
    valuation_run_id: string;
    selected_refs: string[];
    retry_from_message_id?: number | null;
    deep_thinking?: boolean;
    web_search?: boolean;
    mode_hint?: string;
  },
  handlers: {
    onStatus?: (message: string) => void;
    onDelta?: (text: string) => void;
    onBlock?: (block: Record<string, unknown>) => void;
    onDone?: (detail: AskAiConversationDetail) => void;
  },
): Promise<void> {
  handlers.onStatus?.("正在检索静态演示上下文…");
  await sleep(260);
  const valuation = valuationForInstrument(instrumentId);
  const run = valuation?.valuation_run_id
    ? getDemoData().runs[valuation.valuation_run_id] ?? null
    : null;
  const answer = buildDemoAnswer(payload.question, valuation, run);
  handlers.onStatus?.("正在生成演示回答…");
  const chunks = answer.match(/[\s\S]{1,42}/g) ?? [answer];
  for (const chunk of chunks) {
    await sleep(18);
    handlers.onDelta?.(chunk);
  }
  await sleep(80);
  const detail = addDemoExchange(
    instrumentId,
    conversationId,
    payload,
    Date.now(),
    answer,
  );
  const message = detail.messages.at(-1);
  if (message) {
    handlers.onBlock?.(message.content_blocks[0] ?? {});
  }
  handlers.onDone?.(detail);
}

export async function deleteAskAiConversation(
  instrumentId: number,
  conversationId: number,
): Promise<AskAiConversation> {
  const state = getDemoState();
  const key = String(instrumentId);
  const conversation = (state.conversations[key] ?? []).find(
    (item) => item.id === conversationId,
  );
  if (!conversation) throwError("对话不存在", 404);
  conversation.status = "deleted";
  conversation.updated_at = nowIso();
  saveDemoState();
  return clone(conversation);
}

function addDemoExchange(
  instrumentId: number,
  conversationId: number,
  payload: {
    question: string;
    valuation_run_id: string;
    retry_from_message_id?: number | null;
    deep_thinking?: boolean;
    web_search?: boolean;
  },
  startedAt: number,
  preparedAnswer?: string,
): AskAiConversationDetail {
  const state = getDemoState();
  const key = String(instrumentId);
  const conversation = (state.conversations[key] ?? []).find(
    (item) => item.id === conversationId && item.status === "active",
  );
  if (!conversation) throwError("对话不存在", 404);
  const messageKey = `${instrumentId}:${conversationId}`;
  let messages = state.messages[messageKey] ?? [];
  if (payload.retry_from_message_id) {
    messages = messages.filter(
      (item) => item.id < (payload.retry_from_message_id ?? 0),
    );
  }
  const now = nowIso();
  state.counters.message += 1;
  const userMessage: AskAiMessage = demoMessage({
    id: state.counters.message,
    role: "user",
    text: payload.question,
    runId: payload.valuation_run_id,
    createdAt: now,
  });
  messages.push(userMessage);

  const valuation = valuationForInstrument(instrumentId);
  const run = valuation?.valuation_run_id
    ? getDemoData().runs[valuation.valuation_run_id] ?? null
    : null;
  const answer =
    preparedAnswer ?? buildDemoAnswer(payload.question, valuation, run);
  const duration = Math.max(180, Date.now() - startedAt);
  state.counters.message += 1;
  const assistantMessage: AskAiMessage = {
    ...demoMessage({
      id: state.counters.message,
      role: "assistant",
      text: answer,
      runId: payload.valuation_run_id,
      createdAt: nowIso(),
    }),
    grounding_status: "partially_grounded",
    input_tokens:
      payload.deep_thinking ? 2_480 : payload.web_search ? 1_960 : 1_180,
    output_tokens: Math.max(180, Math.round(answer.length * 1.4)),
    first_token_ms: payload.deep_thinking ? 420 : 180,
    stream_duration_ms: duration,
  };
  messages.push(assistantMessage);
  state.messages[messageKey] = messages;
  conversation.updated_at = nowIso();
  saveDemoState();
  return {
    conversation: clone(conversation),
    messages: clone(messages),
  };
}

function conversationDetail(
  instrumentId: number,
  conversationId: number,
): AskAiConversationDetail {
  const state = getDemoState();
  const conversation = (state.conversations[String(instrumentId)] ?? []).find(
    (item) => item.id === conversationId && item.status === "active",
  );
  if (!conversation) throwError("对话不存在", 404);
  return {
    conversation: clone(conversation),
    messages: clone(
      state.messages[`${instrumentId}:${conversationId}`] ?? [],
    ),
  };
}

function demoMessage(options: {
  id: number;
  role: "user" | "assistant";
  text: string;
  runId: string;
  createdAt: string;
}): AskAiMessage {
  return {
    id: options.id,
    role: options.role,
    content_blocks: [{ type: "paragraph", text: options.text }],
    valuation_run_id: options.runId,
    selected_ref: "",
    explanation_modes: [],
    grounding_status: options.role === "assistant" ? "fully_grounded" : "",
    skill_name: "static_demo",
    skill_version: "1.0.0",
    context_manifest_path: "",
    context_manifest_sha256: "",
    prompt_sha256: "",
    explanation_sha256: "",
    model_name: options.role === "assistant" ? "deepseek-demo" : "",
    model_version: options.role === "assistant" ? "static" : "",
    input_tokens: 0,
    output_tokens: 0,
    first_token_ms: null,
    stream_duration_ms: null,
    status: "completed",
    error_code: null,
    created_at: options.createdAt,
  };
}

function createJob(options: {
  job_type: string;
  scope: string;
  details: Record<string, unknown>;
}): Job {
  const state = getDemoState();
  state.counters.job += 1;
  const now = nowIso();
  const job: Job = {
    id: state.counters.job,
    job_type: options.job_type,
    trigger: "manual",
    scope: options.scope,
    status: "queued",
    phase: "queued",
    scheduled_for: now,
    started_at: null,
    finished_at: null,
    error: "",
    error_code: null,
    error_json: null,
    valuation_run_id: null,
    details: {
      ...options.details,
      debug_events: [
        {
          at: now,
          phase: "queued",
          message: "静态演示：任务已加入本地队列",
        },
      ],
    },
    created_at: now,
  };
  state.jobs.push(job);
  saveDemoState();
  return job;
}

function scheduleMarketRefresh(jobId: number): void {
  scheduleJob(jobId, [
    {
      delay: 600,
      run: (job) => {
        if (job.status !== "queued") return;
        job.status = "running";
        job.phase = "fetching";
        job.started_at = nowIso();
        appendEvent(job, "fetching", "静态演示：正在刷新示例行情");
      },
    },
    {
      delay: 3200,
      run: (job) => {
        if (job.status !== "running") return;
        job.status = "succeeded";
        job.phase = "completed";
        job.finished_at = nowIso();
        job.details = {
          ...job.details,
          listings: 10,
          quotes_fetched: 10,
          quotes_saved: 6,
          quotes_unchanged: 4,
          macro_observations: 4,
          ranking_runs: 3,
          execution_seconds: 3.2,
        };
        appendEvent(job, "completed", "静态演示：行情刷新与排名重算完成");
      },
    },
  ]);
}

function scheduleDataRefresh(jobId: number, instrumentId: number): void {
  const instrument = instrumentCatalog().find(
    (item) => item.id === instrumentId,
  );
  scheduleJob(jobId, [
    {
      delay: 550,
      run: (job) => {
        if (job.status !== "queued") return;
        job.status = "running";
        job.phase = "fetching";
        job.started_at = nowIso();
        appendEvent(job, "fetching", "静态演示：开始读取示例资料");
      },
    },
    {
      delay: 1900,
      run: (job) => {
        if (job.status !== "running") return;
        job.phase = "loading_evidence";
        appendEvent(job, "loading_evidence", "静态演示：整理财务、业务和宏观证据");
      },
    },
    {
      delay: 4200,
      run: (job) => {
        if (job.status !== "running") return;
        job.status = "succeeded";
        job.phase = "completed";
        job.finished_at = nowIso();
        job.details = {
          ...job.details,
          listings: instrument?.listings.length ?? 1,
          quotes_fetched: 1,
          quotes_saved: 1,
          quotes_unchanged: 0,
          macro_observations: 4,
          ranking_runs: 0,
          execution_seconds: 4.2,
        };
        appendEvent(job, "completed", "静态演示：资料更新完成");
      },
    },
  ]);
}

function scheduleValuationJob(jobId: number, instrumentId: number): void {
  const valuation = valuationForInstrument(instrumentId);
  if (!valuation) {
    scheduleJob(jobId, [
      {
        delay: 600,
        run: (job) => {
          if (job.status !== "queued") return;
          job.status = "running";
          job.phase = "loading_evidence";
          job.started_at = nowIso();
          appendEvent(job, "loading_evidence", "静态演示：读取示例证据");
        },
      },
      {
        delay: 3200,
        run: (job) => {
          if (job.status !== "running") return;
          job.status = "succeeded";
          job.phase = "completed";
          job.finished_at = nowIso();
          job.details = {
            ...job.details,
            execution_seconds: 3.2,
            message: "静态演示：复算完成，未改变已有示例报告",
          };
          appendEvent(
            job,
            "completed",
            "静态演示：未找到完整示例报告，保持原排名不变",
          );
        },
      },
    ]);
    return;
  }
  scheduleJob(jobId, [
    {
      delay: 550,
      run: (job) => {
        if (job.status !== "queued") return;
        job.status = "running";
        job.phase = "loading_evidence";
        job.started_at = nowIso();
        appendEvent(job, "loading_evidence", "静态演示：读取冻结证据");
      },
    },
    {
      delay: 1800,
      run: (job) => {
        if (job.status !== "running") return;
        job.phase = "building_packet";
        appendEvent(job, "building_packet", "静态演示：构建估值输入包");
      },
    },
    {
      delay: 3300,
      run: (job) => {
        if (job.status !== "running") return;
        job.phase = "judgment";
        appendEvent(job, "judgment", "静态演示：复用已校验的判断与假设");
      },
    },
    {
      delay: 5000,
      run: (job) => {
        if (job.status !== "running") return;
        job.phase = "calculating";
        appendEvent(job, "calculating", "静态演示：确定性模型计算完成");
      },
    },
    {
      delay: 6400,
      run: (job) => {
        if (job.status !== "running") return;
        job.phase = "validating";
        appendEvent(job, "validating", "静态演示：数据卡与来源校验通过");
      },
    },
    {
      delay: 7500,
      run: (job) => {
        if (job.status !== "running") return;
        job.status = "succeeded";
        job.phase = "published";
        job.finished_at = nowIso();
        job.valuation_run_id = valuation.valuation_run_id;
        job.details = {
          ...job.details,
          execution_seconds: 7.5,
          published: true,
          ranking_modified: true,
          report_id: valuation.report_id,
        };
        appendEvent(job, "published", "静态演示：报告已发布并更新排名");
      },
    },
  ]);
}

function scheduleJob(
  jobId: number,
  steps: Array<{ delay: number; run: (job: Job) => void }>,
): void {
  let elapsed = 0;
  for (const step of steps) {
    elapsed += step.delay;
    window.setTimeout(() => {
      const job = getDemoState().jobs.find((item) => item.id === jobId);
      if (!job) return;
      step.run(job);
      saveDemoState();
    }, elapsed);
  }
}

function appendEvent(job: Job, phase: string, message: string): void {
  const current = Array.isArray(job.details.debug_events)
    ? (job.details.debug_events as Record<string, unknown>[])
    : [];
  job.details = {
    ...job.details,
    debug_events: [
      ...current,
      { at: nowIso(), phase, message },
    ],
  };
}

function jobEvents(job: Job): JobDebugEvent[] {
  const raw = job.details.debug_events;
  if (!Array.isArray(raw)) {
    return [
      {
        at: job.created_at,
        phase: job.phase,
        message: "静态演示任务",
      },
    ];
  }
  return raw
    .filter((item): item is Record<string, unknown> => Boolean(item && typeof item === "object"))
    .map((item) => ({
      at: String(item.at ?? job.created_at),
      phase: String(item.phase ?? job.phase),
      message: String(item.message ?? ""),
    }));
}

function demoAiRun(job: Job): AiRunDebug {
  const rawUsage = job.details.token_usage;
  const usage =
    rawUsage && typeof rawUsage === "object"
      ? (rawUsage as Partial<TokenUsage>)
      : {};
  const tokenUsage: TokenUsage = {
    input_tokens: asNumber(usage.input_tokens, 11_979) ?? 11_979,
    cached_input_tokens:
      asNumber(usage.cached_input_tokens, 5_632) ?? 5_632,
    output_tokens: asNumber(usage.output_tokens, 15_763) ?? 15_763,
    reasoning_output_tokens:
      asNumber(usage.reasoning_output_tokens, 11_943) ?? 11_943,
  };
  const costEstimate: AiCostEstimate = {
    model: "deepseek-flash",
    period: "off_peak",
    period_label: "低谷时段",
    amount_usd: 0.02,
    amount_cny: 0.14,
    usd_cny_rate: 7.1,
    fx_source: "static_demo",
    cache_hit_input_usd_per_million: 0.07,
    cache_miss_input_usd_per_million: 0.14,
    output_usd_per_million: 0.56,
  };
  return {
    id: job.id,
    status: "completed",
    model: "deepseek-flash",
    cli_version: "deepseek-api-static_demo",
    exit_code: 0,
    prompt_path: "",
    output_path: "",
    stderr: "",
    metadata: {
      provider: "deepseek",
      endpoint: "chat/completions",
      mode: "static_demo",
    },
    started_at: job.started_at ?? job.created_at,
    finished_at: job.finished_at,
    token_usage: tokenUsage,
    cost_estimate: costEstimate,
  };
}

function currentAction(job: Job): string {
  if (job.status === "queued") return "等待静态演示 worker 执行";
  if (job.status === "blocked") return "本次估值受阻，未发布新结果";
  if (job.status === "failed") return "本次任务执行失败";
  if (job.status === "succeeded") {
    return job.job_type === "valuation_refresh"
      ? "报告已通过校验并发布"
      : "任务已成功完成";
  }
  const labels: Record<string, string> = {
    fetching: "正在读取静态示例数据",
    loading_evidence: "正在整理证据",
    building_packet: "正在构建冻结估值包",
    judgment: "正在校验 AI 判断与假设",
    calculating: "正在运行确定性模型",
    validating: "正在校验数据卡与发布包",
  };
  return labels[job.phase] ?? "正在执行静态演示任务";
}

function valuationForInstrument(
  instrumentId: number,
): ValuationDetail | null {
  return (
    Object.values(getDemoData().valuations).find(
      (item) => item.instrument_id === instrumentId,
    ) ?? null
  );
}

function primaryModelId(
  valuation: ValuationDetail,
  run: ValuationRunDetail | null,
): string {
  const preferred = [
    "pb_roe",
    "gordon_reverse",
    "peg",
    "normalized_earnings_pe",
    "pev_sensitivity",
  ];
  const fromRun = run?.formula_cards
    .map((item) => item.model_id)
    .find((modelId) => preferred.includes(modelId));
  if (fromRun) return fromRun;
  if (valuation.path === "cyclical") return "normalized_earnings_pe";
  if (valuation.path === "financial") return "pb_roe";
  return "gordon_reverse";
}

function fallbackAssumptionValue(
  key: AssumptionKey,
  valuation: ValuationDetail,
): number | null {
  const expected = valuation.expected_return;
  const fallback: Partial<Record<AssumptionKey, number | null>> = {
    long_term_growth: valuation.path === "cyclical" ? 3 : 4,
    required_return_a:
      valuation.path === "financial" && valuation.industry.includes("银行")
        ? 11.5
        : 9,
    expected_dividend: asNumber(expected.dividend, 0),
    expected_growth: asNumber(expected.growth, 0),
    expected_fx: asNumber(expected.fx, 0),
    expected_valuation: asNumber(expected.valuation, 0),
    stress_price:
      valuation.price
      * (1 + (asNumber(valuation.downside.max_drawdown_pct, -20) ?? -20) / 100),
  };
  return fallback[key] ?? null;
}

function simulationBaseline(
  valuation: ValuationDetail,
): AssumptionSimulation["baseline"] {
  const expected = valuation.expected_return;
  const components = {
    dividend: asNumber(expected.dividend, 0) ?? 0,
    growth: asNumber(expected.growth, 0) ?? 0,
    valuation: asNumber(expected.valuation, 0) ?? 0,
    fx: asNumber(expected.fx, 0) ?? 0,
  };
  return {
    price: valuation.price,
    fair_low: valuation.fair_low,
    fair_mid: valuation.fair_mid,
    fair_high: valuation.fair_high,
    safety_margin_pct: valuation.safety_margin_pct ?? 0,
    expected_return: {
      ...components,
      total: components.dividend + components.growth + components.valuation + components.fx,
    },
    downside: { ...valuation.downside },
    verdict: verdictForLabel(valuation.conclusion.verdict),
  };
}

function simulationFactor(
  modelId: string,
  controls: AssumptionControl[],
  effective: (key: AssumptionKey) => number,
): number {
  const control = (key: AssumptionKey) =>
    controls.find((item) => item.key === key);
  if (modelId === "pev_sensitivity" && control("pev_mid")) {
    const base = control("pev_mid")?.value ?? 1;
    return clamp(effective("pev_mid") / Math.max(base, 0.1), 0.45, 2);
  }
  if (modelId === "normalized_earnings_pe" && control("fair_pe_mid")) {
    const base = control("fair_pe_mid")?.value ?? 10;
    return clamp(effective("fair_pe_mid") / Math.max(base, 0.1), 0.45, 2);
  }
  const baseGrowth = control("long_term_growth")?.value ?? 4;
  const baseRequired = control("required_return_a")?.value ?? 9;
  const nextGrowth = effective("long_term_growth");
  const nextRequired = effective("required_return_a");
  if (nextRequired <= nextGrowth + 0.05) {
    throwError("必要回报率必须高于长期增长，请调整参数后再试");
  }
  let factor = clamp(
    (baseRequired - baseGrowth) / Math.max(nextRequired - nextGrowth, 0.1),
    0.55,
    1.8,
  );
  if (control("normalized_roe")) {
    const baseRoe = control("normalized_roe")?.value ?? 15;
    factor *= clamp(effective("normalized_roe") / Math.max(baseRoe, 1), 0.7, 1.3);
  }
  return factor;
}

function verdictForMargin(value: number | null): {
  code: string;
  label: string;
} {
  if (value === null) return { code: "watch", label: "观察" };
  if (value >= 30) return { code: "accumulate", label: "分批买入" };
  if (value >= 10) return { code: "watch", label: "关注等待" };
  if (value >= 0) return { code: "watch", label: "观察" };
  return { code: "avoid", label: "回避追高" };
}

function verdictForLabel(label: string): { code: string; label: string } {
  if (label.includes("买入")) return { code: "accumulate", label };
  if (label.includes("回避")) return { code: "avoid", label };
  return { code: "watch", label };
}

function cleanAssumptionReason(value: string): string {
  return value.replace(/（证据：.*?）/g, "").trim();
}

function requireActiveInstrument(instrumentId: number): Instrument {
  const instrument = instrumentCatalog().find((item) => item.id === instrumentId);
  if (!instrument || !activeInstrumentIds().includes(instrumentId)) {
    throwError("标的未在静态演示榜单中启用", 404);
  }
  return instrument;
}

function requireVisibleInstrument(instrumentId: number): Instrument {
  const state = getDemoState();
  const instrument = instrumentCatalog().find((item) => item.id === instrumentId);
  if (
    !instrument
    || !state.visibleInstrumentIds.includes(instrumentId)
    || state.deletedInstrumentIds.includes(instrumentId)
  ) {
    throwError("标的不存在", 404);
  }
  return instrument;
}

function scopeInstrumentId(scope: string): number | null {
  const match = /^instrument:(\d+)$/.exec(scope);
  return match ? Number(match[1]) : null;
}

function normalizeProfile(profile: string): ProfileCode {
  return ["conservative", "balanced", "aggressive"].includes(profile)
    ? (profile as ProfileCode)
    : "balanced";
}

function asNumber(value: unknown, fallback: number | null): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function clamp(value: number, minimum: number, maximum: number): number {
  return Math.min(maximum, Math.max(minimum, value));
}

function hashString(value: string): string {
  let hash = 2166136261;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return (hash >>> 0).toString(16).padStart(8, "0");
}

function sleep(milliseconds: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, milliseconds));
}

function throwError(message: string, status = 400): never {
  const error = new Error(message) as Error & { status?: number };
  error.status = status;
  throw error;
}
