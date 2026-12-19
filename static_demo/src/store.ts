import type {
  AskAiConversation,
  AskAiMessage,
  DeepSeekSettings,
  Instrument,
  InstrumentList,
  Job,
  ProfileCode,
  RankingResponse,
  Schedule,
  ValuationDetail,
  ValuationRunDetail,
} from "@/api/types";

export interface DemoData {
  rankings: Record<ProfileCode, RankingResponse>;
  valuations: Record<string, ValuationDetail>;
  runs: Record<string, ValuationRunDetail>;
  instruments: InstrumentList;
}

export interface DemoState {
  version: 1;
  visibleInstrumentIds: number[];
  archived: Record<string, { archived_at: string; archive_reason: string }>;
  deletedInstrumentIds: number[];
  schedule: Schedule;
  deepSeekSettings: DeepSeekSettings;
  jobs: Job[];
  conversations: Record<string, AskAiConversation[]>;
  messages: Record<string, AskAiMessage[]>;
  counters: {
    job: number;
    conversation: number;
    message: number;
  };
}

export const DEMO_STORAGE_KEY = "valuation-radar-static_demo-v1";

let loadedData: DemoData | null = null;
let state: DemoState | null = null;

export function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

export function nowIso(): string {
  return new Date().toISOString();
}

export function getDemoData(): DemoData {
  if (!loadedData) {
    throw new Error("静态演示数据尚未加载");
  }
  return loadedData;
}

export function getDemoState(): DemoState {
  if (!state) {
    throw new Error("静态演示状态尚未初始化");
  }
  return state;
}

export function addableInstrumentIds(): number[] {
  const data = getDemoData();
  return data.instruments.items
    .filter((item) => item.name === "美的集团")
    .map((item) => item.id);
}

export async function initializeDemoData(): Promise<void> {
  if (loadedData && state) return;
  const [rankings, valuations, runs, instruments] = await Promise.all([
    readDemoJson<Record<ProfileCode, RankingResponse>>("rankings.json"),
    readDemoJson<Record<string, ValuationDetail>>("valuations.json"),
    readDemoJson<Record<string, ValuationRunDetail>>("runs.json"),
    readDemoJson<InstrumentList>("instruments.json"),
  ]);
  loadedData = { rankings, valuations, runs, instruments };
  state = restoreState(loadedData);
}

function readDemoJson<T>(name: string): Promise<T> {
  const url = new URL(`data/${name}`, document.baseURI);
  return fetch(url, { cache: "no-cache" }).then(async (response) => {
    if (!response.ok) {
      throw new Error(`加载静态演示数据失败：${response.status}`);
    }
    return (await response.json()) as T;
  });
}

function restoreState(data: DemoData): DemoState {
  const fresh = initialState(data);
  try {
    const raw = localStorage.getItem(DEMO_STORAGE_KEY);
    if (!raw) return fresh;
    const persisted = JSON.parse(raw) as Partial<DemoState>;
    if (persisted.version !== 1) return fresh;
    const merged: DemoState = {
      ...fresh,
      ...persisted,
      counters: { ...fresh.counters, ...(persisted.counters ?? {}) },
      archived: persisted.archived ?? fresh.archived,
      deletedInstrumentIds:
        persisted.deletedInstrumentIds ?? fresh.deletedInstrumentIds,
      visibleInstrumentIds:
        persisted.visibleInstrumentIds ?? fresh.visibleInstrumentIds,
      schedule: { ...fresh.schedule, ...(persisted.schedule ?? {}) },
      deepSeekSettings: {
        ...fresh.deepSeekSettings,
        ...(persisted.deepSeekSettings ?? {}),
      },
      jobs: (persisted.jobs ?? fresh.jobs).map(normalizePersistedJob),
      conversations: persisted.conversations ?? fresh.conversations,
      messages: persisted.messages ?? fresh.messages,
    };
    state = merged;
    saveDemoState();
    return merged;
  } catch {
    return fresh;
  }
}

function normalizePersistedJob(job: Job): Job {
  if (!["queued", "running", "cancelling"].includes(job.status)) {
    return job;
  }
  return {
    ...job,
    status: "succeeded",
    phase: job.job_type === "valuation_refresh" ? "published" : "completed",
    finished_at: job.finished_at ?? nowIso(),
  };
}

export function saveDemoState(): void {
  if (!state) return;
  try {
    localStorage.setItem(DEMO_STORAGE_KEY, JSON.stringify(state));
  } catch {
    // The demo still works in memory when storage is unavailable.
  }
}

export function resetStaticDemo(): void {
  try {
    localStorage.removeItem(DEMO_STORAGE_KEY);
  } finally {
    window.location.reload();
  }
}

