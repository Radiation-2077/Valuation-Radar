<script setup lang="ts">
import { PieChart } from "echarts/charts";
import { LegendComponent, TooltipComponent } from "echarts/components";
import { init, use, type ECharts } from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { NSpace, NText } from "naive-ui";
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";

import { formatPercent } from "@/lib/format";
import { chartThemeColors, observeChartTheme } from "@/lib/chart-theme";
import { parseConicGradient } from "@/lib/report-detail";

use([PieChart, TooltipComponent, LegendComponent, CanvasRenderer]);

const props = defineProps<{
  value: string;
  comparisonValue?: string;
  label: string;
  background: string;
  context?: string;
  labels?: string[];
}>();

const element = ref<HTMLDivElement>();
let chart: ECharts | undefined;
let observer: ResizeObserver | undefined;
let stopThemeObserver: (() => void) | undefined;
const borderColor = ref("#0b1c29");
const borderWidth = ref(3);

const segments = computed(() => {
  const parsed = parseConicGradient(props.background);
  return parsed.length ? parsed : [{ color: "#435466", value: 100 }];
});
const segmentLabels = computed(() =>
  segments.value.map(
    (segment, index) => props.labels?.[index] || `${segment.value}%`,
  ),
);
const legendLabels = computed(() =>
  segments.value.map(
    (segment, index) =>
      `${segmentLabels.value[index]} ${formatPercent(segment.value)}`,
  ),
);

function render() {
  const light = document.documentElement.dataset.theme === "light";
  const theme = chartThemeColors();
  borderColor.value = light ? "rgba(255, 255, 255, 0.88)" : "#0b1c29";
  borderWidth.value = light ? 1 : 3;
  chart?.setOption(
    {
      animationDuration: 500,
      tooltip: {
        trigger: "item",
        formatter: (params: { name?: string }) => params.name ?? "",
      },
      legend: {
        bottom: 0,
        left: "center",
        width: "94%",
        icon: "circle",
        itemWidth: 9,
        itemHeight: 9,
        itemGap: 14,
        textStyle: {
          color: theme.muted,
          fontSize: 12,
        },
        data: legendLabels.value,
      },
      series: [
        {
          type: "pie",
          radius: ["46%", "80%"],
          center: ["50%", "43%"],
          startAngle: 90,
          clockwise: true,
          label: { show: false },
          labelLine: { show: false },
          itemStyle: {
            borderColor: borderColor.value,
            borderRadius: light ? 4 : 6,
            borderWidth: borderWidth.value,
          },
          emphasis: { scale: true, scaleSize: 5 },
          data: segments.value.map((segment, index) => ({
            value: segment.value,
            name: legendLabels.value[index],
            itemStyle: { color: segment.color },
          })),
        },
      ],
    },
    true,
  );
}

onMounted(() => {
  if (!element.value) return;
  chart = init(element.value);
  observer = new ResizeObserver(() => chart?.resize());
  observer.observe(element.value);
  stopThemeObserver = observeChartTheme(render);
  render();
});

watch(() => [props.background, props.value, props.label, props.labels], render);

onBeforeUnmount(() => {
  observer?.disconnect();
  stopThemeObserver?.();
  chart?.dispose();
});
</script>

<template>
  <div
    class="premium-donut-chart"
    role="img"
    :data-border-color="borderColor"
    :data-border-width="borderWidth"
    :aria-label="`${context || label}：名义${value}${comparisonValue ? `，实际${comparisonValue}` : ''}；${legendLabels.join('、')}`"
  >
    <div ref="element" class="premium-donut-canvas" />
    <NSpace class="premium-donut-copy" vertical align="center" :size="2">
      <template v-if="comparisonValue">
        <NText depth="3">名义 vs 实际</NText>
        <NText strong class="premium-donut-value">
          {{ value }} vs {{ comparisonValue }}
        </NText>
      </template>
      <template v-else>
        <NText strong class="premium-donut-value">{{ value }}</NText>
        <NText depth="3">{{ label }}</NText>
      </template>
    </NSpace>
  </div>
</template>
