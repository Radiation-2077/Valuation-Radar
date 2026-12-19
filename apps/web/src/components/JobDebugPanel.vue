<script setup lang="ts">
import { useQuery } from "@tanstack/vue-query";
import {
  NAlert,
  NButton,
  NDescriptions,
  NDescriptionsItem,
  NSpin,
  NSpace,
  NTag,
  NText,
} from "naive-ui";
import { computed, onBeforeUnmount, onMounted, ref } from "vue";

import { fetchJobDebug } from "@/api/client";
import type {
  AiCostEstimate,
  AiRunDebug,
  Job,
  JobDebugEvent,
  TokenUsage,
} from "@/api/types";
import { formatDateTime } from "@/lib/format";
import { jobStatusLabel, jobStatusType } from "@/lib/jobs";
import ValuationRunEvidence from "@/components/ValuationRunEvidence.vue";

const props = defineProps<{
  jobId: number;
}>();

type StageStatus = "finish" | "process" | "wait" | "error";

interface StageTemplate {
  title: string;
  description: string;
  phases: string[];
}

interface DebugStage extends StageTemplate {
  key: string;
  index: number;
  status: StageStatus;
}

const VALUATION_STAGE_TEMPLATES: StageTemplate[] = [
  {
    title: "准备证据",
    description: "更新证据并由 AI 判定估值路径",
    phases: [
      "preparing",
      "loading_evidence",
      "retrying_data",
      "classifying",
    ],
  },
  {
    title: "构建输入包",
    description: "检查时效与完整性，冻结估值输入",
    phases: ["building_packet"],
  },
  {
    title: "AI 判断",
    description: "生成业务质量、周期位置与核心假设",
    phases: ["judgment"],
  },
  {
    title: "模型计算",
    description: "执行估值模型并生成合理区间",
    phases: ["calculating"],
  },
  {
    title: "组装数据卡",
    description: "组合仓位、收益、风险与展示章节",
    phases: ["assembling"],
  },
  {
    title: "校验发布",
    description: "校验冻结包、发布版本并更新排名",
    phases: ["validating", "published", "completed", "finalizing"],
  },
];

const MARKET_STAGE_TEMPLATES: StageTemplate[] = [
  {
    title: "交易日检查",
    description: "确认是否需要执行本轮刷新",
    phases: ["preparing"],
  },
  {
    title: "行情抓取",
    description: "批量获取 A 股、港股与宏观数据",
    phases: ["fetching"],
  },
  {
    title: "写入快照",
    description: "校验并保存行情与宏观快照",
    phases: ["saving_quotes", "loading_macro"],
  },
  {
    title: "排名处理",
    description: "收尾并重算当前排名",
    phases: ["rebuilding_ranking", "finalizing", "completed"],
  },
];

const INSTRUMENT_STAGE_TEMPLATES: StageTemplate[] = [
  {
    title: "读取标的",
    description: "确认市场代码与当前参考价格",
    phases: ["preparing"],
  },
  {
    title: "更新行情",
    description: "抓取最新 A/H 股报价",
    phases: ["fetching"],
  },
  {
    title: "补充证据",
    description: "更新财务、业务、分红与一致预期",
    phases: ["loading_evidence"],
  },
  {
    title: "写入数据",
    description: "整理来源状态并写入当前资料",
    phases: ["finalizing", "completed"],
  },
];

const debugQuery = useQuery({
  queryKey: ["job-debug", props.jobId],
  queryFn: () => fetchJobDebug(props.jobId),
  refetchInterval: (query) =>
    ["queued", "running"].includes(query.state.data?.job.status ?? "") ? 1_500 : false,
});
const manualRefreshing = ref(false);
const isValuationJob = computed(
  () => debugQuery.data.value?.job.job_type === "valuation_refresh",
);
const marketErrors = computed(() => {
  const errors = debugQuery.data.value?.job.details.errors;
  return Array.isArray(errors)
    ? errors.filter((item): item is string => typeof item === "string")
    : [];
});
const clock = ref(Date.now());
let clockTimer: ReturnType<typeof setInterval> | undefined;

onMounted(() => {
  clockTimer = setInterval(() => {
    clock.value = Date.now();
  }, 1_000);
});

onBeforeUnmount(() => {
  if (clockTimer) clearInterval(clockTimer);
});

function serverTime(value: string | null | undefined): number | null {
  if (!value) return null;
  const hasZone = /(?:Z|[+-]\d{2}:\d{2})$/i.test(value);
  const timestamp = new Date(hasZone ? value : `${value}Z`).getTime();
  return Number.isNaN(timestamp) ? null : timestamp;
}

