import type {
  AskAiConversation,
  AskAiConversationDetail,
  AssumptionSimulation,
  ClearJobsResult,
  DeepSeekSettings,
  DeepSeekSettingsPatch,
  DeleteJobResult,
  Job,
  JobDebug,
  JobList,
  Instrument,
  InstrumentCreatePayload,
  InstrumentCreateResult,
  InstrumentLifecycleResult,
  InstrumentList,
  InstrumentPurgeResult,
  RankingFilters,
  RankingResponse,
  Schedule,
  SchedulePatch,
  ValuationDetail,
  ValuationRunDetail,
} from "./types";

const API_BASE = import.meta.env.VITE_API_BASE ?? "";

class ApiError extends Error {
  constructor(
    message: string,
    public readonly status: number,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      Accept: "application/json",
      ...init?.headers,
    },
  });
  if (!response.ok) {
    let message = `请求失败（${response.status}）`;
    try {
      const payload = (await response.json()) as {
        detail?:
          | string
          | { message?: string }
          | Array<{ msg?: string; loc?: unknown[] }>;
      };
      if (typeof payload.detail === "string") {
        message = payload.detail;
      } else if (Array.isArray(payload.detail)) {
        message = payload.detail
          .map((item) => item.msg ?? "")
          .filter(Boolean)
          .join("；") || message;
      } else if (payload.detail?.message) {
        message = payload.detail.message;
      }
    } catch {
      // Keep the status-based fallback when the response is not JSON.
    }
    throw new ApiError(message, response.status);
  }
  return (await response.json()) as T;
}

export async function fetchRanking(filters: RankingFilters): Promise<RankingResponse> {
  const query = new URLSearchParams({ profile: filters.profile });
  if (filters.market) query.set("market", filters.market);
  if (filters.path) query.set("path", filters.path);
  if (filters.industry) query.set("industry", filters.industry);
  return request<RankingResponse>(`/api/v1/rankings?${query.toString()}`);
}

export async function fetchValuation(
  valuationMarketId: number,
  profile: string,
): Promise<ValuationDetail> {
  return request<ValuationDetail>(
    `/api/v1/valuations/${valuationMarketId}?profile=${encodeURIComponent(profile)}`,
  );
}

export async function simulateValuationAssumptions(
  valuationMarketId: number,
  overrides: Record<string, number>,
): Promise<AssumptionSimulation> {
  return request<AssumptionSimulation>(
    `/api/v1/valuations/${valuationMarketId}/simulate`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ overrides }),
    },
  );
}

export async function fetchValuationRun(
  runId: string,
  filters: {
    factId?: string;
    metricId?: string;
    modelId?: string;
  } = {},
): Promise<ValuationRunDetail> {
  const query = new URLSearchParams();
  if (filters.factId) query.set("fact_id", filters.factId);
  if (filters.metricId) query.set("metric_id", filters.metricId);
  if (filters.modelId) query.set("model_id", filters.modelId);
  const suffix = query.size ? `?${query.toString()}` : "";
  return request<ValuationRunDetail>(
    `/api/v1/valuation-runs/${encodeURIComponent(runId)}${suffix}`,
  );
}

export async function fetchAskAiConversations(
  instrumentId: number,
): Promise<AskAiConversation[]> {
  return request<AskAiConversation[]>(
    `/api/v1/instruments/${instrumentId}/ask-ai/conversations`,
  );
}

export async function createAskAiConversation(
  instrumentId: number,
  valuationRunId: string,
  title?: string,
): Promise<AskAiConversation> {
  return request<AskAiConversation>(
    `/api/v1/instruments/${instrumentId}/ask-ai/conversations`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        valuation_run_id: valuationRunId,
        title,
      }),
    },
  );
}

export async function fetchAskAiConversation(
  instrumentId: number,
  conversationId: number,
): Promise<AskAiConversationDetail> {
  return request<AskAiConversationDetail>(
    `/api/v1/instruments/${instrumentId}/ask-ai/conversations/${conversationId}`,
  );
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
  return request<AskAiConversationDetail>(
    `/api/v1/instruments/${instrumentId}/ask-ai/conversations/${conversationId}/messages`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
  );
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
  const response = await fetch(
    `${API_BASE}/api/v1/instruments/${instrumentId}/ask-ai/conversations/${conversationId}/messages/stream`,
    {
      method: "POST",
      headers: {
        Accept: "text/event-stream",
        "Content-Type": "application/json",
      },
      body: JSON.stringify(payload),
    },
  );
  if (!response.ok) {
    throw new ApiError(`请求失败（${response.status}）`, response.status);
  }
  if (!response.body) {
    throw new ApiError("流式响应不可用", 500);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { done, value } = await reader.read();
    buffer += decoder.decode(value, { stream: !done }).replace(/\r\n/g, "\n");
    let boundary = buffer.indexOf("\n\n");
    while (boundary >= 0) {
      const rawEvent = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      const event = rawEvent
        .split("\n")
        .find((line) => line.startsWith("event:"))
        ?.slice(6)
        .trim();
      const data = rawEvent
        .split("\n")
        .filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).trimStart())
        .join("\n");
      if (event && data) {
        const parsed = JSON.parse(data) as Record<string, unknown>;
        if (event === "status") {
          handlers.onStatus?.(String(parsed.message ?? ""));
        } else if (event === "delta") {
          handlers.onDelta?.(String(parsed.text ?? ""));
        } else if (event === "block") {
          handlers.onBlock?.(parsed.block as Record<string, unknown>);
        } else if (event === "done") {
          handlers.onDone?.(parsed as unknown as AskAiConversationDetail);
        } else if (event === "error") {
          throw new ApiError(String(parsed.message ?? "解释失败"), 500);
        }
      }
      boundary = buffer.indexOf("\n\n");
    }
    if (done) break;
  }
}

