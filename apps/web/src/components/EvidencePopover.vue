<script setup lang="ts">
import { InformationCircleOutline } from "@vicons/ionicons5";
import {
  NButton,
  NIcon,
  NPopover,
  NSpace,
  NTag,
  NText,
} from "naive-ui";
import { computed } from "vue";

const props = defineProps<{
  label: string;
  evidence?: {
    kind?: string;
    source_label?: string;
    provider_label?: string;
    basis?: string;
  } | null;
}>();

const kindLabel = computed(() => {
  if (props.evidence?.kind === "fact") return "公开数据";
  if (props.evidence?.kind === "assumption") return "分析假设";
  return "模型输入";
});
</script>

<template>
  <NPopover trigger="click" placement="top" :width="320">
    <template #trigger>
      <NButton
        text
        circle
        size="tiny"
        :aria-label="`查看${label}的数据口径`"
      >
        <template #icon>
          <NIcon :component="InformationCircleOutline" />
        </template>
      </NButton>
    </template>
    <NSpace vertical :size="8">
      <NSpace align="center" :size="8">
        <NText strong>{{ label }}</NText>
        <NTag size="tiny" :bordered="false">{{ kindLabel }}</NTag>
      </NSpace>
      <NText
        v-if="evidence?.basis && evidence.basis !== label"
        depth="2"
        class="evidence-basis"
      >
        {{ evidence.basis }}
      </NText>
      <NText v-if="evidence?.provider_label" depth="3">
        来源：{{ evidence.provider_label }}
        <template v-if="evidence.source_label">
          · {{ evidence.source_label }}
        </template>
      </NText>
      <NText v-else-if="evidence?.source_label" depth="3">
        来源：{{ evidence.source_label }}
      </NText>
    </NSpace>
  </NPopover>
</template>
