<script setup lang="ts">
import { useMutation, useQuery, useQueryClient } from "@tanstack/vue-query";
import {
  ChevronBackOutline,
  CloudDownloadOutline,
  RefreshOutline,
} from "@vicons/ionicons5";
import {
  NAlert,
  NButton,
  NCard,
  NEllipsis,
  NGrid,
  NGridItem,
  NH1,
  NIcon,
  NList,
  NListItem,
  NSpace,
  NSpin,
  NStatistic,
  NTag,
  NText,
  useMessage,
} from "naive-ui";
import { computed, onBeforeUnmount, ref, watch, watchEffect } from "vue";
import { useRoute, useRouter } from "vue-router";

import {
  fetchJobs,
  fetchValuation,
  requestInstrumentDataRefresh,
  requestRevaluation,
} from "@/api/client";
import type { ProfileCode } from "@/api/types";
import AskCodexFloating from "@/components/AskCodexFloating.vue";
import ReportDetailSections from "@/components/ReportDetailSections.vue";
import ValuationAssumptionEditor from "@/components/ValuationAssumptionEditor.vue";
import {
  formatDate,
  formatMoney,
  formatMoneyRange,
  formatNumber,
  formatPercent,
  industryLabel,
  marketLabels,
} from "@/lib/format";
import { cleanReportNarrative } from "@/lib/report-detail";
import { routeDocumentTitle, valuationDocumentTitle } from "@/lib/page-title";

const props = defineProps<{
  valuationMarketId: number;
  profile: ProfileCode;
}>();
const emit = defineEmits<{
  close: [];
}>();

const queryClient = useQueryClient();
const route = useRoute();
const router = useRouter();
const message = useMessage();
const activeId = ref(props.valuationMarketId);
const pendingRevaluationJobId = ref<number | null>(null);
const valuationId = computed(() => activeId.value);
const profile = computed(() => props.profile);

watch(
  () => props.valuationMarketId,
  (value) => {
    activeId.value = value;
  },
);

const query = useQuery({
  queryKey: computed(() => ["valuation", valuationId.value, profile.value]),
  queryFn: () => fetchValuation(valuationId.value, profile.value),
  enabled: computed(() => Number.isFinite(valuationId.value)),
  refetchInterval: 10_000,
});
const revaluationMutation = useMutation({
  mutationFn: (instrumentId: number) => requestRevaluation(instrumentId),
  onSuccess: async (job) => {
    pendingRevaluationJobId.value = job.id;
    await queryClient.invalidateQueries({ queryKey: ["jobs"] });
    message.success("重新估值任务已加入队列，完成后面板会自动刷新");
  },
  onError: (error: Error) => {
    message.error(error.message || "重新估值任务创建失败");
  },
});
const pendingJobQuery = useQuery({
  queryKey: ["jobs"],
  queryFn: fetchJobs,
  enabled: computed(() => pendingRevaluationJobId.value !== null),
  refetchInterval: computed(() =>
    pendingRevaluationJobId.value !== null ? 2_000 : false,
  ),
});
const dataRefreshMutation = useMutation({
  mutationFn: (instrumentId: number) =>
    requestInstrumentDataRefresh(instrumentId),
  onSuccess: async () => {
    await queryClient.invalidateQueries({ queryKey: ["jobs"] });
    message.success("数据更新任务已加入队列，当前估值暂不改变");
  },
  onError: (error: Error) => {
    message.error(error.message || "数据更新任务创建失败");
  },
});

watchEffect(() => {
  const valuation = query.data.value;
  document.title = valuation
    ? valuationDocumentTitle(valuation.name, valuation.market)
    : routeDocumentTitle(route);
});

onBeforeUnmount(() => {
  document.title = routeDocumentTitle(route);
});

