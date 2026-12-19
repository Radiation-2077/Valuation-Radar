from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.models import AiRun

MAX_EVENTS = 30


def build_ai_activity(ai_runs: Sequence[AiRun]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []

    def append(kind: str, message: str) -> None:
        if not message:
            return
        if events and events[-1]["message"] == message:
            return
        events.append(
            {
                "sequence": len(events) + 1,
                "kind": kind,
                "message": message,
            }
        )

    for run in ai_runs:
        metadata = dict(run.metadata_json or {})
        model = run.model_name or run.model or "未配置模型"
        provider = _provider_label(str(metadata.get("provider") or ""))
        endpoint = str(metadata.get("endpoint") or "chat/completions").lstrip("/")
        append(
            "info",
            f"{provider} 请求已发送 · POST /{endpoint} · {model}",
        )
        status = str(run.status or "")
        if status == "running":
            append("info", "等待结构化判断返回")
        elif status == "completed":
            append("success", "结构化判断已返回并通过本地校验")
        elif status == "blocked":
            append("warning", "模型返回受阻判断，等待任务处理")
        elif status == "rejected":
            append("error", "判断结果未通过本地校验")
        elif status == "failed":
            detail = _failure_message(run)
            response_received = (
                run.call_type == "judgment_response"
                or (run.output_tokens or 0) > 0
            )
            label = (
                "模型返回结果校验失败"
                if response_received
                else "DeepSeek API 调用失败"
            )
            append(
                "error",
                (
                    f"{label}：{detail}"
                    if detail
                    else label
                ),
            )
        elif status == "interrupted":
            append("warning", "模型调用被中断")

    return events[-MAX_EVENTS:]


def _provider_label(value: str) -> str:
    if value.lower() == "deepseek":
        return "DeepSeek API"
    return "AI API"


def _failure_message(run: AiRun) -> str:
    error = run.error_json if isinstance(run.error_json, dict) else {}
    message = str(error.get("message") or run.stderr or "").strip()
    compact = " ".join(message.split())
    return compact if len(compact) <= 180 else f"{compact[:180]}…"
