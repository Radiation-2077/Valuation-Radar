<script setup lang="ts">
import { useQuery } from "@tanstack/vue-query";
import {
  NAlert,
  NCard,
  NEmpty,
  NInput,
  NList,
  NListItem,
  NSpace,
  NSpin,
  NTabPane,
  NTabs,
  NTag,
  NText,
} from "naive-ui";
import { computed, ref } from "vue";

import { fetchValuationRun } from "@/api/client";
import MathFormula from "@/components/MathFormula.vue";
import { formatDate } from "@/lib/format";

const props = defineProps<{
  runId: string | null;
}>();

const activeTab = ref("evidence");
const filter = ref("");
const query = useQuery({
  queryKey: computed(() => [
    "valuation-run",
    props.runId,
    activeTab.value,
    filter.value,
  ]),
  queryFn: () =>
    fetchValuationRun(props.runId ?? "", {
      factId: activeTab.value === "evidence" ? filter.value || undefined : undefined,
      metricId: activeTab.value === "evidence" ? filter.value || undefined : undefined,
      modelId: activeTab.value === "calculation" ? filter.value || undefined : undefined,
    }),
  enabled: computed(() => Boolean(props.runId)),
});
const riskItems = computed(() => {
  const risks = query.data.value?.card?.risks;
  return Array.isArray(risks) ? risks.map((risk) => String(risk)) : [];
});

const statusType = computed<"success" | "warning" | "error" | "info">(() => {
  const status = query.data.value?.status;
  if (status === "published") return "success";
  if (status === "blocked" || status === "partial") return "warning";
  if (status === "failed") return "error";
  return "info";
});

function text(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "number") return Number.isInteger(value) ? String(value) : value.toFixed(4);
  if (typeof value === "string") return value;
  return JSON.stringify(value);
}

function itemTitle(item: Record<string, unknown>): string {
  return text(
    item.metric_code ??
      item.metric_id ??
      item.fact_id ??
      item.snapshot_id ??
      item.attempt_id ??
      item.error_code ??
      item.key ??
      "记录",
  );
}

function runStatusLabel(status: string): string {
  const labels: Record<string, string> = {
    initialized: "已初始化",
    running: "执行中",
    published: "已发布",
    blocked: "受阻",
    failed: "失败",
    cancelled: "已取消",
  };
  return labels[status] ?? status;
}

function runStageLabel(stage: string): string {
  const labels: Record<string, string> = {
    initialized: "初始化",
    collecting: "采集证据",
    packet_ready: "输入包就绪",
    judging: "AI 判断",
    modeling: "模型计算",
    card_ready: "数据卡就绪",
    card_completed: "数据卡完成",
    published: "已发布",
    blocked: "受阻",
    failed: "失败",
  };
  return labels[stage] ?? stage;
}

function runStateText(status: string, stage: string): string {
  const statusLabel = runStatusLabel(status);
  const stageLabel = runStageLabel(stage);
  return statusLabel === stageLabel ? statusLabel : `${statusLabel} · ${stageLabel}`;
}

</script>

