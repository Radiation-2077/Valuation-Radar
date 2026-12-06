<script setup lang="ts">
import { useMutation, useQuery, useQueryClient } from "@tanstack/vue-query";
import {
  ChatbubblesOutline,
  ChevronDownOutline,
  SendOutline,
} from "@vicons/ionicons5";
import {
  NAlert,
  NButton,
  NCard,
  NEmpty,
  NIcon,
  NInput,
  NPopconfirm,
  NScrollbar,
  NSelect,
  NSpace,
  NSpin,
  NTag,
  NText,
  useMessage,
} from "naive-ui";
import {
  computed,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
} from "vue";

import {
  createAskCodexConversation,
  deleteAskCodexConversation,
  fetchAskCodexConversation,
  fetchAskCodexConversations,
  streamAskCodexMessage,
} from "@/api/client";
import type {
  AskCodexConversationDetail,
  AskCodexMessage,
} from "@/api/types";
import { formatDateTime } from "@/lib/format";
import { cleanReportNarrative } from "@/lib/report-detail";

const props = defineProps<{
  instrumentId: number;
  runId: string | null;
}>();

const queryClient = useQueryClient();
const message = useMessage();
const expanded = ref(false);
const panelLeaving = ref(false);
const panel = ref<HTMLElement>();
const trigger = ref<InstanceType<typeof NButton>>();
const selectedConversationId = ref<number | null>(null);
const question = ref("");
const streamingQuestion = ref("");
const streamingStatus = ref("");
const streamingBlocks = ref<Record<string, unknown>[]>([]);
const showTrigger = computed(() => !expanded.value && !panelLeaving.value);

const conversationsQuery = useQuery({
  queryKey: computed(() => [
    "ask-codex",
    "conversations",
    props.instrumentId,
  ]),
  queryFn: () => fetchAskCodexConversations(props.instrumentId),
  enabled: computed(
    () => expanded.value && Number.isFinite(props.instrumentId),
  ),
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
    () =>
      expanded.value &&
      selectedConversationId.value !== null,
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

const conversationOptions = computed(() =>
  (conversationsQuery.data.value ?? []).map((item) => ({
    label: item.title,
    value: item.id,
  })),
);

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
    streamingQuestion.value = text;
    streamingBlocks.value = [];
    streamingStatus.value = "正在核对本次估值的证据、公式和假设…";
    const streamed: { detail?: AskCodexConversationDetail } = {};
    await streamAskCodexMessage(
      props.instrumentId,
      conversationId,
      {
        question: text,
        valuation_run_id: props.runId,
        selected_refs: [],
      },
      {
        onStatus: (value) => {
          streamingStatus.value = value;
        },
        onBlock: (block) => {
          streamingBlocks.value.push(block);
        },
        onDone: (detail) => {
          streamed.detail = detail;
        },
      },
    );
    if (!streamed.detail) {
      throw new Error("流式响应未返回完整结果");
    }
    return streamed.detail;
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
    streamingQuestion.value = "";
    streamingStatus.value = "";
    streamingBlocks.value = [];
    await queryClient.invalidateQueries({
      queryKey: ["ask-codex", "conversations", props.instrumentId],
    });
  },
  onError: (error: Error) => {
    streamingQuestion.value = "";
    streamingStatus.value = "";
    streamingBlocks.value = [];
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
    message.success("对话已删除");
  },
});

function expand() {
  panelLeaving.value = false;
  expanded.value = true;
  void conversationsQuery.refetch();
}

function collapse() {
  panelLeaving.value = true;
  expanded.value = false;
}

function handlePanelAfterLeave() {
  panelLeaving.value = false;
}

function handleKeydown(event: KeyboardEvent) {
  if (event.key === "Escape" && expanded.value) {
    collapse();
    trigger.value?.$el?.focus?.();
  }
}

function handleScroll(event: Event) {
  if (!expanded.value) return;
  const target = event.target;
  if (
    target instanceof Node &&
    panel.value?.contains(target)
  ) {
    return;
  }
  collapse();
}

onMounted(() => {
  window.addEventListener("scroll", handleScroll, true);
  window.addEventListener("keydown", handleKeydown);
});

