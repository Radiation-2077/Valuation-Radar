<script setup lang="ts">
import { useMutation, useQuery, useQueryClient } from "@tanstack/vue-query";
import {
  NAlert,
  NButton,
  NCard,
  NDrawer,
  NDrawerContent,
  NEmpty,
  NInput,
  NScrollbar,
  NSelect,
  NSpace,
  NSpin,
  NTag,
  NText,
  useMessage,
} from "naive-ui";
import { computed, ref, watch } from "vue";

import {
  createAskCodexConversation,
  deleteAskCodexConversation,
  fetchAskCodexConversations,
  fetchAskCodexConversation,
  sendAskCodexMessage,
} from "@/api/client";
import type { AskCodexMessage } from "@/api/types";
import { formatDateTime } from "@/lib/format";

const props = defineProps<{
  show: boolean;
  instrumentId: number;
  runId: string | null;
  selectedRefs?: string[];
}>();
const emit = defineEmits<{
  "update:show": [value: boolean];
}>();

const queryClient = useQueryClient();
const message = useMessage();
const selectedConversationId = ref<number | null>(null);
const question = ref("");

const conversationsQuery = useQuery({
  queryKey: computed(() => ["ask-codex", "conversations", props.instrumentId]),
  queryFn: () => fetchAskCodexConversations(props.instrumentId),
  enabled: computed(() => props.show && Number.isFinite(props.instrumentId)),
});
const detailQuery = useQuery({
  queryKey: computed(() => [
    "ask-codex",
    "conversation",
    props.instrumentId,
    selectedConversationId.value,
  ]),
  queryFn: () =>
    fetchAskCodexConversation(
      props.instrumentId,
      selectedConversationId.value ?? 0,
    ),
  enabled: computed(
    () => props.show && selectedConversationId.value !== null,
  ),
});

watch(
  () => conversationsQuery.data.value,
  (items) => {
    if (!items?.length) {
      selectedConversationId.value = null;
      return;
    }
    if (!items.some((item) => item.id === selectedConversationId.value)) {
      selectedConversationId.value = items[0].id;
    }
  },
  { immediate: true },
);

watch(
  () => props.show,
  (show) => {
    if (show) {
      void conversationsQuery.refetch();
    }
  },
);

const conversationOptions = computed(() =>
  (conversationsQuery.data.value ?? []).map((item) => ({
    label: item.title,
    value: item.id,
  })),
);
const selectedRefs = computed(() => props.selectedRefs ?? []);

const sendMutation = useMutation({
  mutationFn: async (text: string) => {
    if (!props.runId) {
      throw new Error("当前估值没有可解释的已发布 run");
    }
    let conversationId = selectedConversationId.value;
    if (conversationId === null) {
      const created = await createAskCodexConversation(
        props.instrumentId,
        props.runId,
        text.slice(0, 30),
      );
      conversationId = created.id;
      selectedConversationId.value = created.id;
    }
    return sendAskCodexMessage(props.instrumentId, conversationId, {
      question: text,
      valuation_run_id: props.runId,
      selected_refs: selectedRefs.value,
      mode_hint: selectedRefs.value.some((ref) => ref.startsWith("node:"))
        ? "result_trace"
        : undefined,
    });
  },
  onSuccess: async (detail) => {
    queryClient.setQueryData(
      [
        "ask-codex",
        "conversation",
        props.instrumentId,
        detail.conversation.id,
      ],
      detail,
    );
    selectedConversationId.value = detail.conversation.id;
    question.value = "";
    await queryClient.invalidateQueries({
      queryKey: ["ask-codex", "conversations", props.instrumentId],
    });
  },
  onError: (error: Error) => {
    message.error(error.message || "Codex 解释失败");
  },
});

const deleteMutation = useMutation({
  mutationFn: (conversationId: number) =>
    deleteAskCodexConversation(props.instrumentId, conversationId),
  onSuccess: async () => {
    selectedConversationId.value = null;
    await queryClient.invalidateQueries({
      queryKey: ["ask-codex", "conversations", props.instrumentId],
    });
    message.success("对话已归档");
  },
});

function blockText(block: Record<string, unknown>): string {
  return String(block.text ?? block.detail ?? "");
}

function blockItems(block: Record<string, unknown>): string[] {
  return Array.isArray(block.items)
    ? block.items.map((item) => String(item))
    : [];
}

function blockRefs(block: Record<string, unknown>): string[] {
  return Array.isArray(block.refs)
    ? block.refs.map((ref) => String(ref))
    : [];
}

function messageRefs(item: AskCodexMessage): string[] {
  return item.selected_ref
    .split(",")
    .map((ref) => ref.trim())
    .filter(Boolean);
}

function groundingType(
  value: string,
): "success" | "warning" | "error" | "default" {
  if (value === "fully_grounded") return "success";
  if (value === "partially_grounded") return "warning";
  if (value === "blocked") return "error";
  return "default";
}
</script>

