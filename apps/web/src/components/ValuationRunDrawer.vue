<script setup lang="ts">
import { useQuery } from "@tanstack/vue-query";
import {
  NAlert,
  NCard,
  NCode,
  NDrawer,
  NDrawerContent,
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
  NButton,
} from "naive-ui";
import { computed, ref } from "vue";

import { fetchValuationRun } from "@/api/client";
import AskCodexDrawer from "@/components/AskCodexDrawer.vue";
import MathFormula from "@/components/MathFormula.vue";
import { formatDate, formatDateTime } from "@/lib/format";

const props = defineProps<{
  show: boolean;
  runId: string | null;
}>();
const emit = defineEmits<{
  "update:show": [value: boolean];
}>();

const activeTab = ref("evidence");
const filter = ref("");
const askOpen = ref(false);
const askRefs = ref<string[]>([]);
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
  enabled: computed(() => props.show && Boolean(props.runId)),
});
const riskItems = computed(() => {
  const risks = query.data.value?.card?.risks;
  return Array.isArray(risks) ? risks.map((risk) => String(risk)) : [];
});

const statusType = computed<"success" | "warning" | "error" | "info">(() => {
  const status = query.data.value?.status;
  if (status === "published" || status === "awaiting_review") return "success";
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

function askAbout(refs: string[]): void {
  askRefs.value = refs.filter(Boolean);
  askOpen.value = true;
}

function formulaRefs(modelId: string, nodes: Array<Record<string, unknown>>): string[] {
  return [
    `model:${modelId}`,
    ...nodes
      .slice(0, 2)
      .map((node) => `node:${text(node.node_id)}`),
  ];
}
</script>

<template>
  <NDrawer
    :show="show"
    :width="720"
    placement="right"
    @update:show="emit('update:show', $event)"
  >
    <NDrawerContent title="运行证据与计算链" closable>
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
          title="本次运行不可作为估值结果重放"
        >
          {{ query.data.value.error_message || query.data.value.audit_boundary }}
        </NAlert>
        <NAlert
          v-if="query.data.value.previous_version_available"
          type="info"
          title="上一版仍可作为历史审计对象"
        >
          {{ query.data.value.previous_published_run_id }}
        </NAlert>

        <NCard size="small">
          <NSpace vertical :size="8">
            <NSpace align="center" justify="space-between">
              <NText strong>{{ query.data.value.instrument_name }}</NText>
              <NTag :type="statusType" :bordered="false">
                {{ query.data.value.status }} · {{ query.data.value.stage }}
              </NTag>
            </NSpace>
            <NText depth="3">
              {{ query.data.value.run_id }} · 估值日
              {{ formatDate(query.data.value.analysis_date) }}
            </NText>
            <NText depth="3">{{ query.data.value.audit_boundary }}</NText>
            <NButton
              size="small"
              secondary
              type="primary"
              :disabled="!query.data.value.replayable"
              @click="askAbout([])"
            >
              问 Codex：解释当前结果
            </NButton>
            <NAlert
              v-if="query.data.value.error_code"
              :type="query.data.value.status === 'failed' ? 'error' : 'warning'"
              :title="query.data.value.error_code"
            >
              {{ query.data.value.error_message }}
            </NAlert>
          </NSpace>
        </NCard>

        <NTabs v-model:value="activeTab" type="line">
          <NTabPane name="evidence" tab="证据链">
            <NSpace vertical :size="12">
              <NInput v-model:value="filter" clearable placeholder="过滤 fact / metric / snapshot" />
              <NCard size="small" title="事实">
                <NEmpty v-if="!query.data.value.facts.length" size="small" description="没有匹配事实" />
                <NList v-else>
                  <NListItem v-for="item in query.data.value.facts" :key="text(item.fact_id)">
                    <NSpace vertical :size="3">
                      <NSpace align="center" justify="space-between">
                        <NText strong>{{ itemTitle(item as Record<string, unknown>) }}</NText>
                        <NSpace :size="4">
                          <NTag size="small" :bordered="false">{{ text(item.quality_status) }}</NTag>
                          <NButton
                            size="tiny"
                            quaternary
                            type="primary"
                            @click="askAbout([String(item.fact_id)])"
                          >
                            问 Codex
                          </NButton>
                        </NSpace>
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

          <NTabPane name="calculation" tab="计算链">
            <NSpace vertical :size="12">
              <NInput v-model:value="filter" clearable placeholder="过滤模型 ID" />
              <NCard
                v-for="formula in query.data.value.formula_cards"
                :key="formula.model_id"
                size="small"
              >
                <NSpace vertical :size="8">
                  <NSpace align="center" justify="space-between">
                    <NText strong>{{ formula.model_id }}</NText>
                    <NSpace :size="4">
                      <NTag size="small" :bordered="false">
                        {{ formula.formula_id }} · {{ formula.model_version }}
                      </NTag>
                      <NButton
                        size="tiny"
                        quaternary
                        type="primary"
                        @click="askAbout(formulaRefs(formula.model_id, formula.nodes))"
                      >
                        问 Codex
                      </NButton>
                    </NSpace>
                  </NSpace>
                  <MathFormula :latex="formula.latex" display-mode />
                  <NText depth="2">{{ formula.description }}</NText>
                  <NCode :code="formula.substitution" :word-wrap="true" />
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
                    <NSpace align="center" justify="space-between">
                      <NText>
                        <strong>{{ text(item.key) }}</strong>
                        = {{ text(item.value) }} {{ text(item.unit) }} ·
                        {{ text(item.reason) }}
                      </NText>
                      <NButton
                        size="tiny"
                        quaternary
                        type="primary"
                        @click="askAbout([`assumption:${text(item.key)}`])"
                      >
                        问 Codex
                      </NButton>
                    </NSpace>
                  </NListItem>
                </NList>
              </NCard>
              <NCard size="small" title="风险判断">
                <NList>
                  <NListItem
                    v-for="(risk, index) in riskItems"
                    :key="risk"
                  >
                    <NSpace align="center" justify="space-between">
                      <NText>{{ risk }}</NText>
                      <NButton
                        size="tiny"
                        quaternary
                        type="primary"
                        @click="askAbout([`judgment:risk:${index}`])"
                      >
                        问 Codex
                      </NButton>
                    </NSpace>
                  </NListItem>
                </NList>
              </NCard>
            </NSpace>
          </NTabPane>

          <NTabPane name="lineage" tab="血缘与诊断">
            <NSpace vertical :size="12">
              <NCard size="small" title="产物哈希">
                <NCode
                  :code="JSON.stringify(query.data.value.artifacts, null, 2)"
                  :word-wrap="true"
                />
              </NCard>
              <NCard
                v-if="query.data.value.blocking_errors.length"
                size="small"
                title="阻塞错误"
              >
                <NAlert
                  v-for="item in query.data.value.blocking_errors"
                  :key="text(item.error_code)"
                  type="warning"
                  :title="text(item.error_code)"
                >
                  {{ text(item.message) }}
                </NAlert>
              </NCard>
              <NCard size="small" title="Attempt 链">
                <NEmpty
                  v-if="!query.data.value.attempt_chain.length"
                  size="small"
                  description="无请求审计记录"
                />
                <NList v-else>
                  <NListItem v-for="item in query.data.value.attempt_chain" :key="text(item.attempt_id)">
                    <NText>
                      #{{ text(item.attempt_number) }} {{ text(item.provider) }} /
                      {{ text(item.adapter_id) }} · {{ text(item.outcome) }}
                    </NText>
                    <NText depth="3"> · {{ text(item.error_code) }}</NText>
                  </NListItem>
                </NList>
              </NCard>
              <NCard size="small" title="运行时间">
                <NText depth="3">
                  {{ formatDateTime(String(query.data.value.analysis_date)) }}
                  · 数据库记录 {{ text(query.data.value.database_id) }}
                </NText>
              </NCard>
            </NSpace>
          </NTabPane>
        </NTabs>
      </NSpace>
      <AskCodexDrawer
        v-model:show="askOpen"
        :instrument-id="query.data.value?.instrument_id ?? 0"
        :run-id="query.data.value?.run_id ?? null"
        :selected-refs="askRefs"
      />
    </NDrawerContent>
  </NDrawer>
</template>

<style scoped>
.run-loading {
  display: flex;
  gap: 12px;
  align-items: center;
  padding: 40px 0;
}
</style>
