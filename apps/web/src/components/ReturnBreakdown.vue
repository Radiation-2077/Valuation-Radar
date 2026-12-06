<script setup lang="ts">
import { NGrid, NGridItem, NText } from "naive-ui";

import { formatPercent } from "@/lib/format";

defineProps<{
  items: Array<{ source: string; label: string; value_pct: number }>;
  totalPct: number;
}>();
</script>

<template>
  <NGrid responsive="screen" cols="2 m:5" :x-gap="10" :y-gap="10">
    <NGridItem v-for="item in items" :key="item.source">
      <div class="return-breakdown-value">
        <NText depth="3">{{ item.label }}</NText>
        <strong>{{ formatPercent(item.value_pct) }}</strong>
      </div>
    </NGridItem>
    <NGridItem>
      <div class="return-breakdown-value return-breakdown-value--total">
        <NText>合计</NText>
        <strong>{{ formatPercent(totalPct) }}</strong>
      </div>
    </NGridItem>
  </NGrid>
</template>
