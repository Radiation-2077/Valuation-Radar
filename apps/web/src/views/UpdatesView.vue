<script setup lang="ts">
import { useMutation, useQuery, useQueryClient } from "@tanstack/vue-query";
import {
  NAlert,
  NButton,
  NCard,
  NDataTable,
  NDrawer,
  NDrawerContent,
  NEmpty,
  NForm,
  NFormItem,
  NGrid,
  NGridItem,
  NH1,
  NH2,
  NIcon,
  NInput,
  NModal,
  NPopconfirm,
  NP,
  NSelect,
  NSpace,
  NSpin,
  NStatistic,
  NStep,
  NSteps,
  NSwitch,
  NTag,
  NText,
  NTimePicker,
  useMessage,
  type DataTableColumns,
} from "naive-ui";
import { TrashOutline } from "@vicons/ionicons5";
import { computed, h, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";

import {
  clearJobs,
  createRefreshJob,
  deleteJob,
  fetchAllJobs,
  fetchDeepSeekSettings,
  fetchSchedule,
  resumeJob,
  updateDeepSeekSettings,
  updateSchedule,
} from "@/api/client";
import type {
  DeepSeekSettings,
  DeepSeekSettingsPatch,
  Job,
  JobDebug,
  JobList,
  Schedule,
  SchedulePatch,
} from "@/api/types";
import JobDebugPanel from "@/components/JobDebugPanel.vue";
import { formatDateTime, formatRelativeTime } from "@/lib/format";
import {
  isResumableValuation,
  jobPhaseLabel,
  jobStatusLabel,
  jobStatusType,
  jobTypeLabel,
  valuationKindLabel,
} from "@/lib/jobs";

const queryClient = useQueryClient();
const message = useMessage();
const scheduleQuery = useQuery({ queryKey: ["schedule"], queryFn: fetchSchedule });
const deepSeekQuery = useQuery({
  queryKey: ["ai-settings", "deepseek"],
  queryFn: fetchDeepSeekSettings,
});
const jobsQuery = useQuery({
  queryKey: ["jobs"],
  queryFn: fetchAllJobs,
  refetchInterval: 3_000,
});

const form = reactive<SchedulePatch>({
  enabled: true,
  frequency: "trading_daily",
  run_time: "18:30",
  calendar_mode: "CN",
  stale_after_days: 7,
});
const deepSeekForm = reactive<DeepSeekSettingsPatch>({
  model: "deepseek-flash",
  judgment_model: "deepseek-flash",
});
const deepSeekToken = ref("");

watch(
  () => scheduleQuery.data.value,
  (schedule?: Schedule) => {
    if (!schedule) return;
    Object.assign(form, {
      enabled: schedule.enabled,
      frequency: schedule.frequency,
      run_time: schedule.run_time,
      calendar_mode: schedule.calendar_mode,
      stale_after_days: schedule.stale_after_days,
    });
  },
  { immediate: true },
);

watch(
  () => deepSeekQuery.data.value,
  (settings?: DeepSeekSettings) => {
    if (!settings) return;
    deepSeekForm.model = settings.model;
    deepSeekForm.judgment_model = settings.judgment_model;
    deepSeekToken.value = "";
  },
  { immediate: true },
);

const saveMutation = useMutation({
  mutationFn: updateSchedule,
  onSuccess: async (schedule) => {
    queryClient.setQueryData(["schedule"], schedule);
    await queryClient.invalidateQueries({ queryKey: ["jobs"] });
    message.success("更新设置已保存");
  },
});
const saveDeepSeekMutation = useMutation({
  mutationFn: updateDeepSeekSettings,
  onSuccess: async (settings) => {
    queryClient.setQueryData(["ai-settings", "deepseek"], settings);
    deepSeekToken.value = "";
    message.success("DeepSeek API 配置已保存");
  },
  onError: (error: Error) => {
    message.error(error.message || "DeepSeek API 配置保存失败");
  },
});
const clearDeepSeekMutation = useMutation({
  mutationFn: () =>
    updateDeepSeekSettings({
      model: deepSeekForm.model ?? "deepseek-flash",
      judgment_model: deepSeekForm.judgment_model ?? "deepseek-flash",
      clear_token: true,
    }),
  onSuccess: async (settings) => {
    queryClient.setQueryData(["ai-settings", "deepseek"], settings);
    deepSeekToken.value = "";
    message.success("已清除面板中保存的 DeepSeek Token");
  },
  onError: (error: Error) => {
    message.error(error.message || "DeepSeek Token 清除失败");
  },
});
const refreshMutation = useMutation({
  mutationFn: createRefreshJob,
  onSuccess: async () => {
    await queryClient.invalidateQueries({ queryKey: ["jobs"] });
    message.success("行情刷新任务已加入队列");
  },
  onError: (error: Error) => {
    message.error(error.message || "行情刷新任务创建失败");
  },
});
const resumeMutation = useMutation({
  mutationFn: resumeJob,
  onSuccess: async (job) => {
    queryClient.setQueryData<JobList>(["jobs"], (current) =>
      current
        ? {
            ...current,
            items: current.items.map((item) =>
              item.id === job.id ? job : item,
            ),
          }
        : current,
    );
    queryClient.setQueryData<JobDebug>(["job-debug", job.id], {
      job,
      events: [],
      ai_runs: [],
      current_action: "任务已重新开始，等待执行",
      ai_events: [],
    });
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["jobs"] }),
      queryClient.invalidateQueries({
        queryKey: ["job-debug", job.id],
      }),
    ]);
    message.success(`任务 #${job.id} 已重新开始`);
  },
  onError: (error: Error) => {
    message.error(error.message || "任务恢复失败");
  },
});
const clearMutation = useMutation({
  mutationFn: clearJobs,
  onSuccess: async (result) => {
    debugJobId.value = null;
    await queryClient.invalidateQueries({ queryKey: ["jobs"] });
    message.success(`已清除 ${result.deleted} 条任务记录`);
  },
  onError: (error: Error) => {
    message.error(error.message);
  },
});
const deleteJobMutation = useMutation({
  mutationFn: deleteJob,
  onSuccess: async (result) => {
    if (debugJobId.value === result.job_id) {
      debugJobId.value = null;
    }
    deleteJobTarget.value = null;
    await queryClient.invalidateQueries({ queryKey: ["jobs"] });
    message.success(
      result.terminated
        ? `任务 #${result.job_id} 已终止并删除`
        : `任务 #${result.job_id} 已删除`,
    );
  },
  onError: (error: Error) => {
    message.error(error.message || "任务删除失败");
  },
});

