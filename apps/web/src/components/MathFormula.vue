<script setup lang="ts">
import katex from "katex";
import { computed } from "vue";

const props = withDefaults(
  defineProps<{
    latex: string;
    displayMode?: boolean;
  }>(),
  {
    displayMode: false,
  },
);

const normalized = computed(() => {
  let value = props.latex.trim();
  if (value.startsWith("$$") && value.endsWith("$$")) {
    value = value.slice(2, -2);
  } else if (value.startsWith("$") && value.endsWith("$")) {
    value = value.slice(1, -1);
  }
  if (value.startsWith("\\(") && value.endsWith("\\)")) {
    value = value.slice(2, -2);
  }
  return value.trim();
});

const rendered = computed(() =>
  katex.renderToString(normalized.value, {
    displayMode: props.displayMode,
    throwOnError: false,
    strict: "ignore",
    trust: false,
  }),
);
</script>

<template>
  <span
    :class="['math-formula', { 'math-formula--display': displayMode }]"
    v-html="rendered"
  />
</template>