watch(
  () => query.data.value?.latest_valuation_market_id,
  async (latestId) => {
    if (
      latestId
      && latestId !== activeId.value
      && route.name === "valuation"
    ) {
      activeId.value = latestId;
      await router.replace({
        name: "valuation",
        params: { id: String(latestId) },
        query: route.query,
      });
    }
  },
  { immediate: true },
);

watch(
  () => {
    const jobId = pendingRevaluationJobId.value;
    if (jobId === null) return null;
    return (
      pendingJobQuery.data.value?.items.find((item) => item.id === jobId)
      ?? null
    );
  },
  async (job) => {
    if (
      !job
      || !["succeeded", "failed", "blocked", "partial", "cancelled"].includes(
        job.status,
      )
    ) {
      return;
    }
    pendingRevaluationJobId.value = null;
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["valuation"] }),
      queryClient.invalidateQueries({ queryKey: ["ranking"] }),
      queryClient.invalidateQueries({ queryKey: ["jobs"] }),
    ]);
    if (job.status === "succeeded") {
      message.success("重新估值已完成，面板已刷新");
    } else {
      message.error(job.error || "重新估值未完成，请查看任务详情");
    }
  },
);

const bandType = (band: string): "success" | "info" | "warning" | "error" => {
  if (band === "S") return "success";
  if (band === "A") return "info";
  if (band === "B") return "warning";
  return "error";
};

const kpis = computed(() => {
  const data = query.data.value;
  if (!data) return [];
  return [
    { label: "现价", value: formatMoney(data.price, data.currency) },
    {
      label: "合理区间",
      value: formatMoneyRange(data.fair_low, data.fair_high, data.currency),
    },
    { label: "中性目标价", value: formatMoney(data.fair_mid, data.currency) },
    {
      label: "正常化 PE / PB",
      value: `${formatNumber(data.valuation.pe)} / ${formatNumber(data.valuation.pb)}`,
    },
    { label: "税后股息率", value: formatPercent(data.valuation.dividend_yield_after_tax) },
  ];
});

const reportSections = computed(() => query.data.value?.report_detail.sections ?? []);
const companyIntro = computed(() => {
  const business = reportSections.value.find(
    (section) => section.role === "business",
  );
  const paragraph = business?.blocks.find((block) => block.type === "paragraph");
  return typeof paragraph?.text === "string"
    ? cleanReportNarrative(paragraph.text)
    : "";
});
const valuationRunId = computed(() => query.data.value?.valuation_run_id ?? null);
</script>