<template>
  <NDrawer
    :show="show"
    :width="680"
    placement="right"
    @update:show="emit('update:show', $event)"
  >
    <NDrawerContent title="问 Codex" closable>
      <NSpace vertical :size="14">
        <NAlert v-if="!runId" type="warning" title="当前卡没有可解释的已发布 run">
          旧版卡片仍需完成可追溯运行迁移后才能提问。
        </NAlert>
        <NAlert
          v-if="detailQuery.data.value?.conversation.version_outdated"
          type="info"
          title="当前已有更新版本"
        >
          此对话绑定 {{ detailQuery.data.value?.conversation.latest_run_id }}；
          标的当前发布版为
          {{ detailQuery.data.value?.conversation.latest_published_run_id }}。
          历史回答不会被静默替换。
        </NAlert>

        <NSpace align="center" justify="space-between">
          <NSelect
            v-model:value="selectedConversationId"
            :options="conversationOptions"
            placeholder="选择历史对话"
            clearable
            style="width: min(360px, 65vw)"
          />
          <NButton
            v-if="selectedConversationId"
            quaternary
            type="error"
            :loading="deleteMutation.isPending.value"
            @click="deleteMutation.mutate(selectedConversationId)"
          >
            归档对话
          </NButton>
        </NSpace>

        <NSpace v-if="selectedRefs.length" :size="6" :wrap="true">
          <NTag
            v-for="ref in selectedRefs"
            :key="ref"
            size="small"
            :bordered="false"
          >
            {{ ref }}
          </NTag>
        </NSpace>

        <div class="ask-messages">
          <div v-if="detailQuery.isPending.value" class="ask-loading">
            <NSpin size="small" />
            <NText depth="3">正在读取对话…</NText>
          </div>
          <NEmpty
            v-else-if="!detailQuery.data.value?.messages.length"
            description="输入问题后，Codex 会根据当前冻结证据解释结果。"
          />
          <NScrollbar v-else style="max-height: 52vh">
            <NSpace vertical :size="12">
              <NCard
                v-for="item in detailQuery.data.value?.messages"
                :key="item.id"
                size="small"
                :class="['ask-message', `ask-message--${item.role}`]"
              >
                <NSpace vertical :size="8">
                  <NSpace align="center" justify="space-between">
                    <NText strong>{{ item.role === "user" ? "你" : "Codex" }}</NText>
                    <NTag
                      v-if="item.role === 'assistant'"
                      :type="groundingType(item.grounding_status)"
                      size="small"
                      :bordered="false"
                    >
                      {{ item.grounding_status || item.status }}
                    </NTag>
                  </NSpace>
                  <template
                    v-for="(block, index) in item.content_blocks"
                    :key="`${item.id}-${index}`"
                  >
                    <NText v-if="block.type === 'paragraph'" depth="1">
                      {{ blockText(block) }}
                    </NText>
                    <div v-else-if="block.type === 'section'">
                      <NText strong>{{ block.title }}</NText>
                      <div>{{ blockText(block) }}</div>
                      <NSpace :size="4" :wrap="true">
                        <NTag
                          v-for="ref in blockRefs(block)"
                          :key="ref"
                          size="tiny"
                          :bordered="false"
                        >
                          {{ ref }}
                        </NTag>
                      </NSpace>
                    </div>
                    <NAlert
                      v-else-if="block.type === 'reasonableness_check'"
                      :type="block.status === 'passed' ? 'success' : 'warning'"
                      :title="String(block.check ?? '合理性检查')"
                    >
                      {{ blockText(block) }}
                    </NAlert>
                    <ul v-else-if="blockItems(block).length" class="ask-block-list">
                      <li v-for="text in blockItems(block)" :key="text">{{ text }}</li>
                    </ul>
                  </template>
                  <NSpace v-if="messageRefs(item).length" :size="4" :wrap="true">
                    <NTag
                      v-for="ref in messageRefs(item)"
                      :key="ref"
                      size="tiny"
                      :bordered="false"
                    >
                      {{ ref }}
                    </NTag>
                  </NSpace>
                  <NText depth="3">
                    {{ formatDateTime(item.created_at) }}
                    <template v-if="item.input_tokens || item.output_tokens">
                      · tokens {{ item.input_tokens }} / {{ item.output_tokens }}
                    </template>
                  </NText>
                </NSpace>
              </NCard>
            </NSpace>
          </NScrollbar>
        </div>

        <NSpace vertical :size="8">
          <NInput
            v-model:value="question"
            type="textarea"
            :autosize="{ minRows: 2, maxRows: 5 }"
            :disabled="!runId || sendMutation.isPending.value"
            placeholder="例如：这个合理中枢为什么成立？哪些数据最需要复核？"
            @keydown.ctrl.enter="question.trim() && sendMutation.mutate(question.trim())"
          />
          <NButton
            type="primary"
            :loading="sendMutation.isPending.value"
            :disabled="!runId || !question.trim()"
            @click="sendMutation.mutate(question.trim())"
          >
            发送并解释
          </NButton>
          <NText depth="3">
            Codex 只解释当前 run，不联网、不重算或修改估值结论。
          </NText>
        </NSpace>
      </NSpace>
    </NDrawerContent>
  </NDrawer>
</template>

<style scoped>
.ask-loading {
  display: flex;
  gap: 8px;
  align-items: center;
  padding: 24px 0;
}
.ask-message--user {
  margin-left: 36px;
  background: rgba(232, 184, 109, 0.08);
}
.ask-message--assistant {
  margin-right: 24px;
}
.ask-block-list {
  margin: 0;
  padding-left: 20px;
}
</style>
