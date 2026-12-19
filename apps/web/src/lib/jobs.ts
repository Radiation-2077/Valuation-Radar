import type { Job } from "@/api/types";

export type JobTagType =
  | "default"
  | "success"
  | "warning"
  | "error"
  | "info";

export type ValuationTaskKind = "initial" | "revaluation" | null;

const PHASE_LABELS: Record<string, string> = {
  queued: "排队",
  preparing: "准备任务",
  retrying_data: "重新抓取数据",
  loading_evidence: "更新证据",
  classifying: "AI 分类",
  building_packet: "构建输入",
  valuing: "分析判断",
  judgment: "AI 判断",
  calculating: "模型计算",
  assembling: "组装数据卡",
  validating: "发布校验",
  fetching: "行情抓取",
  saving_quotes: "写入行情",
  loading_macro: "更新宏观",
  rebuilding_ranking: "重算排名",
  finalizing: "收尾",
  published: "发布完成",
  completed: "完成",
  blocked: "受阻",
  failed: "失败",
  cancelled: "取消",
  interrupted: "中断",
  cancelling: "终止中",
};

export function jobStatusLabel(status: string): string {
  const labels: Record<string, string> = {
    queued: "排队中",
    running: "执行中",
    completed: "已完成",
    success: "成功",
    succeeded: "已完成",
    partial: "部分完成",
    blocked: "更新受阻",
    failed: "失败",
    cancelled: "已取消",
    interrupted: "已中断",
    cancelling: "终止中",
  };
  return labels[status] ?? status;
}

export function jobStatusType(status: string): JobTagType {
  if (status === "succeeded") return "success";
  if (["partial", "blocked", "interrupted", "cancelling"].includes(status)) {
    return "warning";
  }
  if (status === "failed") return "error";
  if (["running", "queued"].includes(status)) return "info";
  return "default";
}

export function jobPhaseLabel(phase: string): string {
  return PHASE_LABELS[phase] ?? phase;
}

export function valuationTaskKind(job: Job): ValuationTaskKind {
  if (job.job_type !== "valuation_refresh") return null;
  const explicit = job.details.valuation_kind;
  if (explicit === "initial" || explicit === "revaluation") return explicit;

  const pipeline = job.details.valuation_pipeline;
  if (!pipeline || typeof pipeline !== "object" || Array.isArray(pipeline)) {
    return null;
  }
  const previousPacketAvailable = (
    pipeline as Record<string, unknown>
  ).previous_packet_available;
  if (previousPacketAvailable === false) return "initial";
  if (previousPacketAvailable === true) return "revaluation";
  return null;
}

export function jobTypeLabel(job: Job): string {
  if (job.job_type === "instrument_data_refresh") return "资料更新";
  if (job.job_type === "market_refresh") return "行情刷新";
  if (job.job_type === "valuation_refresh") {
    const kind = valuationTaskKind(job);
    const retryAttempt = Number(job.details.retry_attempt ?? 0);
    const suffix = retryAttempt > 0 ? ` · 重试${retryAttempt}` : "";
    if (kind === "initial") return `首次估值${suffix}`;
    if (kind === "revaluation") return `重新估值${suffix}`;
    return "估值任务";
  }
  return job.job_type;
}

export function valuationKindLabel(job: Job): string {
  const kind = valuationTaskKind(job);
  if (kind === "initial") return "首次 AI 估值";
  if (kind === "revaluation") return "AI 重新估值";
  return "AI 估值";
}

export function isResumableValuation(job: Job): boolean {
  return (
    job.job_type === "valuation_refresh"
    && ["failed", "blocked", "cancelled", "interrupted"].includes(job.status)
  );
}
