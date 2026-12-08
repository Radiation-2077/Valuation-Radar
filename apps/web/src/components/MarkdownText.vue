<script setup lang="ts">
import MarkdownIt from "markdown-it";
import { computed } from "vue";

const props = defineProps<{
  text: string;
}>();

const markdown = new MarkdownIt({
  html: false,
  linkify: true,
  breaks: true,
  typographer: false,
});

markdown.renderer.rules.link_open = (
  tokens,
  index,
  options,
  _environment,
  renderer,
) => {
  tokens[index]?.attrSet("target", "_blank");
  tokens[index]?.attrSet("rel", "noopener noreferrer");
  return renderer.renderToken(tokens, index, options);
};

const rendered = computed(() =>
  markdown.render(props.text.replace(/^•\s+/gm, "- ")),
);
</script>

<template>
  <!-- Raw HTML is disabled in markdown-it; only generated Markdown HTML is injected. -->
  <div class="ask-markdown" v-html="rendered" />
</template>
