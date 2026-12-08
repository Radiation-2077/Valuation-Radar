<script setup lang="ts">
import { useQuery } from "@tanstack/vue-query";
import {
  NAlert,
  NButton,
  NDescriptions,
  NDescriptionsItem,
  NEmpty,
  NScrollbar,
  NSpin,
  NSpace,
  NTag,
  NText,
  NTimeline,
  NTimelineItem,
  type ScrollbarInst,
} from "naive-ui";
import { computed, nextTick, ref, watch } from "vue";

import { fetchJobDebug } from "@/api/client";
import type { AiCostEstimate, CodexMilestone, TokenUsage } from "@/api/types";
import { formatDateTime } from "@/lib/format";
import ValuationRunEvidence from "@/components/ValuationRunEvidence.vue";

const props = defineProps<{
  jobId: number;
}>();

const debugQuery = useQuery({
  queryKey: ["job-debug", props.jobId],
  queryFn: () => fetchJobDebug(props.jobId),
  refetchInterval: (query) =>
    ["queued", "running"].includes(query.state.data?.job.status ?? "") ? 1_500 : false,
});
const manualRefreshing = ref(false);
const codexEvents = ref<CodexMilestone[]>([]);
const taskScrollbar = ref<ScrollbarInst | null>(null);
const codexScrollbar = ref<ScrollbarInst | null>(null);
const isCodexJob = computed(
  () => debugQuery.data.value?.job.job_type === "valuation_refresh",
);
const marketErrors = computed(() => {
  const errors = debugQuery.data.value?.job.details.errors;
  return Array.isArray(errors)
    ? errors.filter((item): item is string => typeof item === "string")
    : [];
});
const codexEmptyDescription = computed(() => {
  const data = debugQuery.data.value;
  if (!data) return "暂无 Codex milestone";
  if (
    !data.ai_runs.length
    && ["blocked", "failed"].includes(data.job.status)
  ) {
    return "任务在进入 Codex 前已受阻，因此没有生成 milestone";
  }
  if (!data.ai_runs.length) {
    if (["queued", "running"].includes(data.job.status)) {
      return "Codex 尚未启动；若无需重新判断，将复用已有分析";
    }
    return "本次任务复用了已有判断，没有新建 Codex 会话";
  }
  return "暂无 Codex milestone";
});

watch(
  () => props.jobId,
  () => {
    codexEvents.value = [];
  },
  { immediate: true },
);

watch(
  () => debugQuery.data.value?.codex_events ?? [],
  async (incoming) => {
    codexEvents.value = incoming;
    await nextTick();
    codexScrollbar.value?.scrollTo({ top: 999_999 });
  },
  { immediate: true },
);

watch(
  () => debugQuery.data.value?.events.length ?? 0,
  async () => {
    await nextTick();
    taskScrollbar.value?.scrollTo({ top: 999_999 });
  },
  { immediate: true },
);

async function refreshDebug() {
  manualRefreshing.value = true;
  try {
    await debugQuery.refetch();
  } finally {
    manualRefreshing.value = false;
  }
}

function eventType(status: string): "default" | "success" | "error" | "info" | "warning" {
  if (status === "failed" || status === "rejected" || status === "error") return "error";
  if (status === "blocked") return "warning";
  if (status === "cancelled") return "warning";
  if (
    status === "succeeded"
    || status === "completed"
    || status === "published"
  ) return "success";
  if (
    [
      "running",
      "running_step",
      "loading_evidence",
      "building_packet",
      "retrying_data",
      "valuing",
      "judgment",
      "calculating",
      "assembling",
      "validating",
    ].includes(status)
  ) return "info";
  if (status === "success") return "success";
  if (status === "milestone") return "default";
  return "default";
}

function detailMetric(key: string): string {
  const value = debugQuery.data.value?.job.details[key];
  if (key === "latest_quote_at" && typeof value === "string") {
    return formatDateTime(value);
  }
  if (key === "ranking_reused" && typeof value === "boolean") {
    return value ? "是" : "否";
  }
  if (typeof value === "number" || typeof value === "string") {
    return String(value);
  }
  return "—";
}

interface CodexSessionSummary {
  attemptCount: number;
  model: string;
  tokenUsage: TokenUsage | null;
  cacheMissTokens: number;
  periodLabel: string;
  costUsd: number | null;
  costCny: number | null;
  usdCnyRate: number | null;
  costNote: string;
}

