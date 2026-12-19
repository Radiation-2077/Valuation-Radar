<script setup lang="ts">
import { useMutation, useQuery, useQueryClient } from "@tanstack/vue-query";
import {
  AddOutline,
  BulbOutline,
  ChatbubblesOutline,
  ChevronBackOutline,
  ChevronDownOutline,
  CloseOutline,
  CreateOutline,
  GlobeOutline,
  ReturnDownForwardOutline,
} from "@vicons/ionicons5";
import {
  NAlert,
  NButton,
  NCard,
  NEmpty,
  NIcon,
  NInput,
  NModal,
  NScrollbar,
  NSpace,
  NSpin,
  NTag,
  NText,
  NTooltip,
  type ScrollbarInst,
  useMessage,
} from "naive-ui";
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  reactive,
  ref,
  watch,
} from "vue";

import {
  createAskAiConversation,
  deleteAskAiConversation,
  fetchAskAiConversation,
  fetchAskAiConversations,
  streamAskAiMessage,
} from "@/api/client";
import type {
  AskAiConversation,
  AskAiConversationDetail,
  AskAiMessage,
} from "@/api/types";
import MarkdownText from "@/components/MarkdownText.vue";
import { formatDateTime } from "@/lib/format";
import { cleanReportNarrative } from "@/lib/report-detail";

const props = defineProps<{
  instrumentId: number;
  instrumentName: string;
  runId: string | null;
}>();

const BUBBLE_SIZE = 54;
const PANEL_PREFERRED_WIDTH = 600;
const PANEL_PREFERRED_HEIGHT = 680;
const HEADER_HEIGHT = 64;

const queryClient = useQueryClient();
const message = useMessage();
const expanded = ref(false);
const panelLeaving = ref(false);
const panel = ref<HTMLElement>();
const trigger = ref<InstanceType<typeof NButton>>();
const questionInput = ref<InstanceType<typeof NInput>>();
const messagesScrollbar = ref<ScrollbarInst | null>(null);
const followLatest = ref(true);
let scrollFrame: number | undefined;
const geometry = reactive({
  x: 0,
  y: 0,
  width: PANEL_PREFERRED_WIDTH,
  height: PANEL_PREFERRED_HEIGHT,
});
const bubble = reactive(initialBubblePosition());
const openTransform = ref("translate(0, 0) scale(1, 1)");
const collapseTransform = ref("translate(0, 0) scale(1, 1)");
let suppressTriggerClick = false;
let restorePanelBounds = false;
let focusTriggerAfterCollapse = false;
let dragState:
  | {
      pointerX: number;
      pointerY: number;
      x: number;
      y: number;
    }
  | null = null;
let resizeState:
  | {
      pointerX: number;
      pointerY: number;
      x: number;
      y: number;
      width: number;
      height: number;
      direction: ResizeDirection;
    }
  | null = null;
let bubbleDragState:
  | {
      pointerId: number;
      pointerX: number;
      pointerY: number;
      x: number;
      y: number;
      moved: boolean;
    }
  | null = null;
type ResizeDirection = "n" | "s" | "e" | "w" | "ne" | "nw" | "se" | "sw";
const resizeDirections: ResizeDirection[] = [
  "n",
  "s",
  "e",
  "w",
  "ne",
  "nw",
  "se",
  "sw",
];
const selectedConversationId = ref<number | null>(null);
const historyExpanded = ref(false);
const newConversationMode = ref(false);
const editTarget = ref<AskAiMessage | null>(null);
const deleteConversationTarget = ref<AskAiConversation | null>(null);
const question = ref("");
const deepThinking = ref(false);
const webSearch = ref(false);
const streamingQuestion = ref("");
const streamingStatus = ref("");
const streamingBlocks = ref<Record<string, unknown>[]>([]);
const streamingDraft = ref("");
const staticDemo = window.__VALUATION_RADAR_DEMO__ === true;
const demoQuestions = [
  "合理区间怎么得出？",
  "主要风险是什么？",
  "A 股和 H 股有什么差异？",
];
const showTrigger = computed(() => !expanded.value && !panelLeaving.value);
const panelStyle = computed(() => ({
  left: `${geometry.x}px`,
  top: `${geometry.y}px`,
  width: `${geometry.width}px`,
  height: `${geometry.height}px`,
  "--ask-enter-transform": openTransform.value,
  "--ask-collapse-transform": collapseTransform.value,
}));
const triggerStyle = computed(() => ({
  left: `${bubble.x}px`,
  top: `${bubble.y}px`,
}));

const conversationsQuery = useQuery({
  queryKey: computed(() => [
    "ask-ai",
    "conversations",
    props.instrumentId,
  ]),
  queryFn: () => fetchAskAiConversations(props.instrumentId),
  enabled: computed(
    () => expanded.value && Number.isFinite(props.instrumentId),
  ),
});