const jobs = computed(() => jobsQuery.data.value?.items ?? []);
const deleteJobTarget = ref<Job | null>(null);
const activeJob = computed(() =>
  jobs.value.find((job) => ["queued", "running", "cancelling"].includes(job.status)),
);
const latestSucceeded = computed(() =>
  jobs.value.find((job) => ["succeeded", "partial"].includes(job.status)),
);
const latestJob = computed(() => {
  return [...jobs.value].sort(
    (left, right) => jobActivityTime(right) - jobActivityTime(left),
  )[0];
});
const latestJobTime = computed(() => {
  const latest = latestJob.value;
  return latest?.finished_at ?? latest?.started_at ?? latest?.created_at ?? null;
});
const debugJobId = ref<number | null>(null);
const debugJob = computed(
  () => jobs.value.find((job) => job.id === debugJobId.value) ?? null,
);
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

const frequencyOptions = [
  { label: "每个交易日", value: "trading_daily" },
  { label: "每周五", value: "weekly" },
  { label: "仅手动", value: "manual" },
];
const calendarOptions = [
  { label: "A 股交易日", value: "CN" },
  { label: "H 股交易日", value: "HK" },
  { label: "任一市场开市", value: "ANY" },
];
const staleOptions = [3, 7, 14, 30].map((value) => ({
  label: `${value} 天`,
  value,
}));
const deepSeekModelOptions = [
  { label: "DeepSeek Flash", value: "deepseek-flash" },
  { label: "DeepSeek V4 Pro", value: "deepseek-v4-pro" },
];

function instrumentLabel(job: Job): string {
  if (job.job_type === "market_refresh") return "全市场";
  const instrument = job.details.instrument;
  return typeof instrument === "string" && instrument.trim()
    ? instrument
    : "—";
}

function serverTime(value: string): number {
  return new Date(/(?:Z|[+-]\d{2}:\d{2})$/i.test(value) ? value : `${value}Z`).getTime();
}

function jobActivityTime(job: Job): number {
  const value = job.finished_at ?? job.started_at ?? job.created_at;
  return serverTime(value);
}