onBeforeUnmount(() => {
  window.removeEventListener("scroll", handleScroll, true);
  window.removeEventListener("keydown", handleKeydown);
});

function blockText(block: Record<string, unknown>): string {
  return cleanReportNarrative(String(block.text ?? block.detail ?? ""));
}

function blockItems(block: Record<string, unknown>): string[] {
  return Array.isArray(block.items)
    ? block.items.map((item) => cleanReportNarrative(String(item)))
    : [];
}

const streamingAnswerText = computed(() =>
  streamingBlocks.value
    .map((block) => {
      const title = String(block.title ?? "").trim();
      const text = blockText(block).trim();
      const items = blockItems(block);
      return [
        title,
        text,
        ...items,
      ].filter(Boolean).join("\n");
    })
    .filter(Boolean)
    .join("\n\n"),
);

function groundingType(
  value: string,
): "success" | "warning" | "error" | "default" {
  if (value === "fully_grounded") return "success";
  if (value === "partially_grounded") return "warning";
  if (value === "blocked") return "error";
  return "default";
}

function groundingLabel(item: AskCodexMessage): string {
  if (item.grounding_status === "fully_grounded") return "证据充分";
  if (item.grounding_status === "partially_grounded") return "部分有据";
  if (item.grounding_status === "blocked") return "证据受限";
  if (item.status === "completed") return "已完成";
  if (item.status === "failed") return "失败";
  return "";
}
</script>