const codexSession = computed<CodexSessionSummary | null>(() => {
  const runs = debugQuery.data.value?.ai_runs ?? [];
  if (!runs.length) return null;
  const latest = runs[runs.length - 1];
  const tokenUsage = runs.some((run) => run.token_usage)
    ? {
        input_tokens: runs.reduce(
          (total, run) => total + (run.token_usage?.input_tokens ?? 0),
          0,
        ),
        cached_input_tokens: runs.reduce(
          (total, run) => total + (run.token_usage?.cached_input_tokens ?? 0),
          0,
        ),
        output_tokens: runs.reduce(
          (total, run) => total + (run.token_usage?.output_tokens ?? 0),
          0,
        ),
        reasoning_output_tokens: runs.reduce(
          (total, run) => total + (run.token_usage?.reasoning_output_tokens ?? 0),
          0,
        ),
      }
    : null;
  const pricedRuns = runs.filter((run) => run.cost_estimate);
  const periods = [
    ...new Set(
      pricedRuns
        .map((run) => run.cost_estimate?.period_label)
        .filter((value): value is string => Boolean(value)),
    ),
  ];
  const latestCost = [...pricedRuns]
    .reverse()
    .map((run) => run.cost_estimate)
    .find((value): value is AiCostEstimate => Boolean(value));
  const costUsd = pricedRuns.length
    ? pricedRuns.reduce(
        (total, run) => total + (run.cost_estimate?.amount_usd ?? 0),
        0,
      )
    : null;
  const costCny = pricedRuns.length
    ? pricedRuns.reduce(
        (total, run) => total + (run.cost_estimate?.amount_cny ?? 0),
        0,
      )
    : null;
  return {
    attemptCount: runs.length,
    model: latest.model || latestCost?.model || "—",
    tokenUsage,
    cacheMissTokens: tokenUsage
      ? Math.max(
          0,
          tokenUsage.input_tokens - tokenUsage.cached_input_tokens,
        )
      : 0,
    periodLabel: periods.length === 0
      ? "时段未知"
      : periods.length === 1
        ? (periods[0] ?? "时段未知")
        : "混合时段",
    costUsd,
    costCny,
    usdCnyRate: latestCost?.usd_cny_rate ?? null,
    costNote: latestCost
      ? `按 DeepSeek 官方 1M Token 价目和调用开始时间估算：未命中输入 $${latestCost.cache_miss_input_usd_per_million}、缓存命中 $${latestCost.cache_hit_input_usd_per_million}、输出 $${latestCost.output_usd_per_million}`
      : `当前模型 ${latest.model || "未知"} 未配置价格，仅显示 Token 用量`,
  };
});

function tokenCount(
  session: CodexSessionSummary,
  key: keyof TokenUsage,
): string {
  const value = session.tokenUsage?.[key];
  return typeof value === "number" ? value.toLocaleString("zh-CN") : "—";
}

