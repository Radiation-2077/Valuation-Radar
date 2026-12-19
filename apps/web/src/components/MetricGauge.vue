<script setup lang="ts">
import { GaugeChart } from "echarts/charts";
import { TooltipComponent } from "echarts/components";
import { init, use, type ECharts } from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";

import { CHART_COLORS } from "@/lib/chart-colors";
import { chartThemeColors, observeChartTheme } from "@/lib/chart-theme";

use([GaugeChart, TooltipComponent, CanvasRenderer]);

const props = defineProps<{
  label: string;
  value: number | null;
  displayValue: string;
  color?: string;
}>();

const element = ref<HTMLDivElement>();
const hasValue = computed(
  () => props.value !== null && Number.isFinite(props.value),
);
let chart: ECharts | undefined;
let observer: ResizeObserver | undefined;
let stopThemeObserver: (() => void) | undefined;

function render() {
  const theme = chartThemeColors();
  const themeColorByChartColor: Record<string, string> = {
    [CHART_COLORS.green]: theme.green,
    [CHART_COLORS.gold]: theme.warm,
    [CHART_COLORS.red]: theme.red,
    [CHART_COLORS.blue]: theme.blue,
  };
  const progressColor = props.color
    ? themeColorByChartColor[props.color] ?? props.color
    : theme.accent;
  chart?.setOption({
    series: [
      {
        type: "gauge",
        startAngle: 210,
        endAngle: -30,
        min: 0,
        max: 100,
        radius: "88%",
        center: ["50%", "58%"],
        pointer: { show: false },
        progress: {
          show: hasValue.value,
          width: 9,
          roundCap: true,
          itemStyle: { color: progressColor },
        },
        axisLine: {
          lineStyle: {
            width: 9,
            color: [[1, theme.track]],
          },
        },
        axisTick: { show: false },
        splitLine: { show: false },
        axisLabel: { show: false },
        detail: {
          valueAnimation: true,
          formatter: () => props.displayValue || "暂无数据",
          offsetCenter: [0, "10%"],
          color: theme.text,
          fontSize: 18,
          fontWeight: 600,
        },
        title: {
          offsetCenter: [0, "42%"],
          color: theme.muted,
          fontSize: 11,
        },
        data: [{ value: hasValue.value ? props.value : 0, name: props.label }],
      },
    ],
  });
}

onMounted(() => {
  if (!element.value) return;
  chart = init(element.value);
  observer = new ResizeObserver(() => chart?.resize());
  observer.observe(element.value);
  stopThemeObserver = observeChartTheme(render);
  render();
});

watch(() => [props.value, props.displayValue, props.color], render);

onBeforeUnmount(() => {
  observer?.disconnect();
  stopThemeObserver?.();
  chart?.dispose();
});
</script>

<template>
  <div
    ref="element"
    class="metric-gauge"
    role="img"
    :aria-label="`${label} ${displayValue || '暂无数据'}`"
    style="width: 100%; height: 150px"
  />
</template>
