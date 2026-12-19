<script setup lang="ts">
import { RadarChart } from "echarts/charts";
import { TooltipComponent } from "echarts/components";
import { init, use, type ECharts } from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { NTag, NText } from "naive-ui";
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";

import { chartThemeColors, observeChartTheme } from "@/lib/chart-theme";

interface QualityDimension {
  key: string;
  label: string;
  score: number | null;
  status: string;
  assessment: string;
  metrics?: QualityMetric[];
  missing_inputs?: string[];
}

interface QualityMetric {
  label: string;
  value?: number | null;
  unit?: string;
  display?: string;
  score?: number | null;
}

const props = defineProps<{
  profile: string;
  status: "rated" | "partial" | "unrated";
  score?: number | null;
  dimensions: QualityDimension[];
  summary?: string;
}>();

use([RadarChart, TooltipComponent, CanvasRenderer]);
const element = ref<HTMLDivElement>();
let chart: ECharts | undefined;
let observer: ResizeObserver | undefined;
let stopThemeObserver: (() => void) | undefined;

const dimensions = computed(() =>
  props.dimensions.map((item) => ({
    ...item,
    score: typeof item.score === "number" ? item.score : 0,
  })),
);

function render() {
  const theme = chartThemeColors();
  const rated = props.status === "rated";
  const seriesColor = rated ? theme.green : theme.neutral;
  chart?.setOption(
    {
      tooltip: {
        trigger: "item",
        backgroundColor: theme.labelBackground,
        borderColor: theme.border,
        textStyle: { color: theme.labelText },
        formatter: () =>
          dimensions.value
            .map((item) =>
              `${item.label}：${item.score ? item.score.toFixed(1) : "待评级"}`,
            )
            .join("<br/>"),
      },
      radar: {
        center: ["50%", "50%"],
        radius: "84%",
        splitNumber: 5,
        indicator: dimensions.value.map((item) => ({
          name: item.label,
          max: 10,
        })),
        axisName: {
          color: theme.muted,
          fontSize: 12,
        },
        splitLine: {
          lineStyle: { color: theme.border },
        },
        splitArea: {
          areaStyle: {
            color: ["transparent", theme.track],
          },
        },
        axisLine: {
          lineStyle: { color: theme.border },
        },
      },
      series: [
        {
          type: "radar",
          data: [
            {
              value: dimensions.value.map((item) => item.score),
              name: props.profile,
              symbol: "circle",
              symbolSize: 5,
              lineStyle: {
                color: seriesColor,
              },
              areaStyle: {
                color: seriesColor,
                opacity: rated ? 0.22 : 0.1,
              },
              itemStyle: {
                color: seriesColor,
              },
            },
          ],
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
watch(() => [props.dimensions, props.status], render, { deep: true });
onBeforeUnmount(() => {
  observer?.disconnect();
  stopThemeObserver?.();
  chart?.dispose();
});
</script>

<template>
  <div class="quality-review">
    <section class="quality-radar-column">
      <div class="quality-radar-shell">
        <div ref="element" class="quality-radar-canvas" />
        <div class="quality-radar-score">
          <strong>
            {{ status === "rated" && typeof score === "number" ? score.toFixed(0) : "待评级" }}
          </strong>
          <span>{{ profile }}质量</span>
        </div>
      </div>
      <NText depth="3" class="quality-radar-summary">{{ summary }}</NText>
    </section>
    <section class="quality-copy-column">
      <div class="quality-paragraphs">
        <article
          v-for="item in dimensions"
          :key="item.key"
          class="quality-paragraph"
        >
          <div class="quality-paragraph-heading">
            <strong>{{ item.label }}</strong>
            <NTag size="small" :bordered="false">
              {{ item.score ? `${item.score.toFixed(1)}/10` : "待评级" }}
            </NTag>
          </div>
          <NText v-if="!item.metrics?.length" depth="2">
            {{ item.assessment }}
          </NText>
          <div v-if="item.metrics?.length" class="quality-metric-list">
            <div
              v-for="metric in item.metrics"
              :key="metric.label"
              class="quality-metric-row"
            >
              <span>{{ metric.display || metric.label }}</span>
            </div>
          </div>
          <NText
            v-if="item.missing_inputs?.length"
            depth="3"
            class="quality-missing"
          >
            待补：{{ item.missing_inputs.join("、") }}
          </NText>
        </article>
      </div>
    </section>
  </div>
</template>
