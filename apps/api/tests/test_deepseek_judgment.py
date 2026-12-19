from __future__ import annotations

import json
from pathlib import Path

import httpx

from app.llm.deepseek_judgment import DeepSeekJudgmentExecutor


def _schema(path: Path) -> Path:
    path.write_text(
        json.dumps(
            {
                "type": "object",
                "additionalProperties": False,
                "required": ["schema_version", "status", "payload"],
                "properties": {
                    "schema_version": {"const": "1.0"},
                    "status": {"const": "completed"},
                    "payload": {
                        "type": "object",
                        "required": ["conclusion"],
                        "properties": {
                            "conclusion": {"type": "string"}
                        },
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    return path


def test_deepseek_judgment_uses_json_mode_and_writes_validated_output(
    tmp_path: Path,
) -> None:
    seen: dict[str, object] = {}
    result_payload = {
        "schema_version": "1.0",
        "status": "completed",
        "payload": {"conclusion": "估值判断完成"},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["authorization"] = request.headers.get("authorization")
        seen["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "model": "deepseek-v4-pro",
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                result_payload,
                                ensure_ascii=False,
                            )
                        }
                    }
                ],
                "usage": {
                    "prompt_tokens": 900,
                    "completion_tokens": 120,
                    "prompt_tokens_details": {"cached_tokens": 300},
                    "completion_tokens_details": {"reasoning_tokens": 80},
                },
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    executor = DeepSeekJudgmentExecutor(
        base_url="https://api.deepseek.com",
        token="sk-test",
        model="deepseek-v4-pro",
        client=client,
    )
    output_path = tmp_path / "result.json"
    result = executor.run(
        cwd=tmp_path,
        prompt="根据证据输出判断 JSON",
        output_schema=_schema(tmp_path / "schema.json"),
        output_path=output_path,
    )

    assert result.exit_code == 0
    assert result.failure == ""
    assert json.loads(output_path.read_text(encoding="utf-8")) == result_payload
    assert seen["url"] == "https://api.deepseek.com/chat/completions"
    assert seen["authorization"] == "Bearer sk-test"
    request_payload = seen["payload"]
    assert isinstance(request_payload, dict)
    assert request_payload["model"] == "deepseek-v4-pro"
    assert request_payload["response_format"] == {"type": "json_object"}
    assert request_payload["thinking"] == {"type": "enabled"}
    assert request_payload["reasoning_effort"] == "high"
    assert request_payload["max_tokens"] == 32_768
    assert request_payload["stream"] is False
    messages = request_payload["messages"]
    assert isinstance(messages, list)
    assert "JSON Schema" in messages[0]["content"]
    assert "schema_version" in messages[0]["content"]
    assert (tmp_path / "deepseek.request.json").is_file()
    assert result.usage is not None
    assert result.usage.input_tokens == 900
    assert result.usage.cached_input_tokens == 300
    assert result.usage.output_tokens == 120
    assert result.usage.reasoning_output_tokens == 80
    client.close()


def test_deepseek_judgment_retries_invalid_json(tmp_path: Path) -> None:
    calls = 0
    valid = {
        "schema_version": "1.0",
        "status": "completed",
        "payload": {"conclusion": "重试成功"},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        del request
        calls += 1
        content = "not json" if calls == 1 else json.dumps(valid, ensure_ascii=False)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": content}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    executor = DeepSeekJudgmentExecutor(
        base_url="https://api.deepseek.com",
        token="sk-test",
        model="deepseek-flash",
        max_attempts=2,
        retry_backoff_seconds=0,
        client=client,
    )
    output_path = tmp_path / "result.json"
    result = executor.run(
        cwd=tmp_path,
        prompt="输出 JSON",
        output_schema=_schema(tmp_path / "schema.json"),
        output_path=output_path,
    )

    assert result.exit_code == 0
    assert calls == 2
    assert json.loads(output_path.read_text(encoding="utf-8")) == valid
    client.close()


def test_deepseek_judgment_can_disable_thinking_for_classification() -> None:
    executor = DeepSeekJudgmentExecutor(
        base_url="https://api.deepseek.com",
        token="sk-test",
        model="deepseek-flash",
        max_output_tokens=2_048,
        thinking=False,
    )

    payload = executor._request_payload("classify", "{}")

    assert payload["thinking"] == {"type": "disabled"}
    assert "reasoning_effort" not in payload
    assert payload["max_tokens"] == 2_048


def test_deepseek_judgment_does_not_retry_authentication_errors(
    tmp_path: Path,
) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        del request
        calls += 1
        return httpx.Response(401, text="invalid token")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    executor = DeepSeekJudgmentExecutor(
        base_url="https://api.deepseek.com",
        token="sk-test",
        model="deepseek-flash",
        max_attempts=2,
        retry_backoff_seconds=0,
        client=client,
    )
    result = executor.run(
        cwd=tmp_path,
        prompt="输出 JSON",
        output_schema=_schema(tmp_path / "schema.json"),
        output_path=tmp_path / "result.json",
    )

    assert result.exit_code == -1
    assert calls == 1
    assert "401" in result.failure
    client.close()


def test_deepseek_judgment_fails_fast_when_output_is_truncated(
    tmp_path: Path,
) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        del request
        calls += 1
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {"content": '{"schema_version": "1.0"'},
                    }
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    executor = DeepSeekJudgmentExecutor(
        base_url="https://api.deepseek.com",
        token="sk-test",
        model="deepseek-flash",
        max_attempts=2,
        retry_backoff_seconds=0,
        client=client,
    )
    result = executor.run(
        cwd=tmp_path,
        prompt="输出 JSON",
        output_schema=_schema(tmp_path / "schema.json"),
        output_path=tmp_path / "result.json",
    )

    assert result.exit_code == -1
    assert "token 上限" in result.failure
    assert calls == 1
    client.close()
