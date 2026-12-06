<script setup lang="ts">
import {
  NCard,
  NDataTable,
  NSpace,
  NTag,
  NText,
  type DataTableColumns,
} from "naive-ui";

import { formatMoney, formatPercent } from "@/lib/format";

interface PositionItem {
  level: number;
  price: number;
  distance_pct: number;
  trigger_type: string;
  condition: string;
  allocation_pct: number;
  active: boolean;
}

const props = defineProps<{
  currency: string;
  currentPrice: number;
  weightedAveragePrice: number;
  currentAction: string;
  items: PositionItem[];
}>();

const columns: DataTableColumns<PositionItem> = [
  {
    title: "档位",
    key: "level",
    width: 72,
    render: (row) => `第 ${row.level} 档`,
  },
  {
    title: "触发价",
    key: "price",
    width: 105,
    render: (row) => formatMoney(row.price, props.currency),
  },
  {
    title: "距最新价",
    key: "distance_pct",
    width: 105,
    render: (row) =>
      formatPercent(row.distance_pct, 1),
  },
  {
    title: "触发条件",
    key: "condition",
    minWidth: 260,
  },
  {
    title: "计划买入",
    key: "allocation_pct",
    width: 100,
    render: (row) =>
      row.active
        ? `${formatPercent(row.allocation_pct, 0)} · 已触发`
        : formatPercent(row.allocation_pct, 0),
  },
];
</script>

<template>
  <NCard size="small" :bordered="false" class="position-plan-card">
    <NSpace vertical :size="12">
      <NSpace align="center" justify="space-between" :wrap="true">
        <NText strong>仓位计划</NText>
        <NTag :bordered="false">
          加权平均买入价 {{ formatMoney(weightedAveragePrice, currency) }}
        </NTag>
      </NSpace>
      <NText depth="2">{{ currentAction }}</NText>
      <div class="table-shell">
        <NDataTable
          size="small"
          :single-line="false"
          :columns="columns"
          :data="items"
          :bordered="false"
          :pagination="false"
        />
      </div>
    </NSpace>
  </NCard>
</template>
