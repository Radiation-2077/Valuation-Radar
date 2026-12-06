<script setup lang="ts">
import { useMutation, useQuery } from "@tanstack/vue-query";
import {
  NAlert,
  NButton,
  NCard,
  NGrid,
  NGridItem,
  NH2,
  NInputNumber,
  NSpace,
  NSpin,
  NTag,
  NText,
} from "naive-ui";
import { computed, onBeforeUnmount, reactive, watch } from "vue";

import { simulateValuationAssumptions } from "@/api/client";
import type { AssumptionControl } from "@/api/types";
import { formatMoney, formatPercent } from "@/lib/format";

const props = defineProps<{
  valuationMarketId: number;
}>();

const baseQuery = useQuery({
  queryKey: computed(() => ["valuation-assumptions", props.valuationMarketId]),
  queryFn: () => simulateValuationAssumptions(props.valuationMarketId, {}),
});
const values = reactive<Record<string, number>>({});
const defaults = reactive<Record<string, number>>({});
let timer: ReturnType<typeof setTimeout> | undefined;

watch(
  () => baseQuery.data.value,
  (data) => {
    if (!data) return;
    for (const item of data.assumptions) {
      values[item.key] = item.value;
      defaults[item.key] = item.value;
    }
  },
  { immediate: true },
);

const simulation = useMutation({
  mutationFn: (overrides: Record<string, number>) =>
    simulateValuationAssumptions(props.valuationMarketId, overrides),
});

const controls = computed<AssumptionControl[]>(
  () => baseQuery.data.value?.assumptions ?? [],
);
const modelControls = computed(() =>
  controls.value.filter((item) => item.group === "model"),
);
const commonControls = computed(() =>
  controls.value.filter((item) => item.group !== "model"),
);
const result = computed(
  () => simulation.data.value ?? baseQuery.data.value,
);
const changed = computed(() =>
  controls.value.some((item) => values[item.key] !== defaults[item.key]),
);
const error = computed(
  () => baseQuery.error.value?.message ?? simulation.error.value?.message ?? "",
);

function queueSimulation() {
  if (timer) clearTimeout(timer);
  timer = setTimeout(runSimulation, 450);
}

function runSimulation() {
  const overrides = Object.fromEntries(
    controls.value
      .filter((item) => values[item.key] !== defaults[item.key])
      .map((item) => [item.key, values[item.key]]),
  );
  simulation.mutate(overrides);
}

function resetDefaults() {
  for (const item of controls.value) {
    values[item.key] = defaults[item.key];
  }
  simulation.mutate({});
}

onBeforeUnmount(() => {
  if (timer) clearTimeout(timer);
});
</script>

<template>
  <NCard class="assumption-editor" :bordered="false">
    <NSpace vertical :size="14">
      <NSpace class="assumption-heading" align="center" justify="space-between">
        <NSpace align="center">
          <NH2>估值假设模拟</NH2>
          <NTag size="small" :bordered="false" type="info">不发布</NTag>
          <NTag
            v-if="result?.model_labels.length"
            size="small"
            :bordered="false"
          >
            模型：{{ result.model_labels.join(" / ") }}
          </NTag>
        </NSpace>
        <NButton
          size="small"
          secondary
          :disabled="!changed"
          @click="resetDefaults"
        >
          恢复默认
        </NButton>
      </NSpace>

      <NText depth="3">
        修改任一参数后自动重跑确定性模型与结论；当前值来自已发布运行，不会覆盖榜单。
      </NText>

      <NSpin :show="baseQuery.isPending.value || simulation.isPending.value">
        <NSpace vertical :size="14">
          <template v-if="modelControls.length">
            <NText strong>模型参数</NText>
            <NGrid responsive="screen" cols="1 s:2 m:3" :x-gap="12" :y-gap="12">
              <NGridItem v-for="item in modelControls" :key="item.key">
                <NCard size="small" class="assumption-control">
                  <NSpace vertical :size="6">
                    <NSpace align="center" justify="space-between">
                      <NText depth="3">{{ item.label }}</NText>
                      <NTag v-if="item.model_label" size="tiny" :bordered="false">
                        {{ item.model_label }}
                      </NTag>
                    </NSpace>
                    <NInputNumber
                      v-model:value="values[item.key]"
                      size="small"
                      :min="item.minimum"
                      :max="item.maximum"
                      :step="item.step"
                      :show-button="false"
                      @update:value="queueSimulation"
                    >
                      <template #suffix>{{ item.unit }}</template>
                    </NInputNumber>
                    <NText depth="3" class="assumption-reason">
                      {{ item.reason }}
                    </NText>
                  </NSpace>
                </NCard>
              </NGridItem>
            </NGrid>
          </template>

          <template v-if="commonControls.length">
            <NText strong>收益与风险参数</NText>
            <NGrid responsive="screen" cols="1 s:2 m:3" :x-gap="12" :y-gap="12">
              <NGridItem v-for="item in commonControls" :key="item.key">
                <NCard size="small" class="assumption-control">
                  <NSpace vertical :size="6">
                    <NText depth="3">{{ item.label }}</NText>
                    <NInputNumber
                      v-model:value="values[item.key]"
                      size="small"
                      :min="item.minimum"
                      :max="item.maximum"
                      :step="item.step"
                      :show-button="false"
                      @update:value="queueSimulation"
                    >
                      <template #suffix>{{ item.unit }}</template>
                    </NInputNumber>
                    <NText depth="3" class="assumption-reason">
                      {{ item.reason }}
                    </NText>
                  </NSpace>
                </NCard>
              </NGridItem>
            </NGrid>
          </template>
        </NSpace>
      </NSpin>

      <NAlert v-if="error" type="error" title="参数无法推导">
        {{ error }}
      </NAlert>

      <NCard v-if="result" size="small" class="simulation-result">
        <NGrid responsive="screen" cols="1 s:2 m:4" :x-gap="18" :y-gap="12">
          <NGridItem>
            <NText depth="3">合理区间</NText>
            <strong>
              {{ formatMoney(result.simulated.fair_low, result.currency) }} –
              {{ formatMoney(result.simulated.fair_high, result.currency) }}
            </strong>
          </NGridItem>
          <NGridItem>
            <NText depth="3">中性目标</NText>
            <strong>{{ formatMoney(result.simulated.fair_mid, result.currency) }}</strong>
          </NGridItem>
          <NGridItem>
            <NText depth="3">安全边际</NText>
            <strong>{{ formatPercent(result.simulated.safety_margin_pct) }}</strong>
          </NGridItem>
          <NGridItem>
            <NText depth="3">推导结论</NText>
            <strong>{{ result.simulated.verdict.label }}</strong>
          </NGridItem>
        </NGrid>
        <NText class="simulation-summary">{{ result.conclusion.summary }}</NText>
      </NCard>
    </NSpace>
  </NCard>
</template>

<style scoped>
.assumption-heading .n-h2 {
  margin: 0;
}

.assumption-control {
  height: 100%;
}

.assumption-reason {
  display: -webkit-box;
  overflow: hidden;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 3;
  line-height: 1.55;
}

.simulation-result strong {
  display: block;
  margin-top: 3px;
  font-size: 1.05rem;
}

.simulation-summary {
  display: block;
  margin-top: 12px;
  line-height: 1.7;
}
</style>