function money(value: number | null, currency: "CNY" | "USD"): string {
  if (value === null) return "—";
  const digits = Math.abs(value) < 0.01 ? 4 : 2;
  return new Intl.NumberFormat("zh-CN", {
    style: "currency",
    currency,
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(value);
}

</script>

<template>
  <div class="job-debug-panel">
    <div v-if="debugQuery.isPending.value">
      <NSpin size="small" />
    </div>
    <NAlert v-else-if="debugQuery.isError.value" type="error" title="Debug 信息读取失败">
      {{ debugQuery.error.value?.message }}
    </NAlert>
    <NSpace v-else-if="debugQuery.data.value" vertical :size="16">
      <NSpace align="center" justify="space-between">
        <NText strong>运行明细</NText>
        <NSpace align="center">
          <NButton
            size="tiny"
            secondary
            :loading="manualRefreshing"
            @click="refreshDebug"
          >
            刷新 Debug
          </NButton>
        </NSpace>
      </NSpace>

      <NAlert v-if="debugQuery.data.value.job.error" type="error" :bordered="false">
        {{ debugQuery.data.value.job.error }}
      </NAlert>

      <NAlert
        type="info"
        :title="isCodexJob ? 'Codex 当前动作' : '当前动作'"
        :bordered="false"
      >
        {{ debugQuery.data.value.current_action }}
      </NAlert>

      <section
        v-if="isCodexJob && codexSession"
        class="ai-usage-card"
      >
        <div class="ai-usage-heading">
          <div>
            <NText strong>DeepSeek 用量与费用</NText>
            <NTag size="small" type="info" :bordered="false">
              {{ codexSession.model }}
            </NTag>
            <NTag size="small" :bordered="false">
              {{ codexSession.periodLabel }}
            </NTag>
          </div>
          <NText depth="3">
            共 {{ codexSession.attemptCount }} 次调用
          </NText>
        </div>
        <div class="ai-usage-grid">
          <div>
            <span>输入 Token</span>
            <strong>{{ tokenCount(codexSession, "input_tokens") }}</strong>
          </div>
          <div>
            <span>缓存命中</span>
            <strong>{{ tokenCount(codexSession, "cached_input_tokens") }}</strong>
          </div>
          <div>
            <span>缓存未命中</span>
            <strong>{{ codexSession.cacheMissTokens.toLocaleString("zh-CN") }}</strong>
          </div>
          <div>
            <span>输出 Token</span>
            <strong>{{ tokenCount(codexSession, "output_tokens") }}</strong>
          </div>
          <div>
            <span>其中推理</span>
            <strong>{{ tokenCount(codexSession, "reasoning_output_tokens") }}</strong>
          </div>
          <div class="ai-usage-cost">
            <span>折合人民币</span>
            <div class="ai-usage-cost-value">
              <strong>{{ money(codexSession.costCny, "CNY") }}</strong>
              <small>
                {{ money(codexSession.costUsd, "USD") }}
                <template v-if="codexSession.usdCnyRate !== null">
                  · USD/CNY {{ codexSession.usdCnyRate.toFixed(4) }}
                </template>
              </small>
            </div>
          </div>
        </div>
        <NText depth="3" class="ai-usage-note">
          {{ codexSession.costNote }}
        </NText>
      </section>

      <div class="debug-streams-grid">
        <div>
          <section class="debug-stream-card">
            <div class="debug-stream-heading">
              <NText strong>任务事件流</NText>
              <NTag size="small" :bordered="false">
                {{ debugQuery.data.value.events.length }} 条
              </NTag>
            </div>
            <NScrollbar
              v-if="debugQuery.data.value.events.length"
              ref="taskScrollbar"
              class="debug-events debug-events--task"
              :x-scrollable="false"
            >
              <NTimeline>
                <NTimelineItem
                  v-for="event in debugQuery.data.value.events"
                  :key="`${event.at}-${event.phase}-${event.message}`"
                  :type="eventType(event.phase)"
                  :time="formatDateTime(event.at)"
                >
                  {{ event.message }}
                </NTimelineItem>
              </NTimeline>
            </NScrollbar>
            <NEmpty v-else size="small" description="任务尚未产生结构化事件" />
          </section>
        </div>
        <div v-if="isCodexJob">
          <section class="debug-stream-card">
            <div class="debug-stream-heading">
              <NText strong>Codex 事件流</NText>
              <NTag v-if="codexEvents.length" size="small" :bordered="false">
                {{ codexEvents.length }} 条
              </NTag>
            </div>
            <NScrollbar
              v-if="codexEvents.length"
              ref="codexScrollbar"
              class="debug-events debug-events--codex"
              :x-scrollable="false"
            >
              <NTimeline>
                <NTimelineItem
                  v-for="event in codexEvents"
                  :key="event.sequence"
                  :type="eventType(event.kind)"
                >
                  {{ event.message }}
                </NTimelineItem>
              </NTimeline>
            </NScrollbar>
            <NEmpty
              v-else
              size="small"
              :description="codexEmptyDescription"
            />
          </section>
        </div>
        <div v-else>
          <section class="debug-stream-card">
            <div class="debug-stream-heading">
              <NText strong>刷新结果</NText>
            </div>
            <NDescriptions :column="1" size="small" label-placement="left">
              <NDescriptionsItem label="覆盖标的">
                {{ detailMetric("listings") }}
              </NDescriptionsItem>
              <NDescriptionsItem label="有效行情">
                {{ detailMetric("quotes_fetched") }}
              </NDescriptionsItem>
              <NDescriptionsItem label="新增快照">
                {{ detailMetric("quotes_saved") }}
              </NDescriptionsItem>
              <NDescriptionsItem label="未变化">
                {{ detailMetric("quotes_unchanged") }}
              </NDescriptionsItem>
              <NDescriptionsItem label="宏观记录">
                {{ detailMetric("macro_observations") }}
              </NDescriptionsItem>
              <NDescriptionsItem label="排名重算">
                {{ detailMetric("ranking_runs") }}
              </NDescriptionsItem>
              <NDescriptionsItem label="最新行情">
                {{ detailMetric("latest_quote_at") }}
              </NDescriptionsItem>
            </NDescriptions>
            <NAlert v-if="marketErrors.length" type="warning" :bordered="false">
              {{ marketErrors.join("；") }}
            </NAlert>
          </section>
        </div>
      </div>

      <ValuationRunEvidence
        v-if="
          isCodexJob
          && debugQuery.data.value.job.valuation_run_id
        "
        :run-id="debugQuery.data.value.job.valuation_run_id"
      />
    </NSpace>
  </div>
</template>