function formatDuration(totalSeconds: number): string {
  const seconds = Math.max(0, Math.floor(totalSeconds));
  if (seconds < 60) return `${seconds} 秒`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} 分 ${seconds % 60} 秒`;
  return `${Math.floor(minutes / 60)} 小时 ${minutes % 60} 分`;
}

const activeAiRun = computed<AiRunDebug | null>(() => {
  const runs = debugQuery.data.value?.ai_runs ?? [];
  return [...runs].reverse().find((run) => run.status === "running") ?? null;
});

const jobElapsedSeconds = computed<number | null>(() => {
  const job = debugQuery.data.value?.job;
  if (!job?.started_at) return null;
  const started = serverTime(job.started_at);
  if (started === null) return null;
  const finished = serverTime(job.finished_at);
  return Math.max(0, Math.floor(((finished ?? clock.value) - started) / 1_000));
});

const jobElapsedLabel = computed(() => {
  const seconds = jobElapsedSeconds.value;
  if (seconds === null) {
    return debugQuery.data.value?.job.status === "queued" ? "等待中" : "—";
  }
  return formatDuration(seconds);
});

const elapsedTagLabel = computed(() => {
  const status = debugQuery.data.value?.job.status;
  if (status === "queued") return "等待中";
  if (
    status
    && ["succeeded", "partial", "failed", "blocked", "cancelled", "interrupted"].includes(
      status,
    )
  ) {
    return `耗时 ${jobElapsedLabel.value}`;
  }
  return `已运行 ${jobElapsedLabel.value}`;
});

const aiRunElapsedSeconds = computed<number | null>(() => {
  const run = activeAiRun.value;
  if (!run) return null;
  const started = serverTime(run.started_at);
  if (started === null) return null;
  return Math.max(0, Math.floor((clock.value - started) / 1_000));
});

const aiWaitLabel = computed(() => {
  const seconds = aiRunElapsedSeconds.value;
  return seconds === null ? "" : `AI 等待 ${formatDuration(seconds)}`;
});

function stageTemplates(job: Job): StageTemplate[] {
  if (job.job_type === "valuation_refresh") return VALUATION_STAGE_TEMPLATES;
  if (job.job_type === "instrument_data_refresh") {
    return INSTRUMENT_STAGE_TEMPLATES;
  }
  return MARKET_STAGE_TEMPLATES;
}

function activeStagePhase(job: Job, events: JobDebugEvent[]): string {
  if (["failed", "blocked", "cancelled", "interrupted"].includes(job.status)) {
    const failedPhase = job.details.failed_phase;
    if (typeof failedPhase === "string" && failedPhase) return failedPhase;
    const previous = [...events]
      .reverse()
      .find(
        (event) =>
          !["blocked", "failed", "cancelled", "interrupted"].includes(
            event.phase,
          ),
      );
    return previous?.phase ?? job.phase;
  }
  if (job.job_type === "valuation_refresh" && activeAiRun.value) {
    return "judgment";
  }
  if (job.phase === "valuing") {
    const judgmentStarted = events.some(
      (event) =>
        event.phase === "judgment"
        || /开始分析|DeepSeek/.test(event.message),
    );
    return judgmentStarted ? "judgment" : "loading_evidence";
  }
  return job.phase;
}

const debugStages = computed<DebugStage[]>(() => {
  const data = debugQuery.data.value;
  if (!data) return [];
  const job = data.job;
  const templates = stageTemplates(job);
  const queued = job.status === "queued";
  const completed = ["succeeded", "partial"].includes(job.status);
  const failed = ["failed", "blocked", "cancelled", "interrupted"].includes(
    job.status,
  );
  const phase = activeStagePhase(job, data.events);
  let currentIndex = templates.findIndex((item) =>
    item.phases.includes(phase),
  );
  if (!queued && !completed && currentIndex < 0) currentIndex = 0;
  return templates.map((template, index) => ({
    ...template,
    key: `stage-${index + 1}`,
    index,
    status: queued
      ? "wait"
      : completed || index < currentIndex
        ? "finish"
        : index === currentIndex
          ? failed
            ? "error"
            : "process"
          : "wait",
  }));
});

const stageProgressLabel = computed(() => {
  const data = debugQuery.data.value;
  if (!data) return "等待任务";
  const stages = debugStages.value;
  if (!stages.length) return "等待任务";
  if (data.job.status === "queued") return "排队等待执行";
  if (["succeeded", "partial"].includes(data.job.status)) {
    return `已完成 ${stages.length}/${stages.length} 个阶段`;
  }
  const current = stages.find((stage) =>
    ["process", "error"].includes(stage.status),
  );
  if (!current) return "等待阶段信息";
  const prefix = current.status === "error" ? "停在第" : "当前第";
  return `${prefix} ${current.index + 1}/${stages.length} 阶段`;
});

async function refreshDebug() {
  manualRefreshing.value = true;
  try {
    await debugQuery.refetch();
  } finally {
    manualRefreshing.value = false;
  }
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

interface AiSessionSummary {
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

const aiSession = computed<AiSessionSummary | null>(() => {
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
  session: AiSessionSummary,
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
        :title="isValuationJob ? 'AI 当前动作' : '当前动作'"
        :bordered="false"
      >
        {{ debugQuery.data.value.current_action }}
      </NAlert>

      <section class="job-stage-card">
        <div class="job-stage-heading">
          <div class="job-stage-summary">
            <NText strong>执行阶段</NText>
            <NText depth="3">{{ stageProgressLabel }}</NText>
          </div>
          <NSpace align="center" :size="8">
            <NTag
              size="small"
              :type="jobStatusType(debugQuery.data.value.job.status)"
              :bordered="false"
            >
              {{ jobStatusLabel(debugQuery.data.value.job.status) }}
            </NTag>
            <NTag size="small" :bordered="false">
              {{ elapsedTagLabel }}
            </NTag>
            <NTag
              v-if="activeAiRun"
              size="small"
              type="info"
              :bordered="false"
            >
              {{ aiWaitLabel }}
            </NTag>
          </NSpace>
        </div>
        <div class="job-stage-list">
          <div
            v-for="stage in debugStages"
            :key="stage.key"
            class="job-stage-item"
            :class="`is-${stage.status}`"
            :aria-current="stage.status === 'process' ? 'step' : undefined"
          >
            <span class="job-stage-marker">
              {{ stage.status === "finish" ? "✓" : stage.index + 1 }}
            </span>
            <span class="job-stage-copy">
              <span class="job-stage-title">
                <NText strong>{{ stage.title }}</NText>
              </span>
              <NText depth="3" class="job-stage-description">
                {{ stage.description }}
              </NText>
            </span>
          </div>
        </div>
      </section>

      <section
        v-if="isValuationJob && aiSession"
        class="ai-usage-card"
      >
        <div class="ai-usage-heading">
          <div>
            <NText strong>DeepSeek 用量与费用</NText>
            <NTag size="small" type="info" :bordered="false">
              {{ aiSession.model }}
            </NTag>
            <NTag size="small" :bordered="false">
              {{ aiSession.periodLabel }}
            </NTag>
          </div>
          <NText depth="3">
            共 {{ aiSession.attemptCount }} 次调用
          </NText>
        </div>
        <div class="ai-usage-grid">
          <div>
            <span>输入 Token</span>
            <strong>{{ tokenCount(aiSession, "input_tokens") }}</strong>
          </div>
          <div>
            <span>缓存命中</span>
            <strong>{{ tokenCount(aiSession, "cached_input_tokens") }}</strong>
          </div>
          <div>
            <span>缓存未命中</span>
            <strong>{{ aiSession.cacheMissTokens.toLocaleString("zh-CN") }}</strong>
          </div>
          <div>
            <span>输出 Token</span>
            <strong>{{ tokenCount(aiSession, "output_tokens") }}</strong>
          </div>
          <div>
            <span>其中推理</span>
            <strong>{{ tokenCount(aiSession, "reasoning_output_tokens") }}</strong>
          </div>
          <div class="ai-usage-cost">
            <span>折合人民币</span>
            <div class="ai-usage-cost-value">
              <strong>{{ money(aiSession.costCny, "CNY") }}</strong>
              <small>
                {{ money(aiSession.costUsd, "USD") }}
                <template v-if="aiSession.usdCnyRate !== null">
                  · USD/CNY {{ aiSession.usdCnyRate.toFixed(4) }}
                </template>
              </small>
            </div>
          </div>
        </div>
        <NText depth="3" class="ai-usage-note">
          {{ aiSession.costNote }}
        </NText>
      </section>

      <div v-if="!isValuationJob" class="debug-streams-grid">
        <div>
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
          isValuationJob
          && debugQuery.data.value.job.valuation_run_id
        "
        :run-id="debugQuery.data.value.job.valuation_run_id"
      />
    </NSpace>
  </div>
</template>