function durationLabel(
  job: Job,
  now = clock.value,
): string {
  const savedSeconds = detailNumber(job, "execution_seconds");
  let totalSeconds =
    savedSeconds ??
    (job.started_at && job.finished_at
      ? Math.max(
          0,
          (serverTime(job.finished_at) - serverTime(job.started_at)) / 1_000,
        )
      : 0);
  if (job.status === "running" && job.started_at) {
    totalSeconds += Math.max(
      0,
      (now - serverTime(job.started_at)) / 1_000,
    );
  }
  if (totalSeconds <= 0) return job.status === "queued" ? "等待中" : "—";
  const seconds = Math.floor(totalSeconds);
  if (seconds < 60) {
    return `${seconds} 秒`;
  }
  const minutes = Math.floor(seconds / 60);
  const remaining = seconds % 60;
  if (minutes < 60) return `${minutes} 分 ${remaining} 秒`;
  return `${Math.floor(minutes / 60)} 小时 ${minutes % 60} 分`;
}

const jobColumns = computed<DataTableColumns<Job>>(() => [
  {
    title: "ID",
    key: "id",
    width: 64,
    align: "center",
    titleAlign: "center",
    render: (job) => `#${job.id}`,
  },
  {
    title: "任务",
    key: "job_type",
    width: 176,
    align: "center",
    titleAlign: "center",
    render: (job) => jobTypeLabel(job),
  },
  {
    title: "标的",
    key: "instrument",
    width: 176,
    ellipsis: { tooltip: true },
    align: "center",
    titleAlign: "center",
    render: instrumentLabel,
  },
  {
    title: "任务状态",
    key: "status",
    width: 176,
    align: "center",
    titleAlign: "center",
    render: (job) =>
      h(
        NTag,
        { size: "small", type: jobStatusType(job.status), bordered: false },
        { default: () => jobStatusLabel(job.status) },
      ),
  },
  {
    title: "阶段",
    key: "phase",
    width: 176,
    align: "center",
    titleAlign: "center",
    render: (job) => jobPhaseLabel(job.phase),
  },
  {
    title: "详情",
    key: "detail",
    width: 176,
    align: "center",
    titleAlign: "center",
    render: (job) =>
      h(
        NButton,
        {
          size: "small",
          quaternary: true,
          type: "info",
          "aria-label": `查看任务 #${job.id} 详情`,
          onClick: () => openJobDetail(job),
        },
        { default: () => "查看" },
      ),
  },
]);

type WorkflowStatus = "wait" | "process" | "finish" | "error";

interface WorkflowStep {
  title: string;
  description: string;
  status: WorkflowStatus;
}

const workflowJob = computed(() => activeJob.value ?? latestJob.value);
interface WorkflowNotice {
  type: "error" | "warning" | "info";
  title: string;
  message: string;
}
const workflowNotice = computed<WorkflowNotice | null>(() => {
  const job = workflowJob.value;
  if (!job) return null;
  const errors = job.details.errors;
  const items = Array.isArray(errors)
    ? errors.filter((item): item is string => typeof item === "string")
    : [];
  const detail = items.length ? items.join("；") : job.error;
  if (job.status === "failed") {
    return {
      type: "error",
      title: "任务执行失败",
      message: detail || "任务执行失败，请查看任务日志。",
    };
  }
  if (job.status === "blocked") {
    return {
      type: "warning",
      title: "本次更新受阻",
      message:
        job.error ||
        detail ||
        "必需数据未满足获取、时效或校验条件，上一版本保持可读。",
    };
  }
  if (job.status === "interrupted") {
    const phase = job.details.failed_phase;
    const phaseText = typeof phase === "string" ? jobPhaseLabel(phase) : "执行";
    return {
      type: "warning",
      title:
        job.details.interruption_kind === "service_restart"
          ? "服务重启导致任务中断"
          : "任务执行中断",
      message: `任务在${phaseText}阶段中断，本次执行 ${durationLabel(job)}；可点击“重新开始”。`,
    };
  }
  if (job.status === "cancelled") {
    return {
      type: "warning",
      title: "任务已取消",
      message: detail || "任务已取消。",
    };
  }
  if (job.status === "partial" && items.length) {
    return {
      type: "warning",
      title: "任务部分完成",
      message: items.join("；"),
    };
  }
  return null;
});
const workflowSteps = computed<WorkflowStep[]>(() => {
  const job = workflowJob.value;
  if (!job) {
    return [
      { title: "交易日检查", description: "等待更新任务", status: "wait" },
      { title: "行情抓取", description: "等待更新任务", status: "wait" },
      { title: "写入快照", description: "等待更新任务", status: "wait" },
      { title: "排名处理", description: "等待更新任务", status: "wait" },
    ];
  }

  const titles =
    job.job_type === "valuation_refresh"
      ? ["准备证据", "AI 判断", "模型计算", "校验发布"]
      : job.job_type === "instrument_data_refresh"
        ? ["读取标的", "更新行情", "补充证据", "写入数据"]
      : ["交易日检查", "行情抓取", "写入快照", "排名处理"];
  const descriptions =
    job.job_type === "valuation_refresh"
      ? valuationStepDescriptions(job)
      : job.job_type === "instrument_data_refresh"
        ? instrumentDataStepDescriptions(job)
      : marketStepDescriptions(job);
  const currentIndex = workflowIndex(job);
  const failed = ["failed", "blocked", "cancelled", "interrupted"].includes(
    job.status,
  );
  const completed = ["succeeded", "partial"].includes(job.status);

  return titles.map((title, index) => {
    let status: WorkflowStatus = "wait";
    if (completed || index < currentIndex) status = "finish";
    if (!completed && index === currentIndex) {
      status = failed ? "error" : "process";
    }
    return { title, description: descriptions[index], status };
  });
});