<template>
  <section class="run-evidence-section">
    <div class="run-evidence-heading">
      <NText strong>估值依据与计算过程</NText>
    </div>
      <div v-if="query.isPending.value" class="run-loading">
        <NSpin />
        <NText depth="3">正在校验发布包与模型链…</NText>
      </div>
      <NAlert v-else-if="query.isError.value" type="error" title="无法读取运行记录">
        {{ query.error.value?.message }}
      </NAlert>
      <NSpace v-else-if="query.data.value" vertical :size="16">
        <NAlert
          v-if="!query.data.value.replayable"
          type="warning"
          title="本次估值产物不完整"
        >
          {{ query.data.value.error_message || "缺少完整数据，暂时无法复算。" }}
        </NAlert>

        <NCard size="small">
          <NSpace vertical :size="8">
            <NSpace align="center" justify="space-between">
              <NText strong>{{ query.data.value.instrument_name }}</NText>
              <NTag :type="statusType" :bordered="false">
                {{
                  runStateText(
                    query.data.value.status,
                    query.data.value.stage,
                  )
                }}
              </NTag>
            </NSpace>
            <NText depth="3">
              估值日期：{{ formatDate(query.data.value.analysis_date) }}
            </NText>
            <NAlert
              v-if="query.data.value.error_code"
              :type="query.data.value.status === 'failed' ? 'error' : 'warning'"
              title="本次估值未完成"
            >
              {{ query.data.value.error_message }}
            </NAlert>
          </NSpace>
        </NCard>

        <NTabs v-model:value="activeTab" type="line">
          <NTabPane name="evidence" tab="数据依据">
            <NSpace vertical :size="12">
              <NInput v-model:value="filter" clearable placeholder="搜索数据名称或编号" />
              <NCard size="small" title="事实">
                <NEmpty v-if="!query.data.value.facts.length" size="small" description="没有匹配事实" />
                <NList v-else>
                  <NListItem v-for="item in query.data.value.facts" :key="text(item.fact_id)">
                    <NSpace vertical :size="3">
                      <NSpace align="center" justify="space-between">
                        <NText strong>{{ itemTitle(item as Record<string, unknown>) }}</NText>
                        <NTag size="small" :bordered="false">{{ text(item.quality_status) }}</NTag>
                      </NSpace>
                      <NText depth="3">
                        {{ text(item.value) }} {{ text(item.unit) }} · 可用
                        {{ formatDate(String(item.available_at)) }} ·
                        {{ text(item.source_snapshot_id) }}
                      </NText>
                    </NSpace>
                  </NListItem>
                </NList>
              </NCard>
              <NCard size="small" title="衍生指标">
                <NList>
                  <NListItem v-for="item in query.data.value.metrics" :key="text(item.metric_id)">
                    <NText>
                      {{ text(item.metric_code) }} = {{ text(item.value) }} {{ text(item.unit) }}
                    </NText>
                    <NText depth="3"> · {{ text(item.formula_id) }}</NText>
                  </NListItem>
                </NList>
              </NCard>
              <NCard size="small" title="来源快照">
                <NList>
                  <NListItem v-for="item in query.data.value.source_snapshots" :key="text(item.snapshot_id)">
                    <NText>{{ text(item.snapshot_id) }} · {{ text(item.provider) }}</NText>
                    <NText depth="3"> · 可用 {{ text(item.available_at) }}</NText>
                  </NListItem>
                </NList>
              </NCard>
            </NSpace>
          </NTabPane>

          <NTabPane name="calculation" tab="计算过程">
            <NSpace vertical :size="12">
              <NInput v-model:value="filter" clearable placeholder="搜索模型名称" />
              <NCard
                v-for="formula in query.data.value.formula_cards"
                :key="formula.model_id"
                size="small"
              >
                <NSpace vertical :size="8">
                  <NSpace align="center" justify="space-between">
                    <NText strong>{{ formula.model_id }}</NText>
                    <NTag size="small" :bordered="false">
                      {{ formula.formula_id }} · {{ formula.model_version }}
                    </NTag>
                  </NSpace>
                  <MathFormula :latex="formula.latex" display-mode />
                  <NText depth="2">{{ formula.description }}</NText>
                  <pre class="formula-substitution">{{ formula.substitution }}</pre>
                  <NText depth="3">
                    输入：{{ Object.keys(formula.inputs).join("、") || "参数型模型" }}
                  </NText>
                  <NText depth="3">
                    节点：{{ formula.nodes.map((node) => text(node.node_id)).join(" → ") }}
                  </NText>
                </NSpace>
              </NCard>
              <NCard size="small" title="假设">
                <NList>
                  <NListItem v-for="item in query.data.value.assumptions" :key="text(item.key)">
                    <NText>
                      <strong>{{ text(item.key) }}</strong>
                      = {{ text(item.value) }} {{ text(item.unit) }} ·
                      {{ text(item.reason) }}
                    </NText>
                  </NListItem>
                </NList>
              </NCard>
              <NCard size="small" title="风险判断">
                <NList>
                  <NListItem
                    v-for="risk in riskItems"
                    :key="risk"
                  >
                    <NText>{{ risk }}</NText>
                  </NListItem>
                </NList>
              </NCard>
            </NSpace>
          </NTabPane>

        </NTabs>
      </NSpace>
  </section>
</template>

<style scoped>
.run-evidence-section {
  display: grid;
  gap: 14px;
  padding-top: 2px;
}

.run-evidence-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.run-loading {
  display: flex;
  gap: 12px;
  align-items: center;
  padding: 40px 0;
}

.formula-substitution {
  margin: 0;
  padding: 10px 12px;
  overflow-x: auto;
  color: var(--ui-text-strong);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
  line-height: 1.6;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  background: var(--ui-table-surface);
  border: 1px solid var(--ui-line);
  border-radius: var(--radius-xs);
}
</style>
