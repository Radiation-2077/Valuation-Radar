<script setup lang="ts">
import {
  NAlert,
  NCard,
  NGrid,
  NGridItem,
  NSpace,
  NTag,
  NText,
} from "naive-ui";

import EvidencePopover from "@/components/EvidencePopover.vue";
import MathFormula from "@/components/MathFormula.vue";
import { formatMoney, formatPercent } from "@/lib/format";
import {
  formulaSymbolLatex,
  type PrimaryWalkthroughModel,
  type WalkthroughRange,
} from "@/lib/valuation-walkthrough";

defineProps<{
  primaryModel: PrimaryWalkthroughModel;
  range: WalkthroughRange;
}>();

function kindLabel(value: string): string {
  if (value === "fact") return "数据";
  if (value === "assumption") return "假设";
  return "推导";
}
</script>

<template>
  <NSpace vertical :size="20">
    <div class="valuation-intro">
      <NTag :bordered="false">{{ primaryModel.display_name }}</NTag>
      <NText>{{ primaryModel.intro }}</NText>
      <EvidencePopover
        :label="`${primaryModel.display_name}是什么`"
        :evidence="{
          kind: 'assumption',
          source_label: '方法说明',
          basis: [primaryModel.guide, primaryModel.formula.explanation]
            .filter(Boolean)
            .join(' '),
        }"
      />
    </div>

    <NGrid responsive="screen" cols="1 s:2" :x-gap="12" :y-gap="12">
      <NGridItem v-for="input in primaryModel.inputs" :key="input.key">
        <NCard size="small" :bordered="false">
          <NSpace vertical :size="6">
            <NSpace align="center" :size="6">
              <NText depth="3">{{ input.label }}</NText>
              <EvidencePopover
                :label="input.label"
                :evidence="input.evidence as any"
              />
              <NTag size="tiny" :bordered="false">{{ kindLabel(input.kind) }}</NTag>
            </NSpace>
            <NText strong class="valuation-input-value">
              {{ input.display_value }}
            </NText>
          </NSpace>
        </NCard>
      </NGridItem>
    </NGrid>

    <NCard size="small" :bordered="false" class="valuation-formula-card">
      <NSpace vertical :size="14">
        <NText strong>核心公式</NText>
        <MathFormula display-mode :latex="primaryModel.formula.latex" />
        <NText
          v-if="primaryModel.formula.explanation"
          depth="2"
          class="valuation-formula-explanation"
        >
          {{ primaryModel.formula.explanation }}
        </NText>
        <NSpace
          v-if="Object.keys(primaryModel.formula.legend || {}).length"
          :size="6"
          :wrap="true"
        >
          <NTag
            v-for="(label, symbol) in primaryModel.formula.legend"
            :key="symbol"
            size="small"
            :bordered="false"
          >
            <MathFormula
              :latex="formulaSymbolLatex(symbol)"
              class="formula-legend-symbol"
            />
            <span class="formula-legend-label">{{ label }}</span>
          </NTag>
        </NSpace>
        <NText strong>代入计算</NText>
        <div class="valuation-steps">
          <div
            v-for="step in primaryModel.steps"
            :key="step.label"
            class="valuation-step"
          >
            <NText depth="2" class="valuation-step-label">
              {{ step.label }}
            </NText>
            <div class="valuation-step-equation">
              <span>{{ step.expression }}</span>
              <span class="valuation-step-equals">=</span>
              <strong>{{ step.result }}</strong>
            </div>
          </div>
        </div>
      </NSpace>
    </NCard>

    <NAlert :type="range.zone === '高于合理区间' ? 'warning' : 'info'" :bordered="false">
      <NSpace vertical :size="6">
        <NText strong>
          合理区间 {{ formatMoney(range.fair_low, range.currency) }} –
          {{ formatMoney(range.fair_high, range.currency) }}
        </NText>
        <NText>
          合理中枢 {{ formatMoney(range.fair_mid, range.currency) }}，估值价
          {{ formatMoney(range.current_price, range.currency) }}。
        </NText>
        <NText>
          较中枢
          {{ formatPercent(((range.fair_mid - range.current_price) / range.fair_mid) * 100, 1) }}，
          {{ range.zone }}。
        </NText>
      </NSpace>
    </NAlert>
  </NSpace>
</template>