function detailNumber(job: Job, key: string): number | null {
  const value = job.details[key];
  return typeof value === "number" ? value : null;
}

function quoteWriteLabel(job: Job): string {
  if (job.job_type !== "market_refresh") return "—";
  const fetched = detailNumber(job, "quotes_fetched");
  const saved = detailNumber(job, "quotes_saved");
  const unchanged = detailNumber(job, "quotes_unchanged");
  if (fetched === null && saved === null && unchanged === null) return "—";
  return `抓取 ${fetched ?? "—"} · 新增 ${saved ?? "—"} · 未变化 ${unchanged ?? "—"}`;
}

function marketStepDescriptions(job: Job): string[] {
  const fetched = detailNumber(job, "quotes_fetched");
  const saved = detailNumber(job, "quotes_saved");
  const unchanged = detailNumber(job, "quotes_unchanged");
  const rankingRuns = detailNumber(job, "ranking_runs");
  const listingCount = detailNumber(job, "listings");
  const quoteAt = job.details.latest_quote_at;
  return [
    job.trigger === "manual" ? "手动触发，无需等待交易日窗口" : "已通过交易日计划检查",
    fetched === null
      ? listingCount === null
        ? "正在读取标的列表"
        : `覆盖 ${listingCount} 个上市标的`
      : `取得 ${fetched} 条有效行情`,
    saved === null
      ? "正在写入行情快照"
      : `新增 ${saved} · 未变化 ${unchanged ?? 0}`,
    rankingRuns
      ? `已重算 ${rankingRuns} 套排名`
      : job.details.ranking_reused === true
        ? "行情未变化，复用现有排名"
        : typeof quoteAt === "string"
          ? `最新行情 ${formatDateTime(quoteAt)}`
          : "正在检查排名",
  ];
}

function valuationStepDescriptions(job: Job): string[] {
  const instrument = job.details.instrument;
  const pipeline = job.details.valuation_pipeline;
  const trace =
    pipeline && typeof pipeline === "object" && !Array.isArray(pipeline)
      ? (pipeline as Record<string, unknown>)
      : {};
  const modelIds = Array.isArray(trace.model_ids)
    ? trace.model_ids.filter((item): item is string => typeof item === "string")
    : [];
  const classification =
    job.details.classification
    && typeof job.details.classification === "object"
    && !Array.isArray(job.details.classification)
      ? (job.details.classification as Record<string, unknown>)
      : null;
  const classificationLabel = {
    stable: "稳定型",
    cyclical: "周期型",
    financial: "金融型",
    etf: "ETF",
  }[String(classification?.path || "")];
  return [
    classificationLabel
      ? `AI 已判定为${classificationLabel}，并完成${typeof instrument === "string" ? instrument : "标的"}证据准备`
      : `${valuationKindLabel(job)} · 读取${typeof instrument === "string" ? instrument : "标的"}证据并由 AI 判定路径`,
    trace.judgment_status === "carried_forward"
      ? "证据无实质变化，复用已有判断"
      : trace.judgment_status === "completed"
        ? "AI 分析判断已完成"
        : "DeepSeek 正在分析业务质量与估值假设",
    modelIds.length
      ? `已完成 ${modelIds.length} 个估值模型`
      : "正在执行估值模型与数据卡计算",
    job.details.published === true ? "数据卡、发布包与排名均已更新" : "等待完整校验与发布",
  ];
}

function triggerLabel(job: Job): string {
  return job.trigger === "manual" ? "手动触发" : "定时触发";
}

function openJobDetail(job: Job) {
  debugJobId.value = job.id;
}