const detailQuery = useQuery({
  queryKey: computed(() => [
    "ask-ai",
    "conversation",
    props.instrumentId,
    selectedConversationId.value,
  ]),
  queryFn: () =>
    fetchAskAiConversation(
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
    if (newConversationMode.value) return;
    if (!items.some((item) => item.id === selectedConversationId.value)) {
      selectedConversationId.value = items[0].id;
    }
  },
  { immediate: true },
);

interface SendRequest {
  text: string;
  retryFromMessageId?: number;
}

const sendMutation = useMutation({
  mutationFn: async (request: SendRequest) => {
    const text = request.text.trim();
    if (!text) throw new Error("请输入问题");
    if (!props.runId) {
      throw new Error("当前估值没有可解释的已发布 run");
    }
    let conversationId = selectedConversationId.value;
    if (conversationId === null) {
      const created = await createAskAiConversation(
        props.instrumentId,
        props.runId,
        text.slice(0, 30),
      );
      conversationId = created.id;
      selectedConversationId.value = created.id;
    }
    streamingQuestion.value = text;
    streamingBlocks.value = [];
    streamingDraft.value = "";
    followLatest.value = true;
    streamingStatus.value = "正在检索相关数据、假设与公式…";
    const streamed: { detail?: AskAiConversationDetail } = {};
    await streamAskAiMessage(
      props.instrumentId,
      conversationId,
      {
        question: text,
        valuation_run_id: props.runId,
        selected_refs: [],
        retry_from_message_id: request.retryFromMessageId ?? null,
        deep_thinking: deepThinking.value,
        web_search: webSearch.value,
      },
      {
        onStatus: (value) => {
          streamingStatus.value = value;
        },
        onDelta: (value) => {
          streamingDraft.value += value;
          scrollToLatest();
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
        "ask-ai",
        "conversation",
        props.instrumentId,
        detail.conversation.id,
      ],
      detail,
    );
    selectedConversationId.value = detail.conversation.id;
    newConversationMode.value = false;
    editTarget.value = null;
    question.value = "";
    streamingQuestion.value = "";
    streamingStatus.value = "";
    streamingBlocks.value = [];
    streamingDraft.value = "";
    await nextTick();
    scrollToLatest();
    await queryClient.invalidateQueries({
      queryKey: ["ask-ai", "conversations", props.instrumentId],
    });
  },
  onError: (error: Error) => {
    streamingQuestion.value = "";
    streamingStatus.value = "";
    streamingBlocks.value = [];
    streamingDraft.value = "";
    if (selectedConversationId.value !== null) {
      void queryClient.invalidateQueries({
        queryKey: [
          "ask-ai",
          "conversation",
          props.instrumentId,
          selectedConversationId.value,
        ],
      });
    }
    void queryClient.invalidateQueries({
      queryKey: ["ask-ai", "conversations", props.instrumentId],
    });
    message.error(error.message || "AI 问答失败");
  },
});

const deleteMutation = useMutation({
  mutationFn: (conversationId: number) =>
    deleteAskAiConversation(props.instrumentId, conversationId),
  onSuccess: async (deleted) => {
    if (selectedConversationId.value === deleted.id) {
      selectedConversationId.value = null;
    }
    deleteConversationTarget.value = null;
    await queryClient.invalidateQueries({
      queryKey: ["ask-ai", "conversations", props.instrumentId],
    });
    message.success("对话已删除");
  },
});

function viewportMargin(): number {
  return window.innerWidth <= 720 ? 12 : 24;
}

function viewportTop(): number {
  return HEADER_HEIGHT + viewportMargin();
}

function initialBubblePosition() {
  const margin = viewportMargin();
  return {
    x: Math.max(margin, window.innerWidth - margin - BUBBLE_SIZE),
    y: Math.max(margin, window.innerHeight - margin - BUBBLE_SIZE),
  };
}

function clampBubbleToViewport() {
  const margin = viewportMargin();
  const top = viewportTop();
  bubble.x = clamp(
    bubble.x,
    margin,
    Math.max(margin, window.innerWidth - margin - BUBBLE_SIZE),
  );
  bubble.y = clamp(
    bubble.y,
    top,
    Math.max(margin, window.innerHeight - margin - BUBBLE_SIZE),
  );
}

function panelMorphTransform(
  panelX: number,
  panelY: number,
  width: number,
  height: number,
  bubbleX: number,
  bubbleY: number,
): string {
  return [
    `translate(${bubbleX - panelX}px, ${bubbleY - panelY}px)`,
    `scale(${BUBBLE_SIZE / width}, ${BUBBLE_SIZE / height})`,
  ].join(" ");
}

function expand() {
  if (expanded.value || panelLeaving.value) return;
  panelLeaving.value = false;
  clampBubbleToViewport();
  const margin = viewportMargin();
  const top = viewportTop();
  const availableWidth = Math.max(1, window.innerWidth - margin * 2);
  const availableHeight = Math.max(1, window.innerHeight - top - margin);
  const width = Math.min(geometry.width, availableWidth);
  const height = Math.min(geometry.height, availableHeight);
  let x: number;
  let y: number;
  if (restorePanelBounds) {
    x = clamp(
      geometry.x,
      margin,
      Math.max(margin, window.innerWidth - margin - width),
    );
    y = clamp(
      geometry.y,
      top,
      Math.max(top, window.innerHeight - margin - height),
    );
  } else {
    const growRight =
      window.innerWidth - margin - bubble.x >= bubble.x + BUBBLE_SIZE - margin;
    const growDown =
      window.innerHeight - margin - bubble.y >= bubble.y + BUBBLE_SIZE - top;
    x = clamp(
      growRight ? bubble.x : bubble.x + BUBBLE_SIZE - width,
      margin,
      Math.max(margin, window.innerWidth - margin - width),
    );
    y = clamp(
      growDown ? bubble.y : bubble.y + BUBBLE_SIZE - height,
      top,
      Math.max(top, window.innerHeight - margin - height),
    );
  }
  geometry.width = width;
  geometry.height = height;
  geometry.x = x;
  geometry.y = y;
  openTransform.value = panelMorphTransform(
    x,
    y,
    width,
    height,
    bubble.x,
    bubble.y,
  );
  expanded.value = true;
  void conversationsQuery.refetch();
}

function toggleHistory() {
  historyExpanded.value = !historyExpanded.value;
  if (window.innerWidth <= 720 || !historyExpanded.value) return;
  if (geometry.width < 760) {
    const extra = Math.min(240, window.innerWidth - geometry.x - 12 - geometry.width);
    if (extra > 0) {
      geometry.width += extra;
    }
  }
}

function newConversation() {
  newConversationMode.value = true;
  selectedConversationId.value = null;
  editTarget.value = null;
  question.value = "";
  historyExpanded.value = false;
  questionInput.value?.focus?.();
}

function selectConversation(conversationId: number) {
  selectedConversationId.value = conversationId;
  newConversationMode.value = false;
  editTarget.value = null;
  historyExpanded.value = false;
}

function requestDeleteConversation(conversation: AskAiConversation) {
  deleteConversationTarget.value = conversation;
}

function closeDeleteConversation() {
  if (deleteMutation.isPending.value) return;
  deleteConversationTarget.value = null;
}

function confirmDeleteConversation() {
  if (deleteConversationTarget.value) {
    deleteMutation.mutate(deleteConversationTarget.value.id);
  }
}

function startEditMessage(item: AskAiMessage) {
  if (item.role !== "user" || sendMutation.isPending.value) return;
  editTarget.value = item;
  question.value = blockText(item.content_blocks[0] ?? {});
  questionInput.value?.focus?.();
}

function cancelEdit() {
  editTarget.value = null;
  question.value = "";
}

function submitQuestion() {
  const text = question.value.trim();
  if (!text) return;
  sendMutation.mutate({
    text,
    retryFromMessageId: editTarget.value?.id,
  });
}

function askDemoQuestion(value: string) {
  if (sendMutation.isPending.value) return;
  question.value = value;
  submitQuestion();
}

function handleComposerKeydown(event: KeyboardEvent) {
  if (
    event.key !== "Enter" ||
    event.shiftKey ||
    event.isComposing ||
    sendMutation.isPending.value
  ) {
    return;
  }
  event.preventDefault();
  submitQuestion();
}

function collapse(restoreFocus = false) {
  if (!expanded.value || panelLeaving.value) return;
  const rect = panel.value?.getBoundingClientRect();
  if (rect) {
    const viewportWidth = window.innerWidth;
    const viewportHeight = window.innerHeight;
    const corners: Array<{ x: number; y: number; distance: number }> = [
      {
        x: rect.left,
        y: rect.top,
        distance: rect.left + rect.top,
      },
      {
        x: rect.right - BUBBLE_SIZE,
        y: rect.top,
        distance: viewportWidth - rect.right + rect.top,
      },
      {
        x: rect.left,
        y: rect.bottom - BUBBLE_SIZE,
        distance: rect.left + viewportHeight - rect.bottom,
      },
      {
        x: rect.right - BUBBLE_SIZE,
        y: rect.bottom - BUBBLE_SIZE,
        distance:
          viewportWidth - rect.right + viewportHeight - rect.bottom,
      },
    ];
    const target = corners.reduce((closest, corner) =>
      corner.distance < closest.distance ? corner : closest,
    );
    bubble.x = target.x;
    bubble.y = target.y;
    clampBubbleToViewport();
    collapseTransform.value = panelMorphTransform(
      rect.left,
      rect.top,
      rect.width,
      rect.height,
      target.x,
      target.y,
    );
    restorePanelBounds = true;
  }
  focusTriggerAfterCollapse = restoreFocus;
  panelLeaving.value = true;
  expanded.value = false;
}

function handlePanelAfterLeave() {
  panelLeaving.value = false;
  if (focusTriggerAfterCollapse) {
    focusTriggerAfterCollapse = false;
    void nextTick(() => trigger.value?.$el?.focus?.());
  }
}

function handleKeydown(event: KeyboardEvent) {
  if (event.key === "Escape" && expanded.value) {
    collapse(true);
  }
}

function startDrag(event: PointerEvent) {
  if (
    !expanded.value
    || panelLeaving.value
    || (event.pointerType === "mouse" && event.button !== 0)
    || (event.target as Element | null)?.closest("button")
  ) {
    return;
  }
  event.preventDefault();
  dragState = {
    pointerX: event.clientX,
    pointerY: event.clientY,
    x: geometry.x,
    y: geometry.y,
  };
  window.addEventListener("pointermove", moveDrag);
  window.addEventListener("pointerup", endInteraction, { once: true });
  window.addEventListener("pointercancel", endInteraction, { once: true });
}

function moveDrag(event: PointerEvent) {
  if (!dragState) return;
  const margin = viewportMargin();
  const top = viewportTop();
  const maxX = Math.max(margin, window.innerWidth - margin - geometry.width);
  const maxY = Math.max(top, window.innerHeight - margin - geometry.height);
  geometry.x = clamp(
    dragState.x + event.clientX - dragState.pointerX,
    margin,
    maxX,
  );
  geometry.y = clamp(
    dragState.y + event.clientY - dragState.pointerY,
    top,
    maxY,
  );
}

function startResize(event: PointerEvent, direction: ResizeDirection) {
  if (
    !expanded.value
    || panelLeaving.value
    || (event.pointerType === "mouse" && event.button !== 0)
  ) {
    return;
  }
  event.preventDefault();
  event.stopPropagation();
  resizeState = {
    pointerX: event.clientX,
    pointerY: event.clientY,
    x: geometry.x,
    y: geometry.y,
    width: geometry.width,
    height: geometry.height,
    direction,
  };
  window.addEventListener("pointermove", moveResize);
  window.addEventListener("pointerup", endInteraction, { once: true });
  window.addEventListener("pointercancel", endInteraction, { once: true });
}

function moveResize(event: PointerEvent) {
  if (!resizeState) return;
  const dx = event.clientX - resizeState.pointerX;
  const dy = event.clientY - resizeState.pointerY;
  const margin = viewportMargin();
  const top = viewportTop();
  const preferredMinWidth = window.innerWidth <= 720 ? 280 : 420;
  const preferredMinHeight = 320;
  const direction = resizeState.direction;
  if (direction.includes("e")) {
    const maxWidth = Math.max(1, window.innerWidth - margin - geometry.x);
    geometry.width = clamp(
      resizeState.width + dx,
      Math.min(preferredMinWidth, maxWidth),
      maxWidth,
    );
  }
  if (direction.includes("w")) {
    const right = resizeState.x + resizeState.width;
    const maxWidth = Math.max(1, right - margin);
    const minWidth = Math.min(preferredMinWidth, maxWidth);
    geometry.x = clamp(
      resizeState.x + dx,
      margin,
      Math.max(margin, right - minWidth),
    );
    geometry.width = right - geometry.x;
  }
  if (direction.includes("s")) {
    const maxHeight = Math.max(1, window.innerHeight - margin - geometry.y);
    geometry.height = clamp(
      resizeState.height + dy,
      Math.min(preferredMinHeight, maxHeight),
      maxHeight,
    );
  }
  if (direction.includes("n")) {
    const bottom = resizeState.y + resizeState.height;
    const maxHeight = Math.max(1, bottom - top);
    const minHeight = Math.min(preferredMinHeight, maxHeight);
    geometry.y = clamp(
      resizeState.y + dy,
      top,
      Math.max(top, bottom - minHeight),
    );
    geometry.height = bottom - geometry.y;
  }
}

function endInteraction() {
  dragState = null;
  resizeState = null;
  window.removeEventListener("pointermove", moveDrag);
  window.removeEventListener("pointermove", moveResize);
  window.removeEventListener("pointerup", endInteraction);
  window.removeEventListener("pointercancel", endInteraction);
}

function startBubbleDrag(event: PointerEvent) {
  if (
    expanded.value
    || panelLeaving.value
    || (event.pointerType === "mouse" && event.button !== 0)
  ) {
    return;
  }
  suppressTriggerClick = false;
  bubbleDragState = {
    pointerId: event.pointerId,
    pointerX: event.clientX,
    pointerY: event.clientY,
    x: bubble.x,
    y: bubble.y,
    moved: false,
  };
  window.addEventListener("pointermove", moveBubbleDrag);
  window.addEventListener("pointerup", endBubbleDrag, { once: true });
  window.addEventListener("pointercancel", endBubbleDrag, { once: true });
}

function moveBubbleDrag(event: PointerEvent) {
  if (!bubbleDragState || event.pointerId !== bubbleDragState.pointerId) {
    return;
  }
  const dx = event.clientX - bubbleDragState.pointerX;
  const dy = event.clientY - bubbleDragState.pointerY;
  if (!bubbleDragState.moved && Math.hypot(dx, dy) > 4) {
    bubbleDragState.moved = true;
  }
  if (!bubbleDragState.moved) return;
  restorePanelBounds = false;
  event.preventDefault();
  const margin = viewportMargin();
  bubble.x = clamp(
    bubbleDragState.x + dx,
    margin,
    Math.max(margin, window.innerWidth - margin - BUBBLE_SIZE),
  );
  bubble.y = clamp(
    bubbleDragState.y + dy,
    margin,
    Math.max(margin, window.innerHeight - margin - BUBBLE_SIZE),
  );
}

function endBubbleDrag() {
  if (bubbleDragState?.moved) {
    suppressTriggerClick = true;
  }
  bubbleDragState = null;
  window.removeEventListener("pointermove", moveBubbleDrag);
  window.removeEventListener("pointerup", endBubbleDrag);
  window.removeEventListener("pointercancel", endBubbleDrag);
}

function handleTriggerClick() {
  if (suppressTriggerClick) {
    suppressTriggerClick = false;
    return;
  }
  expand();
}

function clamp(value: number, minimum: number, maximum: number): number {
  return Math.min(Math.max(value, minimum), Math.max(minimum, maximum));
}

function handleResize() {
  clampBubbleToViewport();
  if (!expanded.value) return;
  const margin = viewportMargin();
  const top = viewportTop();
  const maxWidth = Math.max(1, window.innerWidth - margin * 2);
  const maxHeight = Math.max(1, window.innerHeight - top - margin);
  geometry.width = Math.min(geometry.width, maxWidth);
  geometry.height = Math.min(geometry.height, maxHeight);
  geometry.x = clamp(
    geometry.x,
    margin,
    Math.max(margin, window.innerWidth - margin - geometry.width),
  );
  geometry.y = clamp(
    geometry.y,
    top,
    Math.max(top, window.innerHeight - margin - geometry.height),
  );
}

onMounted(() => {
  clampBubbleToViewport();
  window.addEventListener("keydown", handleKeydown);
  window.addEventListener("resize", handleResize);
});

onBeforeUnmount(() => {
  endInteraction();
  endBubbleDrag();
  if (scrollFrame !== undefined) cancelAnimationFrame(scrollFrame);
  window.removeEventListener("keydown", handleKeydown);
  window.removeEventListener("resize", handleResize);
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
  streamingDraft.value
    ? cleanReportNarrative(streamingDraft.value)
    : streamingBlocks.value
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

const conversationRounds = computed(() =>
  (detailQuery.data.value?.messages ?? [])
    .filter((item) => item.role === "user")
    .map((item) => ({
      id: item.id,
      question:
        blockText(item.content_blocks[0] ?? {}).trim() || "未命名提问",
    })),
);

function scrollToLatest(smooth = false) {
  if (!followLatest.value) return;
  if (scrollFrame !== undefined) {
    cancelAnimationFrame(scrollFrame);
  }
  void nextTick(() => {
    scrollFrame = requestAnimationFrame(() => {
      messagesScrollbar.value?.scrollTo({
        top: 999_999,
        behavior: smooth ? "smooth" : "auto",
      });
      scrollFrame = undefined;
    });
  });
}

function jumpToRound(messageId: number) {
  followLatest.value = false;
  const target = panel.value?.querySelector<HTMLElement>(
    `[data-ask-message-id="${messageId}"]`,
  );
  target?.scrollIntoView({
    behavior: "smooth",
    block: "start",
    inline: "nearest",
  });
}

function handleMessagesScroll(event: Event) {
  const element = event.target as HTMLElement | null;
  if (!element) return;
  const distance =
    element.scrollHeight - element.scrollTop - element.clientHeight;
  followLatest.value = distance < 48;
}

watch(
  () => detailQuery.data.value,
  () => {
    followLatest.value = true;
    scrollToLatest(true);
  },
);

function groundingType(
  value: string,
): "success" | "warning" | "error" | "default" {
  if (value === "fully_grounded") return "success";
  if (value === "partially_grounded") return "warning";
  if (value === "blocked") return "error";
  return "default";
}

function groundingLabel(item: AskAiMessage): string {
  if (item.grounding_status === "fully_grounded") return "证据充分";
  if (item.grounding_status === "partially_grounded") return "部分有据";
  if (item.grounding_status === "blocked") return "证据受限";
  if (item.status === "completed") return "已完成";
  if (item.status === "failed") return "失败";
  return "";
}

function firstTokenLabel(item: AskAiMessage): string {
  if (item.first_token_ms == null) return "首字等待 未采样";
  return `首字等待 ${(item.first_token_ms / 1_000).toFixed(2)} 秒`;
}

function outputSpeedLabel(item: AskAiMessage): string {
  if (!item.stream_duration_ms || (item.output_tokens ?? 0) <= 0) {
    return "输出速度 未采样";
  }
  const tokensPerSecond = item.output_tokens / (item.stream_duration_ms / 1_000);
  return `输出 ${tokensPerSecond.toFixed(1)} tok/s`;
}

function hasTokenUsage(item: AskAiMessage): boolean {
  return (item.input_tokens ?? 0) > 0 || (item.output_tokens ?? 0) > 0;
}
</script>

<template>
  <div class="ask-float-root">
    <Transition
      name="ask-float-panel"
      @after-leave="handlePanelAfterLeave"
    >
      <section
        v-show="expanded"
        ref="panel"
        :class="['ask-float-panel', { 'ask-float-panel--collapsing': panelLeaving }]"
        :style="panelStyle"
        role="dialog"
        aria-label="问 AI"
        @wheel.stop
      >
        <header class="ask-float-header" @pointerdown="startDrag">
          <NSpace align="center" :size="8">
            <strong class="ask-float-title">问 AI</strong>
          </NSpace>
          <NButton
            quaternary
            circle
            size="small"
            aria-label="收起问 AI"
            @click="collapse()"
          >
            <template #icon>
              <NIcon :component="ChevronDownOutline" />
            </template>
          </NButton>
        </header>

        <div class="ask-float-body">
          <NAlert v-if="!runId" type="warning" title="当前估值暂不可解释" />
          <template v-else>
            <div
              :class="[
                'ask-chat-shell',
                { 'ask-chat-shell--history-open': historyExpanded },
              ]"
            >
              <aside v-if="historyExpanded" class="ask-history-sidebar">
                <div class="ask-history-heading">
                  <NText strong>历史对话</NText>
                  <NButton
                    quaternary
                    circle
                    size="tiny"
                    aria-label="折叠历史对话"
                    @click="toggleHistory"
                  >
                    <template #icon>
                      <NIcon :component="ChevronBackOutline" />
                    </template>
                  </NButton>
                </div>
                <NScrollbar class="ask-history-scroll">
                  <NSpace vertical :size="6">
                    <div
                      v-for="conversation in conversationsQuery.data.value ?? []"
                      :key="conversation.id"
                      :class="[
                        'ask-history-item',
                        {
                          'ask-history-item--active':
                            conversation.id === selectedConversationId &&
                            !newConversationMode,
                        },
                      ]"
                      role="button"
                      tabindex="0"
                      @click="selectConversation(conversation.id)"
                      @keydown.enter="selectConversation(conversation.id)"
                    >
                      <span class="ask-history-title">
                        {{ conversation.title }}
                      </span>
                      <span class="ask-history-time">
                        {{ formatDateTime(conversation.updated_at) }}
                      </span>
                      <NButton
                        quaternary
                        circle
                        size="tiny"
                        class="ask-history-delete"
                        :aria-label="`删除对话 ${conversation.title}`"
                        @click.stop="requestDeleteConversation(conversation)"
                      >
                        <template #icon>
                          <NIcon :component="CloseOutline" />
                        </template>
                      </NButton>
                    </div>
                    <NEmpty
                      v-if="!conversationsQuery.data.value?.length"
                      size="small"
                      description="暂无历史对话"
                    />
                  </NSpace>
                </NScrollbar>
              </aside>

              <section class="ask-chat-main">
                <div class="ask-chat-toolbar">
                  <NSpace align="center" :size="8">
                    <NButton
                      v-if="!historyExpanded"
                      size="small"
                      secondary
                      :aria-label="
                        historyExpanded ? '收起历史对话' : '展开历史对话'
                      "
                      @click="toggleHistory"
                    >
                      <template #icon>
                        <NIcon :component="ChatbubblesOutline" />
                      </template>
                      历史
                    </NButton>
                    <NButton
                      size="small"
                      type="primary"
                      aria-label="新对话"
                      @click="newConversation"
                    >
                      <span class="ask-new-chat-content">
                        <NIcon
                          :component="AddOutline"
                          :size="14"
                          aria-hidden="true"
                        />
                        <span>新对话</span>
                      </span>
                    </NButton>
                  </NSpace>
                  <NText strong class="ask-chat-context-label">
                    {{ instrumentName }}
                  </NText>
                </div>

                <NAlert
                  v-if="editTarget"
                  type="info"
                  closable
                  title="正在修改重问"
                  @close="cancelEdit"
                >
                  发送后会删除这条提问及其后的全部消息，再重新生成回答。
                </NAlert>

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
                    v-else-if="newConversationMode"
                    description="新对话已准备好，直接提问即可。"
                  />
                  <NEmpty
                    v-else-if="!conversationsQuery.data.value?.length"
                    description="还没有对话。可以直接提问，AI 会按需载入当前估值上下文。"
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
                  <NEmpty
                    v-else-if="
                      !detailQuery.data.value?.messages.length &&
                      !sendMutation.isPending.value
                    "
                    description="还没有消息，可以直接提问。"
                  />
                  <div v-else class="ask-message-stage">
                    <NScrollbar
                      ref="messagesScrollbar"
                      class="ask-float-scroll"
                      content-style="padding-right: 28px;"
                      @scroll="handleMessagesScroll"
                    >
                      <NSpace vertical :size="10">
                      <NCard
                        v-for="item in detailQuery.data.value?.messages"
                        :key="item.id"
                        :data-ask-message-id="item.id"
                        size="small"
                        :class="['ask-message', `ask-message--${item.role}`]"
                      >
                        <NSpace vertical :size="7">
                          <NSpace align="center" justify="space-between">
                            <NText strong>
                              {{ item.role === "user" ? "你" : "AI" }}
                            </NText>
                            <NSpace align="center" :size="6">
                              <NButton
                                v-if="item.role === 'user'"
                                quaternary
                                size="tiny"
                                :disabled="sendMutation.isPending.value"
                                @click="startEditMessage(item)"
                              >
                                <template #icon>
                                  <NIcon :component="CreateOutline" />
                                </template>
                                修改重问
                              </NButton>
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
                          </NSpace>
                          <template
                            v-for="(block, index) in item.content_blocks"
                            :key="`${item.id}-${index}`"
                          >
                            <MarkdownText
                              v-if="
                                block.type === 'paragraph' &&
                                item.role === 'assistant'
                              "
                              :text="blockText(block)"
                            />
                            <NText
                              v-else-if="block.type === 'paragraph'"
                            >
                              {{ blockText(block) }}
                            </NText>
                            <div v-else-if="block.type === 'section'">
                              <NText strong>{{ block.title }}</NText>
                              <MarkdownText :text="blockText(block)" />
                            </div>
                            <NAlert
                              v-else-if="block.type === 'reasonableness_check'"
                              :type="
                                block.status === 'passed' ? 'success' : 'warning'
                              "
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
                          <div class="ask-message-meta">
                            <span>{{ formatDateTime(item.created_at) }}</span>
                            <template v-if="item.role === 'assistant'">
                              <span v-if="hasTokenUsage(item)">
                                Token {{ item.input_tokens.toLocaleString("zh-CN") }}
                                / {{ item.output_tokens.toLocaleString("zh-CN") }}
                              </span>
                              <span v-if="firstTokenLabel(item)">
                                {{ firstTokenLabel(item) }}
                              </span>
                              <span v-if="outputSpeedLabel(item)">
                                {{ outputSpeedLabel(item) }}
                              </span>
                            </template>
                          </div>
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
                            <NText strong>AI</NText>
                            <NText v-if="streamingStatus" depth="3">
                              {{ streamingStatus }}
                            </NText>
                          </NSpace>
                          <MarkdownText
                            v-if="streamingAnswerText"
                            :text="streamingAnswerText"
                          />
                          <NSpace v-else align="center" :size="8">
                            <NSpin size="small" />
                            <NText depth="3">正在准备回答…</NText>
                          </NSpace>
                        </NSpace>
                      </NCard>
                      </NSpace>
                    </NScrollbar>
                    <div
                      v-if="conversationRounds.length"
                      class="ask-round-rail"
                      aria-label="对话轮次"
                    >
                      <NTooltip
                        v-for="round in conversationRounds"
                        :key="round.id"
                        placement="left"
                        :delay="80"
                      >
                        <template #trigger>
                          <button
                            type="button"
                            class="ask-round-jump"
                            :aria-label="`定位到问题：${round.question}`"
                            @click="jumpToRound(round.id)"
                          >
                            <span class="ask-round-dot" />
                          </button>
                        </template>
                        <span class="ask-round-tooltip-text">
                          {{ round.question }}
                        </span>
                      </NTooltip>
                    </div>
                  </div>
                  <div
                    v-if="
                      staticDemo
                      && !conversationsQuery.data.value?.length
                      && !sendMutation.isPending.value
                    "
                    class="ask-demo-prompts"
                  >
                    <NText depth="3">试试这些问题</NText>
                    <NSpace :size="6" :wrap="true">
                      <NButton
                        v-for="item in demoQuestions"
                        :key="item"
                        size="small"
                        secondary
                        @click="askDemoQuestion(item)"
                      >
                        {{ item }}
                      </NButton>
                    </NSpace>
                  </div>
                </div>

                <div class="ask-composer">
                  <div class="ask-composer-input">
                    <NInput
                      ref="questionInput"
                      v-model:value="question"
                      class="ask-composer-textarea"
                      type="textarea"
                      :bordered="false"
                      :autosize="{ minRows: 1, maxRows: 5 }"
                      placeholder="例如：资产负债情况健康吗？也可以问其他标的。"
                      :disabled="sendMutation.isPending.value"
                      @keydown="handleComposerKeydown"
                    />
                    <div class="ask-composer-actions">
                      <div class="ask-composer-options">
                        <NButton
                          size="small"
                          :type="deepThinking ? 'primary' : 'default'"
                          :secondary="deepThinking"
                          :disabled="sendMutation.isPending.value"
                          :aria-pressed="deepThinking"
                          title="开启后先深度推理再回答，响应会更慢"
                          @click="deepThinking = !deepThinking"
                        >
                          <template #icon>
                            <NIcon :component="BulbOutline" />
                          </template>
                          深度思考
                        </NButton>
                        <NButton
                          size="small"
                          :type="webSearch ? 'primary' : 'default'"
                          :secondary="webSearch"
                          :disabled="sendMutation.isPending.value"
                          :aria-pressed="webSearch"
                          title="允许模型按需检索公开网页，并附带来源"
                          @click="webSearch = !webSearch"
                        >
                          <template #icon>
                            <NIcon :component="GlobeOutline" />
                          </template>
                          联网搜索
                        </NButton>
                        <NButton
                          v-if="editTarget"
                          size="tiny"
                          tertiary
                          @click="cancelEdit"
                        >
                          取消修改
                        </NButton>
                      </div>
                      <NButton
                        type="primary"
                        size="small"
                        :loading="sendMutation.isPending.value"
                        :disabled="!question.trim()"
                        :aria-label="editTarget ? '重新生成' : '发送'"
                        :title="editTarget ? '重新生成（Enter）' : '发送（Enter）'"
                        @click="submitQuestion"
                      >
                        <span class="ask-send-content">
                          <span>{{ editTarget ? "重新生成" : "发送" }}</span>
                          <NIcon
                            :component="ReturnDownForwardOutline"
                            :size="15"
                            aria-hidden="true"
                          />
                        </span>
                      </NButton>
                    </div>
                  </div>
                </div>
              </section>
            </div>
          </template>
        </div>
        <div
          v-for="direction in resizeDirections"
          :key="direction"
          :class="['ask-float-resize-edge', `ask-float-resize-edge--${direction}`]"
          :data-resize-direction="direction"
          @pointerdown="startResize($event, direction)"
        />
      </section>
    </Transition>

    <Transition name="ask-trigger">
      <NButton
        v-if="showTrigger"
        ref="trigger"
        circle
        type="primary"
        class="ask-float-trigger"
        :style="triggerStyle"
        aria-label="展开问 AI"
        @pointerdown="startBubbleDrag"
        @click="handleTriggerClick"
        @keydown="suppressTriggerClick = false"
      >
        <template #icon>
          <NIcon :component="ChatbubblesOutline" :size="24" />
        </template>
      </NButton>
    </Transition>

    <NModal
      :show="Boolean(deleteConversationTarget)"
      preset="card"
      title="确认删除对话"
      :bordered="false"
      :mask-closable="!deleteMutation.isPending.value"
      :close-on-esc="!deleteMutation.isPending.value"
      :closable="!deleteMutation.isPending.value"
      style="width: min(440px, 92vw)"
      @update:show="(show: boolean) => { if (!show) closeDeleteConversation(); }"
    >
      <NText>
        删除“{{ deleteConversationTarget?.title }}”后，这段对话将无法恢复。
      </NText>
      <template #footer>
        <NSpace justify="end">
          <NButton
            :disabled="deleteMutation.isPending.value"
            @click="closeDeleteConversation"
          >
            取消
          </NButton>
          <NButton
            type="error"
            :loading="deleteMutation.isPending.value"
            @click="confirmDeleteConversation"
          >
            确认删除
          </NButton>
        </NSpace>
      </template>
    </NModal>
  </div>
</template>
