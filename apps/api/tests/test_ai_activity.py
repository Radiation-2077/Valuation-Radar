from __future__ import annotations

from app.models import AiRun
from app.services.ai_activity import build_ai_activity


def test_completed_deepseek_call_uses_direct_api_activity() -> None:
    run = AiRun(
        status="completed",
        model="deepseek-flash",
        model_name="deepseek-flash",
        metadata_json={
            "provider": "deepseek",
            "endpoint": "chat/completions",
        },
    )

    events = build_ai_activity([run])

    assert [event["message"] for event in events] == [
        "DeepSeek API 请求已发送 · POST /chat/completions · deepseek-flash",
        "结构化判断已返回并通过本地校验",
    ]
    assert events[-1]["kind"] == "success"


def test_failed_deepseek_call_surfaces_direct_api_failure() -> None:
    run = AiRun(
        status="failed",
        model="deepseek-v4-pro",
        model_name="deepseek-v4-pro",
        error_json={"message": "DeepSeek API 返回 503"},
        metadata_json={
            "provider": "deepseek",
            "endpoint": "chat/completions",
        },
    )

    events = build_ai_activity([run])

    assert events[-1]["kind"] == "error"
    assert events[-1]["message"] == (
        "DeepSeek API 调用失败：DeepSeek API 返回 503"
    )


def test_failed_validation_is_not_reported_as_api_failure() -> None:
    run = AiRun(
        status="failed",
        model="deepseek-flash",
        model_name="deepseek-flash",
        call_type="judgment_response",
        output_tokens=100,
        error_json={"message": "patch targets a different base judgment"},
        metadata_json={
            "provider": "deepseek",
            "endpoint": "chat/completions",
        },
    )

    events = build_ai_activity([run])

    assert events[-1]["kind"] == "error"
    assert events[-1]["message"] == (
        "模型返回结果校验失败：patch targets a different base judgment"
    )


def test_running_deepseek_call_shows_waiting_state() -> None:
    run = AiRun(
        status="running",
        model="deepseek-flash",
        model_name="deepseek-flash",
        metadata_json={
            "provider": "deepseek",
            "endpoint": "chat/completions",
        },
    )

    events = build_ai_activity([run])

    assert events[-1]["message"] == "等待结构化判断返回"