function closeJobDetail() {
  debugJobId.value = null;
}

function resumeDebugJob() {
  if (debugJob.value) resumeMutation.mutate(debugJob.value.id);
}

function deleteDebugJob() {
  const job = debugJob.value;
  if (!job) return;
  closeJobDetail();
  requestDeleteJob(job);
}

function detailPhaseLabel(job: Job): string {
  if (job.status === "blocked" || job.status === "failed") {
    const failedPhase = job.details.failed_phase;
    return typeof failedPhase === "string"
      ? jobPhaseLabel(failedPhase)
      : jobPhaseLabel(job.phase);
  }
  return jobPhaseLabel(job.phase);
}

function detailDuration(job: Job): string {
  return durationLabel(job, clock.value);
}

function instrumentDataStepDescriptions(job: Job): string[] {
  const fetched = detailNumber(job, "quotes_fetched");
  const sources = Array.isArray(job.details.evidence)
    ? job.details.evidence
    : [];
  const sourceStatuses =
    job.details.evidence &&
    typeof job.details.evidence === "object" &&
    !Array.isArray(job.details.evidence)
      ? (job.details.evidence as Record<string, unknown>).sources
      : sources;
  return [
    `更新 ${String(job.details.instrument || "当前标的")} 的已入库证据`,
    fetched === null ? "等待行情结果" : `取得 ${fetched} 条有效行情`,
    Array.isArray(sourceStatuses)
      ? `完成 ${sourceStatuses.length} 类补充数据采集`
      : "等待补充数据结果",
    job.status === "succeeded" ? "数据更新完成，估值未改变" : "等待写入结果",
  ];
}

function workflowIndex(job: Job): number {
  const phase =
    typeof job.details.failed_phase === "string"
      ? job.details.failed_phase
      : job.phase;
  if (job.job_type === "valuation_refresh") {
    if (
      ["loading_evidence", "classifying", "building_packet"].includes(phase)
    ) return 0;
    if (["valuing", "judgment"].includes(phase)) return 1;
    if (["calculating", "assembling"].includes(phase)) return 2;
    if (phase === "validating") return 3;
    if (["published", "completed"].includes(phase)) return 3;
    return 0;
  }
  if (phase === "queued") return 0;
  if (phase === "fetching") return 1;
  if (["saving_quotes", "loading_macro"].includes(phase)) return 2;
  if (["rebuilding_ranking", "finalizing", "completed"].includes(phase)) return 3;
  return 0;
}

function save() {
  saveMutation.mutate({ ...form });
}

function saveDeepSeek() {
  const token = deepSeekToken.value.trim();
  saveDeepSeekMutation.mutate({
    model: deepSeekForm.model ?? "deepseek-flash",
    judgment_model: deepSeekForm.judgment_model ?? "deepseek-flash",
    ...(token ? { token } : {}),
  });
}

function clearDeepSeekToken() {
  clearDeepSeekMutation.mutate();
}

function runNow() {
  refreshMutation.mutate();
}

function clearAllJobs() {
  clearMutation.mutate();
}

function requestDeleteJob(job: Job) {
  deleteJobTarget.value = job;
}

function closeDeleteJob() {
  if (deleteJobMutation.isPending.value) return;
  deleteJobTarget.value = null;
}

function confirmDeleteJob() {
  const job = deleteJobTarget.value;
  if (!job) return;
  deleteJobMutation.mutate(job.id);
}

</script>