function initialState(data: DemoData): DemoState {
  const addable = new Set(
    data.instruments.items
      .filter((item) => item.name === "美的集团")
      .map((item) => item.id),
  );
  const visibleInstrumentIds = data.instruments.items
    .map((item) => item.id)
    .filter((id) => !addable.has(id));
  const maotai = Object.values(data.valuations).find(
    (item) => item.name === "贵州茅台",
  );
  const blocked = data.instruments.items.find(
    (item) => item.name === "新澳股份",
  );
  const valuationRunId = maotai?.valuation_run_id ?? null;
  const instrumentId = maotai?.instrument_id ?? 13;
  const createdAt = "2026-12-19T08:00:00.000Z";
  const finishedAt = "2026-12-19T08:09:31.000Z";
  const jobs: Job[] = [
    {
      id: 9001,
      job_type: "valuation_refresh",
      trigger: "manual",
      scope: `instrument:${instrumentId}`,
      status: "succeeded",
      phase: "published",
      scheduled_for: createdAt,
      started_at: "2026-12-19T08:07:59.000Z",
      finished_at: finishedAt,
      error: "",
      error_code: null,
      error_json: null,
      valuation_run_id: valuationRunId,
      details: {
        instrument: maotai?.name ?? "贵州茅台",
        data_policy: "refresh_evidence",
        valuation_kind: "initial",
        prior_report_count: 0,
        execution_seconds: 91.36,
        published: true,
        ranking_modified: true,
        token_usage: {
          input_tokens: 11_979,
          cached_input_tokens: 5_632,
          output_tokens: 15_763,
          reasoning_output_tokens: 11_943,
        },
        debug_events: [
          {
            at: "2026-12-19T08:07:59.000Z",
            phase: "loading_evidence",
            message: "读取演示估值证据与市场数据",
          },
          {
            at: "2026-12-19T08:08:33.000Z",
            phase: "judgment",
            message: "DeepSeek 演示判断完成，等待本地校验",
          },
          {
            at: "2026-12-19T08:09:30.000Z",
            phase: "calculating",
            message: "确定性模型计算完成，正在组装数据卡",
          },
          {
            at: finishedAt,
            phase: "published",
            message: "静态演示：报告已通过校验并发布",
          },
        ],
      },
      created_at: createdAt,
    },
    {
      id: 9002,
      job_type: "instrument_data_refresh",
      trigger: "manual",
      scope: `instrument:${instrumentId}`,
      status: "succeeded",
      phase: "completed",
      scheduled_for: "2026-12-19T07:58:53.000Z",
      started_at: "2026-12-19T07:58:54.000Z",
      finished_at: "2026-12-19T07:59:28.000Z",
      error: "",
      error_code: null,
      error_json: null,
      valuation_run_id: null,
      details: {
        instrument: maotai?.name ?? "贵州茅台",
        data_only: true,
        listings: 1,
        quotes_fetched: 1,
        quotes_saved: 1,
        quotes_unchanged: 0,
        macro_observations: 4,
        ranking_runs: 0,
        execution_seconds: 34.21,
        debug_events: [
          {
            at: "2026-12-19T07:58:54.000Z",
            phase: "fetching",
            message: "静态演示：开始读取示例行情与财务资料",
          },
          {
            at: "2026-12-19T07:59:04.000Z",
            phase: "loading_evidence",
            message: "静态演示：财务、业务与宏观证据已准备",
          },
          {
            at: "2026-12-19T07:59:28.000Z",
            phase: "completed",
            message: "静态演示：资料更新完成",
          },
        ],
      },
      created_at: "2026-12-19T07:58:53.000Z",
    },
    {
      id: 9003,
      job_type: "valuation_refresh",
      trigger: "manual",
      scope: `instrument:${blocked?.id ?? 7}`,
      status: "blocked",
      phase: "blocked",
      scheduled_for: "2026-12-18T08:00:00.000Z",
      started_at: "2026-12-18T08:00:01.000Z",
      finished_at: "2026-12-18T08:00:14.000Z",
      error: "质量门槛未通过，本次估值未发布",
      error_code: "quality_gate_failed",
      error_json: null,
      valuation_run_id: null,
      details: {
        instrument: blocked?.name ?? "新澳股份",
        data_policy: "stored_snapshot",
        valuation_kind: "revaluation",
        prior_report_count: 3,
        execution_seconds: 12.4,
        errors: ["静态演示：质量维度低于排名门槛，因此不发布新报告"],
        debug_events: [
          {
            at: "2026-12-18T08:00:01.000Z",
            phase: "loading_evidence",
            message: "静态演示：读取冻结证据",
          },
          {
            at: "2026-12-18T08:00:08.000Z",
            phase: "calculating",
            message: "静态演示：确定性质量评分未达到门槛",
          },
          {
            at: "2026-12-18T08:00:14.000Z",
            phase: "blocked",
            message: "任务受阻：本次结果未进入排名",
          },
        ],
      },
      created_at: "2026-12-18T08:00:00.000Z",
    },
  ];
  return {
    version: 1,
    visibleInstrumentIds,
    archived: {},
    deletedInstrumentIds: [],
    schedule: {
      enabled: true,
      frequency: "trading_daily",
      run_time: "18:30",
      timezone: "Asia/Shanghai",
      calendar_mode: "CN",
      scope: "all",
      revaluation_mode: "weekly_event",
      stale_after_days: 7,
      next_run_at: "2026-12-21T10:30:00.000Z",
      updated_at: "2026-12-19T08:00:00.000Z",
    },
    deepSeekSettings: {
      provider: "deepseek",
      base_url: "https://api.deepseek.com",
      model: "deepseek-flash",
      judgment_model: "deepseek-flash",
      configured: true,
      token_hint: "••••demo",
      managed_by: "panel",
      updated_at: "2026-12-19T08:00:00.000Z",
    },
    jobs,
    conversations: {},
    messages: {},
    counters: {
      job: 9010,
      conversation: 100,
      message: 1000,
    },
  };
}

export function instrumentCatalog(): Instrument[] {
  return getDemoData().instruments.items;
}

export function activeInstrumentIds(): number[] {
  const current = getDemoState();
  const deleted = new Set(current.deletedInstrumentIds);
  return current.visibleInstrumentIds.filter(
    (id) => !deleted.has(id) && !current.archived[String(id)],
  );
}