<template>
  <div class="detail-panel">
    <div class="detail-backbar">
      <NButton
        text
        class="back-link"
        aria-label="返回排名"
        @click="emit('close')"
      >
        <span class="back-link-content">
          <NIcon :component="ChevronBackOutline" :size="22" aria-hidden="true" />
          <span>返回排名</span>
        </span>
      </NButton>
    </div>

    <div v-if="query.isPending.value" class="loading-state">
      <NSpin size="large" />
      <span>正在展开估值分析…</span>
    </div>
    <NAlert v-else-if="query.isError.value" type="error" title="无法读取估值详情">
      <NSpace align="center" justify="space-between">
        <span>{{ query.error.value?.message }}</span>
        <NButton size="small" @click="query.refetch()">重试</NButton>
      </NSpace>
    </NAlert>

    <NSpace v-else-if="query.data.value" vertical :size="20">
      <header class="detail-hero">
        <div class="detail-identity">
          <NSpace :size="8" :wrap="true">
            <NTag :bordered="false">
              {{ industryLabel(query.data.value.industry) }}
            </NTag>
            <NTag :bordered="false">{{ query.data.value.cycle.stage }}</NTag>
          </NSpace>
          <div class="detail-title">
            <NH1>{{ query.data.value.name }}</NH1>
            <NTag :bordered="false">
              {{ marketLabels[query.data.value.market] ?? query.data.value.market }}
            </NTag>
            <NText depth="3">{{ query.data.value.code }}</NText>
          </div>
          <NEllipsis
            class="detail-thesis"
            :line-clamp="3"
            :tooltip="{ width: 620 }"
          >
            {{ cleanReportNarrative(query.data.value.conclusion.summary) }}
          </NEllipsis>
          <NEllipsis
            v-if="companyIntro"
            class="detail-company-intro"
            :line-clamp="3"
            :tooltip="{ width: 620 }"
          >
            {{ companyIntro }}
          </NEllipsis>
        </div>
        <NCard class="verdict-panel" size="small">
          <NText depth="3">结论</NText>
          <strong>{{ query.data.value.verdict }}</strong>
          <NSpace class="verdict-meta" align="center">
            <NTag
              v-if="query.data.value.quality.score !== null"
              :type="bandType(query.data.value.score.band)"
              :bordered="false"
            >
              {{ query.data.value.score.band }} 档
            </NTag>
            <NTag v-else type="warning" :bordered="false">质量待评级</NTag>
            <NText depth="2">
              <template v-if="query.data.value.quality.score !== null">
                综合 {{ formatNumber(query.data.value.score.total, 1) }} ·
              </template>
              <template v-else>不进入排名 ·</template>
              置信 {{ query.data.value.conclusion.confidence }}
            </NText>
          </NSpace>
          <NText depth="3">
            估值 {{ formatDate(query.data.value.analysis_date) }} · 行情
            {{ formatDate(query.data.value.price_date) }} · 较中枢
            {{ formatPercent(query.data.value.effective_safety_margin_pct) }}
          </NText>
          <NGrid cols="2" :x-gap="8" class="valuation-actions">
            <NGridItem>
              <NButton
                block
                secondary
                :loading="dataRefreshMutation.isPending.value"
                @click="
                  dataRefreshMutation.mutate(query.data.value.instrument_id)
                "
              >
                <template #icon>
                  <NIcon :component="CloudDownloadOutline" />
                </template>
                更新数据
              </NButton>
            </NGridItem>
            <NGridItem>
              <NButton
                block
                secondary
                type="primary"
                :loading="revaluationMutation.isPending.value"
                @click="
                  revaluationMutation.mutate(query.data.value.instrument_id)
                "
              >
                <template #icon>
                  <NIcon :component="RefreshOutline" />
                </template>
                重新估值
              </NButton>
            </NGridItem>
          </NGrid>
          <NText depth="3" class="valuation-action-hint">
            更新数据不会改变当前估值；重新估值会自动补取缺失数据，数据不完整时最多重试两次后重算。
          </NText>
        </NCard>
      </header>

      <NGrid responsive="screen" cols="1 s:2 m:3 l:5" :x-gap="16" :y-gap="16">
        <NGridItem v-for="kpi in kpis" :key="kpi.label">
          <NCard size="small">
            <NStatistic :label="kpi.label" :value="kpi.value" />
          </NCard>
        </NGridItem>
      </NGrid>

      <ReportDetailSections
        v-if="reportSections.length"
        :sections="reportSections"
        :market="query.data.value.market"
      />
      <NAlert v-else type="warning" title="暂无结构化章节">
        该报告尚未完成结构化迁移，请重新运行估值或导入最新数据卡。
      </NAlert>

      <NCard v-if="query.data.value.missing.length">
        <NSpace vertical :size="12">
          <NText strong>结构化数据缺口</NText>
          <NList>
            <NListItem v-for="item in query.data.value.missing" :key="item">{{ item }}</NListItem>
          </NList>
        </NSpace>
      </NCard>

      <ValuationAssumptionEditor
        :valuation-market-id="query.data.value.valuation_market_id"
      />
    </NSpace>
    <AskCodexFloating
      v-if="query.data.value"
      :instrument-id="query.data.value.instrument_id"
      :instrument-name="query.data.value.name"
      :run-id="valuationRunId"
    />
  </div>
</template>

<style scoped>
.back-link-content {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  line-height: 1;
}
</style>