<template>
  <div class="updates-view">
    <NSpace vertical :size="8">
      <NTag class="latest-task-tag" type="info" :bordered="false">
        最近任务：{{ formatRelativeTime(latestJobTime) }}
      </NTag>
      <NH1 class="updates-title dashboard-title">数据更新与运行状态</NH1>
    </NSpace>

    <div v-if="scheduleQuery.isPending.value" class="loading-state">
      <NSpin size="large" />
      <span>正在读取调度设置…</span>
    </div>
    <NAlert v-else-if="scheduleQuery.isError.value" type="error" title="调度设置读取失败">
      {{ scheduleQuery.error.value?.message }}
    </NAlert>

    <template v-else-if="scheduleQuery.data.value">
      <NGrid class="ops-status-grid" responsive="screen" cols="1 s:2 l:4" :x-gap="16" :y-gap="16">
        <NGridItem>
          <NCard size="small" :bordered="false">
            <NStatistic label="自动更新" :value="form.enabled ? '已开启' : '已暂停'" />
            <NTag :type="form.enabled ? 'success' : 'default'" size="small" :bordered="false">
              {{ frequencyOptions.find((item) => item.value === form.frequency)?.label }}
            </NTag>
          </NCard>
        </NGridItem>
        <NGridItem>
          <NCard size="small" :bordered="false">
            <NStatistic label="下次计划" :value="formatDateTime(scheduleQuery.data.value.next_run_at)" />
            <NTag size="small" :bordered="false">
              {{ calendarOptions.find((item) => item.value === form.calendar_mode)?.label }}
            </NTag>
          </NCard>
        </NGridItem>
        <NGridItem>
          <NCard size="small" :bordered="false">
            <NStatistic label="最近成功" :value="formatDateTime(latestSucceeded?.finished_at)" />
            <NTag size="small" :bordered="false">
              {{ latestSucceeded ? jobStatusLabel(latestSucceeded.status) : "尚未运行" }}
            </NTag>
          </NCard>
        </NGridItem>
        <NGridItem>
          <NCard size="small" :bordered="false">
            <NStatistic label="当前任务" :value="activeJob ? jobStatusLabel(activeJob.status) : '空闲'" />
            <NTag size="small" :bordered="false">
              {{ activeJob ? `#${activeJob.id} · ${jobPhaseLabel(activeJob.phase)}` : "等待下一轮" }}
            </NTag>
          </NCard>
        </NGridItem>
      </NGrid>

      <NCard class="ai-settings-panel" :bordered="false">
        <NSpace vertical :size="16">
          <NSpace class="card-heading ai-settings-heading" align="center" justify="space-between">
            <div>
              <NH2>DeepSeek API 直连</NH2>
              <NText depth="3">同一 API Token 同时用于“问 AI”和估值分析判断。</NText>
            </div>
            <NSpace align="center" :size="8">
              <NTag
                v-if="deepSeekQuery.data.value"
                size="small"
                :type="deepSeekQuery.data.value.configured ? 'success' : 'warning'"
                :bordered="false"
              >
                {{ deepSeekQuery.data.value.configured ? "Token 已配置" : "等待配置" }}
              </NTag>
              <NText v-if="deepSeekQuery.data.value?.token_hint" depth="3">
                {{ deepSeekQuery.data.value.token_hint }}
              </NText>
            </NSpace>
          </NSpace>

          <NAlert
            v-if="deepSeekQuery.isError.value"
            type="error"
            title="DeepSeek 配置读取失败"
          >
            {{ deepSeekQuery.error.value?.message }}
          </NAlert>

          <NForm
            v-else
            label-placement="top"
            :show-feedback="false"
            class="ai-settings-form"
          >
            <NGrid responsive="screen" cols="1 s:2 l:4" :x-gap="20" :y-gap="12">
              <NGridItem>
                <NFormItem label="服务商">
                  <NInput value="DeepSeek 官方 API" disabled />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem label="API 地址">
                  <NInput
                    :value="deepSeekQuery.data.value?.base_url ?? 'https://api.deepseek.com'"
                    disabled
                  />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem label="聊天模型">
                  <NSelect
                    v-model:value="deepSeekForm.model"
                    :options="deepSeekModelOptions"
                    aria-label="DeepSeek 聊天模型"
                  />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem label="估值判断模型">
                  <NSelect
                    v-model:value="deepSeekForm.judgment_model"
                    :options="deepSeekModelOptions"
                    aria-label="DeepSeek 估值判断模型"
                  />
                </NFormItem>
              </NGridItem>
              <NGridItem class="ai-settings-token-item">
                <NFormItem label="API Token">
                  <NInput
                    v-model:value="deepSeekToken"
                    type="password"
                    show-password-on="click"
                    autocomplete="new-password"
                    :placeholder="
                      deepSeekQuery.data.value?.configured
                        ? `当前为 ${deepSeekQuery.data.value.token_hint}，留空表示不修改`
                        : '输入 DeepSeek API Token'
                    "
                    aria-label="DeepSeek API Token"
                  />
                </NFormItem>
              </NGridItem>
            </NGrid>
          </NForm>

          <NSpace class="ai-settings-actions" align="center" justify="space-between">
            <NSpace>
              <NButton
                type="primary"
                :loading="saveDeepSeekMutation.isPending.value"
                :disabled="deepSeekQuery.isPending.value"
                @click="saveDeepSeek"
              >
                保存 DeepSeek 配置
              </NButton>
              <NPopconfirm
                :disabled="deepSeekQuery.data.value?.managed_by !== 'panel'"
                @positive-click="clearDeepSeekToken"
              >
                <template #trigger>
                  <NButton
                    secondary
                    :loading="clearDeepSeekMutation.isPending.value"
                    :disabled="deepSeekQuery.data.value?.managed_by !== 'panel'"
                  >
                    清除 Token
                  </NButton>
                </template>
                清除后“问 AI”和新的估值判断都将不可用，确定继续吗？
              </NPopconfirm>
            </NSpace>
            <NText depth="3">
              Token 只写入后端本地私有文件，接口仅返回脱敏尾号。
            </NText>
          </NSpace>
        </NSpace>
      </NCard>

      <NGrid class="updates-grid" responsive="screen" cols="1 l:2" :x-gap="16" :y-gap="16">
        <NGridItem>
        <NCard class="schedule-panel" :bordered="false">
          <NSpace vertical :size="16">
            <NSpace class="card-heading" align="center" justify="space-between">
              <NH2>收盘后更新设置</NH2>
            <NSwitch v-model:value="form.enabled" />
            </NSpace>

          <NForm label-placement="top" :show-feedback="false">
            <NGrid class="schedule-form-grid" responsive="screen" cols="1 s:2" :x-gap="20" :y-gap="12">
              <NGridItem>
                <NFormItem label="更新频率">
                  <NSelect
                    v-model:value="form.frequency"
                    :options="frequencyOptions"
                    aria-label="更新频率"
                  />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem label="执行时间">
                  <NTimePicker
                    :formatted-value="form.run_time ?? null"
                    format="HH:mm"
                    value-format="HH:mm"
                    aria-label="执行时间"
                    @update:formatted-value="
                      (value: string | null) => {
                        if (value) form.run_time = value;
                      }
                    "
                  />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem label="交易日历">
                  <NSelect v-model:value="form.calendar_mode" :options="calendarOptions" />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem label="估值过期提醒">
                  <NSelect v-model:value="form.stale_after_days" :options="staleOptions" />
                </NFormItem>
              </NGridItem>
            </NGrid>
          </NForm>

          <NSpace>
            <NButton
              type="primary"
              :loading="saveMutation.isPending.value"
              @click="save"
            >
              保存设置
            </NButton>
            <NButton
              secondary
              :loading="refreshMutation.isPending.value"
              :disabled="Boolean(activeJob)"
              @click="runNow"
            >
              {{ activeJob ? "已有任务执行中" : "立即刷新行情" }}
            </NButton>
          </NSpace>
          <NP depth="3">
            自动更新会刷新行情、宏观缓存和当前排名。完整 AI 估值按独立策略运行，不会未经校验覆盖当前估值。
          </NP>
          </NSpace>
        </NCard>
        </NGridItem>

        <NGridItem>
        <NCard class="schedule-summary" :bordered="false">
          <NSpace vertical :size="16">
            <NSpace class="card-heading" align="center" justify="space-between">
              <NH2>执行链路</NH2>
              <NTag
                v-if="workflowJob"
                size="small"
                :bordered="false"
                :type="jobStatusType(workflowJob.status)"
              >
                #{{ workflowJob.id }} · {{ jobPhaseLabel(workflowJob.phase) }}
              </NTag>
            </NSpace>
            <NSteps size="small" vertical>
              <NStep
                v-for="step in workflowSteps"
                :key="step.title"
                :title="step.title"
                :description="step.description"
                :status="step.status"
              />
            </NSteps>
            <NAlert
              v-if="workflowNotice"
              :type="workflowNotice.type"
              :title="workflowNotice.title"
            >
              {{ workflowNotice.message }}
            </NAlert>
          </NSpace>
        </NCard>
        </NGridItem>
      </NGrid>

      <NCard class="jobs-panel" :bordered="false">
        <NSpace vertical :size="16">
          <NSpace class="card-heading" align="center" justify="space-between">
            <NH2>任务记录（{{ jobs.length }}）</NH2>
            <NSpace align="center">
              <NPopconfirm @positive-click="clearAllJobs">
                <template #trigger>
                  <NButton
                    size="small"
                    type="error"
                    secondary
                    :disabled="Boolean(activeJob)"
                    :loading="clearMutation.isPending.value"
                  >
                    清除所有
                  </NButton>
                </template>
                将删除全部已结束任务记录，此操作不可恢复。
              </NPopconfirm>
            </NSpace>
          </NSpace>
        <NDataTable
          v-if="jobs.length"
          size="small"
          :columns="jobColumns"
          :data="jobs"
          :row-key="(job: Job) => job.id"
          :max-height="480"
          :bordered="false"
          :bottom-bordered="false"
          :single-line="false"
          :pagination="false"
        />
        <NEmpty v-else description="还没有更新任务" />
        </NSpace>
      </NCard>

    </template>

    <NDrawer
      :show="Boolean(debugJob)"
      class="job-detail-drawer"
      placement="right"
      width="min(1180px, 96vw)"
      @update:show="(show: boolean) => { if (!show) closeJobDetail(); }"
    >
      <NDrawerContent
        :title="
          debugJob
            ? `${instrumentLabel(debugJob)} · 任务 #${debugJob.id}`
            : '任务详情'
        "
        closable
      >
        <div v-if="debugJob" class="job-detail-dialog">
          <section class="job-detail-overview">
          <div class="job-detail-heading">
            <div>
              <NText strong class="job-detail-type">
                {{ jobTypeLabel(debugJob) }}
              </NText>
              <NTag
                v-if="debugJob.job_type === 'valuation_refresh'"
                size="small"
                type="info"
                :bordered="false"
              >
                AI
              </NTag>
            </div>
            <NSpace :size="8">
              <NButton
                v-if="isResumableValuation(debugJob)"
                size="small"
                secondary
                type="primary"
                :loading="
                  resumeMutation.isPending.value
                  && resumeMutation.variables.value === debugJob.id
                "
                :aria-label="`重新开始任务 #${debugJob.id}`"
                @click="resumeDebugJob"
              >
                重新开始
              </NButton>
              <NButton
                size="small"
                quaternary
                type="error"
                :aria-label="`删除任务 #${debugJob.id}`"
                @click="deleteDebugJob"
              >
                <template #icon>
                  <NIcon :component="TrashOutline" />
                </template>
                删除
              </NButton>
            </NSpace>
          </div>

          <div class="job-detail-meta-grid">
            <div>
              <span>任务状态</span>
              <strong>
                <NTag
                  size="small"
                  :type="jobStatusType(debugJob.status)"
                  :bordered="false"
                >
                  {{ jobStatusLabel(debugJob.status) }}
                </NTag>
              </strong>
            </div>
            <div>
              <span>当前阶段</span>
              <strong>{{ detailPhaseLabel(debugJob) }}</strong>
            </div>
            <div>
              <span>触发方式</span>
              <strong>{{ triggerLabel(debugJob) }}</strong>
            </div>
            <div>
              <span>开始时间</span>
              <strong>{{ formatDateTime(debugJob.started_at ?? debugJob.created_at) }}</strong>
            </div>
            <div>
              <span>本次耗时</span>
              <strong :data-job-duration="debugJob.id">
                {{ detailDuration(debugJob) }}
              </strong>
            </div>
            <div v-if="debugJob.job_type === 'market_refresh'">
              <span>行情写入</span>
              <strong>{{ quoteWriteLabel(debugJob) }}</strong>
            </div>
          </div>
          </section>

          <JobDebugPanel :job-id="debugJob.id" />
        </div>
      </NDrawerContent>
    </NDrawer>

    <NModal
      :show="Boolean(deleteJobTarget)"
      preset="card"
      title="确认删除任务"
      :bordered="false"
      :mask-closable="!deleteJobMutation.isPending.value"
      :close-on-esc="!deleteJobMutation.isPending.value"
      :closable="!deleteJobMutation.isPending.value"
      style="width: min(520px, 92vw)"
      @update:show="(show: boolean) => { if (!show) closeDeleteJob(); }"
    >
      <NSpace v-if="deleteJobTarget" vertical :size="14">
        <NText>
          将删除任务 #{{ deleteJobTarget.id }} ·
          {{ instrumentLabel(deleteJobTarget) }}。
        </NText>
        <NAlert
          v-if="['queued', 'running'].includes(deleteJobTarget.status)"
          type="warning"
          title="任务正在执行"
          :bordered="false"
        >
          确认后会请求取消当前任务并删除任务记录。此操作不可恢复。
        </NAlert>
        <NText type="error" strong>此操作不可恢复，确定永久删除吗？</NText>
      </NSpace>
      <template #footer>
        <NSpace justify="end">
          <NButton
            :disabled="deleteJobMutation.isPending.value"
            @click="closeDeleteJob"
          >
            取消
          </NButton>
          <NButton
            type="error"
            :loading="deleteJobMutation.isPending.value"
            @click="confirmDeleteJob"
          >
            确认删除
          </NButton>
        </NSpace>
      </template>
    </NModal>
  </div>
</template>
