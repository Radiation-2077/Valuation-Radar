<script setup lang="ts">
import { NAlert, NList, NListItem, NSpace, NTag, NText } from "naive-ui";

defineProps<{
  verdict: string;
  reasons: string[];
  nextAction: string;
}>();
</script>

<template>
  <NSpace vertical :size="16">
    <NSpace align="center" :size="10">
      <NText depth="3">当前评价</NText>
      <NTag type="warning" :bordered="false" size="large">
        {{ verdict }}
      </NTag>
    </NSpace>
    <NList>
      <NListItem v-for="reason in reasons" :key="reason">
        {{ reason }}
      </NListItem>
    </NList>
    <NAlert type="info" :bordered="false" title="下一观察点">
      {{ nextAction }}
    </NAlert>
  </NSpace>
</template>
