<script setup lang="ts">
import { NCard, NSpace, NText } from "naive-ui";
import { computed } from "vue";

import type { ReportDetailBlock } from "@/api/types";
import MathFormula from "@/components/MathFormula.vue";
import RichText from "@/components/RichText.vue";
import { blockText } from "@/lib/report-detail";

const props = defineProps<{
  block: ReportDetailBlock;
}>();

const substitutions = computed(() =>
  blockText(props.block, "substitution")
    .split(/[；;]/)
    .map((item) => item.trim())
    .filter(Boolean)
    .map((item) => item.replace(/\$/g, "")),
);
</script>

<template>
  <NCard size="small" :bordered="false">
    <NSpace vertical :size="10">
      <MathFormula display-mode :latex="blockText(block, 'latex')" />
      <div v-if="substitutions.length" class="formula-substitution">
        <strong>代入数据</strong>
        <span v-for="item in substitutions" :key="item">{{ item }}</span>
      </div>
      <NText v-if="blockText(block, 'caption')" depth="3">
        <RichText :text="blockText(block, 'caption')" />
      </NText>
      <div v-if="blockText(block, 'explanation')" class="formula-explanation">
        <RichText :text="blockText(block, 'explanation')" />
      </div>
    </NSpace>
  </NCard>
</template>
