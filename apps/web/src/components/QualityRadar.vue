<script setup lang="ts">
import { RadarChart } from "echarts/charts";
import { TooltipComponent } from "echarts/components";
import { init, use, type ECharts } from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { NTag, NText } from "naive-ui";
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";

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

const dimensions = computed(() =>
  props.dimensions.map((item) => ({
    ...item,
    score: typeof item.score === "number" ? item.score : 0,
  })),
);

function render() {
  chart?.setOption(
    {
      tooltip: {
        trigger: "item",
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
          color: "#8395a4",
          fontSize: 12,
        },
        splitLine: {
          lineStyle: { color: "rgba(132, 159, 174, 0.22)" },
        },
        splitArea: {
          areaStyle: {
            color: [
              "rgba(128, 199, 255, 0.02)",
              "rgba(128, 199, 255, 0.04)",
            ],
          },
        },
        axisLine: {
          lineStyle: { color: "rgba(132, 159, 174, 0.22)" },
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
                color: props.status === "rated" ? "#57d6b1" : "#78909d",
              },
              areaStyle: {
                color:
                  props.status === "rated"
                    ? "rgba(87, 214, 177, 0.24)"
                    : "rgba(120, 144, 157, 0.1)",
              },
              itemStyle: {
                color: props.status === "rated" ? "#57d6b1" : "#78909d",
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
  render();
});
watch(() => [props.dimensions, props.status], render, { deep: true });
onBeforeUnmount(() => {
  observer?.disconnect();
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