<template>
  <div class="ask-float-root">
    <Transition
      name="ask-float-panel"
      @after-leave="handlePanelAfterLeave"
    >
      <section
        v-if="expanded"
        ref="panel"
        class="ask-float-panel"
        role="dialog"
        aria-label="问 Codex"
      >
        <header class="ask-float-header">
          <NSpace align="center" :size="8">
            <NIcon :component="ChatbubblesOutline" />
            <strong>问 Codex</strong>
          </NSpace>
          <NButton
            quaternary
            circle
            size="small"
            aria-label="收起问 Codex"
            @click="collapse"
          >
            <template #icon>
              <NIcon :component="ChevronDownOutline" />
            </template>
          </NButton>
        </header>

        <div class="ask-float-body">
          <NAlert v-if="!runId" type="warning" title="当前估值暂不可解释" />
          <template v-else>
            <NSpace align="center" justify="space-between" :size="8">
              <NSelect
                v-model:value="selectedConversationId"
                :options="conversationOptions"
                placeholder="选择历史对话"
                clearable
              />
              <NPopconfirm
                v-if="selectedConversationId"
                positive-text="确认删除"
                negative-text="取消"
                @positive-click="
                  deleteMutation.mutate(selectedConversationId)
                "
              >
                <template #trigger>
                  <NButton
                    quaternary
                    size="small"
                    :loading="deleteMutation.isPending.value"
                  >
                    删除对话
                  </NButton>
                </template>
                删除后，这组对话将从历史列表中移除。
              </NPopconfirm>
            </NSpace>

            <div class="ask-float-messages">
              <div
                v-if="conversationsQuery.isPending.value"
                class="ask-loading"
              >
                <NSpin size="small" />
                <NText depth="3">读取历史对话中…</NText>
              </div>
              <NAlert
                v-else-if="conversationsQuery.isError.value"
                type="error"
                title="无法读取历史对话"
              >
                {{ conversationsQuery.error.value?.message }}
              </NAlert>
              <NEmpty
                v-else-if="
                  !conversationsQuery.data.value?.length &&
                  !sendMutation.isPending.value
                "
                description="还没有对话。对估值、假设、公式或风险有疑问，可以直接提问。"
              />
              <div
                v-else-if="
                  selectedConversationId !== null &&
                  detailQuery.isPending.value &&
                  !sendMutation.isPending.value
                "
                class="ask-loading"
              >
                <NSpin size="small" />
                <NText depth="3">读取对话中…</NText>
              </div>
              <NAlert
                v-else-if="detailQuery.isError.value"
                type="error"
                title="无法读取对话"
              >
                {{ detailQuery.error.value?.message }}
              </NAlert>
              <NScrollbar v-else class="ask-float-scroll">
                <NSpace vertical :size="10">
                  <NEmpty
                    v-if="
                      !detailQuery.data.value?.messages.length &&
                      !sendMutation.isPending.value
                    "
                    description="还没有消息，可以直接提问。"
                  />
                  <NCard
                    v-for="item in detailQuery.data.value?.messages"
                    :key="item.id"
                    size="small"
                    :class="['ask-message', `ask-message--${item.role}`]"
                  >
                    <NSpace vertical :size="7">
                      <NSpace align="center" justify="space-between">
                        <NText strong>
                          {{ item.role === "user" ? "你" : "Codex" }}
                        </NText>
                        <NTag
                          v-if="
                            item.role === 'assistant' &&
                            groundingLabel(item)
                          "
                          size="tiny"
                          :type="groundingType(item.grounding_status)"
                          :bordered="false"
                        >
                          {{ groundingLabel(item) }}
                        </NTag>
                      </NSpace>
                      <template
                        v-for="(block, index) in item.content_blocks"
                        :key="`${item.id}-${index}`"
                      >
                        <NText v-if="block.type === 'paragraph'">
                          {{ blockText(block) }}
                        </NText>
                        <div v-else-if="block.type === 'section'">
                          <NText strong>{{ block.title }}</NText>
                          <div>{{ blockText(block) }}</div>
                        </div>
                        <NAlert
                          v-else-if="block.type === 'reasonableness_check'"
                          :type="block.status === 'passed' ? 'success' : 'warning'"
                          :title="String(block.check ?? '合理性检查')"
                        >
                          {{ blockText(block) }}
                        </NAlert>
                        <ul v-else-if="blockItems(block).length">
                          <li v-for="text in blockItems(block)" :key="text">
                            {{ text }}
                          </li>
                        </ul>
                      </template>
                      <NText depth="3">{{ formatDateTime(item.created_at) }}</NText>
                    </NSpace>
                  </NCard>
                  <NCard
                    v-if="sendMutation.isPending.value"
                    size="small"
                    class="ask-message ask-message--user"
                  >
                    <NSpace vertical :size="7">
                      <NText strong>你</NText>
                      <NText class="ask-streaming-text">
                        {{ streamingQuestion }}
                      </NText>
                    </NSpace>
                  </NCard>
                  <NCard
                    v-if="sendMutation.isPending.value"
                    size="small"
                    class="ask-message ask-message--assistant"
                  >
                    <NSpace vertical :size="8">
                      <NSpace align="center" :size="8">
                        <NText strong>Codex</NText>
                        <NText v-if="streamingStatus" depth="3">
                          {{ streamingStatus }}
                        </NText>
                      </NSpace>
                      <NText
                        v-if="streamingAnswerText"
                        class="ask-streaming-text"
                      >
                        {{ streamingAnswerText }}
                      </NText>
                      <NSpace v-else align="center" :size="8">
                        <NSpin size="small" />
                        <NText depth="3">正在准备回答…</NText>
                      </NSpace>
                    </NSpace>
                  </NCard>
                </NSpace>
              </NScrollbar>
            </div>

            <NInput
              v-model:value="question"
              type="textarea"
              :autosize="{ minRows: 2, maxRows: 4 }"
              placeholder="例如：合理中枢为什么成立？"
              :disabled="sendMutation.isPending.value"
            />
            <NButton
              block
              type="primary"
              :loading="sendMutation.isPending.value"
              :disabled="!question.trim()"
              @click="sendMutation.mutate(question.trim())"
            >
              <template #icon>
                <NIcon :component="SendOutline" />
              </template>
              发送
            </NButton>
          </template>
        </div>
      </section>
    </Transition>

    <Transition name="ask-trigger">
      <NButton
        v-if="showTrigger"
        ref="trigger"
        circle
        type="primary"
        class="ask-float-trigger"
        aria-label="展开问 Codex"
        @click="expand"
      >
        <template #icon>
          <NIcon :component="ChatbubblesOutline" :size="24" />
        </template>
      </NButton>
    </Transition>
  </div>
</template>