export async function deleteAskAiConversation(
  instrumentId: number,
  conversationId: number,
): Promise<AskAiConversation> {
  return request<AskAiConversation>(
    `/api/v1/instruments/${instrumentId}/ask-ai/conversations/${conversationId}`,
    { method: "DELETE" },
  );
}

export async function fetchSchedule(): Promise<Schedule> {
  return request<Schedule>("/api/v1/schedule");
}

export async function fetchDeepSeekSettings(): Promise<DeepSeekSettings> {
  return request<DeepSeekSettings>("/api/v1/ai-settings/deepseek");
}

export async function updateDeepSeekSettings(
  payload: DeepSeekSettingsPatch,
): Promise<DeepSeekSettings> {
  return request<DeepSeekSettings>("/api/v1/ai-settings/deepseek", {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function updateSchedule(payload: SchedulePatch): Promise<Schedule> {
  return request<Schedule>("/api/v1/schedule", {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function fetchJobs(): Promise<JobList> {
  return request<JobList>("/api/v1/jobs?limit=20");
}

export async function fetchAllJobs(): Promise<JobList> {
  const pageSize = 20;
  const first = await request<JobList>(`/api/v1/jobs?limit=${pageSize}`);
  const items = [...first.items];
  const total = first.total ?? items.length;
  let offset = items.length;
  while (offset < total) {
    const limit = Math.min(100, total - offset);
    const page = await request<JobList>(
      `/api/v1/jobs?limit=${limit}&offset=${offset}`,
    );
    if (!page.items.length) break;
    items.push(...page.items);
    offset += page.items.length;
  }
  return { ...first, items, total: Math.max(total, items.length), offset: 0 };
}

export async function fetchJobDebug(jobId: number): Promise<JobDebug> {
  return request<JobDebug>(`/api/v1/jobs/${jobId}/debug`);
}

export async function clearJobs(): Promise<ClearJobsResult> {
  return request<ClearJobsResult>("/api/v1/jobs", {
    method: "DELETE",
  });
}

export async function deleteJob(jobId: number): Promise<DeleteJobResult> {
  return request<DeleteJobResult>(`/api/v1/jobs/${jobId}`, {
    method: "DELETE",
  });
}

function idempotencyKey(prefix: string): string {
  if (typeof globalThis.crypto?.randomUUID === "function") {
    return `${prefix}-${globalThis.crypto.randomUUID()}`;
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

export async function createRefreshJob(): Promise<Job> {
  return request<Job>("/api/v1/jobs", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "Idempotency-Key": idempotencyKey("manual"),
    },
    body: JSON.stringify({ job_type: "market_refresh", scope: "all" }),
  });
}

export async function requestRevaluation(instrumentId: number): Promise<Job> {
  return request<Job>(`/api/v1/instruments/${instrumentId}/revaluations`, {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey("revaluation") },
  });
}

export async function requestInstrumentDataRefresh(
  instrumentId: number,
): Promise<Job> {
  return request<Job>(`/api/v1/instruments/${instrumentId}/data-refreshes`, {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey("instrument-data") },
  });
}

export async function resumeJob(jobId: number): Promise<Job> {
  return request<Job>(`/api/v1/jobs/${jobId}/resume`, {
    method: "POST",
  });
}

export async function createInstrument(
  payload: InstrumentCreatePayload,
): Promise<InstrumentCreateResult> {
  return request<InstrumentCreateResult>("/api/v1/instruments", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function fetchInstruments(): Promise<InstrumentList> {
  return request<InstrumentList>("/api/v1/instruments");
}

export async function archiveInstrument(
  instrumentId: number,
): Promise<InstrumentLifecycleResult> {
  return request<InstrumentLifecycleResult>(`/api/v1/instruments/${instrumentId}`, {
    method: "DELETE",
  });
}

export async function restoreInstrument(
  instrumentId: number,
): Promise<InstrumentLifecycleResult> {
  return request<InstrumentLifecycleResult>(
    `/api/v1/instruments/${instrumentId}/restore`,
    { method: "POST" },
  );
}

export async function purgeInstrument(
  instrument: Pick<Instrument, "id" | "name">,
): Promise<InstrumentPurgeResult> {
  const query = new URLSearchParams({ confirmation: instrument.name });
  return request<InstrumentPurgeResult>(
    `/api/v1/instruments/${instrument.id}/purge?${query.toString()}`,
    { method: "DELETE" },
  );
}
