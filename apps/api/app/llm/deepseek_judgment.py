from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import httpx
from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match

from app.llm.deepseek_chat import parse_token_usage
from app.llm.executor import JudgmentExecutorResult


class DeepSeekJudgmentError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        retryable: bool,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.status_code = status_code


class DeepSeekJudgmentExecutor:
    def __init__(
        self,
        *,
        base_url: str,
        token: str,
        model: str,
        timeout_seconds: float = 300,
        max_output_tokens: int = 32_768,
        thinking: bool = True,
        reasoning_effort: str = "high",
        max_attempts: int = 2,
        retry_backoff_seconds: float = 1.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.max_output_tokens = max_output_tokens
        self.thinking = thinking
        self.reasoning_effort = reasoning_effort
        self.max_attempts = max(1, max_attempts)
        self.retry_backoff_seconds = max(0.0, retry_backoff_seconds)
        self._client = client

    def run(
        self,
        *,
        cwd: Path,
        prompt: str,
        output_schema: Path,
        output_path: Path,
    ) -> JudgmentExecutorResult:
        request_path = cwd / "deepseek.request.json"
        response_path = cwd / "deepseek.response.json"
        error_path = cwd / "deepseek.error.log"
        failure = ""
        try:
            schema_text = output_schema.read_text(encoding="utf-8")
        except OSError as exc:
            failure = f"无法读取判断结果 Schema：{exc}"
            error_path.write_text(failure + "\n", encoding="utf-8")
            return JudgmentExecutorResult(
                exit_code=-1,
                stdout_path=response_path,
                stderr_path=error_path,
                output_path=output_path,
                failure=failure,
            )
        request_payload = self._request_payload(prompt, schema_text)
        request_path.write_text(
            json.dumps(
                request_payload,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        for attempt in range(1, self.max_attempts + 1):
            try:
                response_payload = self._request(request_payload)
                response_path.write_text(
                    json.dumps(
                        response_payload,
                        ensure_ascii=False,
                        indent=2,
                        sort_keys=True,
                    )
                    + "\n",
                    encoding="utf-8",
                )
                content = _response_content(response_payload)
                parsed = _parse_json_object(content)
                _validate_schema(parsed, output_schema)
                output_path.write_text(
                    json.dumps(
                        parsed,
                        ensure_ascii=False,
                        indent=2,
                        sort_keys=True,
                    )
                    + "\n",
                    encoding="utf-8",
                )
                error_path.write_text("", encoding="utf-8")
                return JudgmentExecutorResult(
                    exit_code=0,
                    stdout_path=response_path,
                    stderr_path=error_path,
                    output_path=output_path,
                    usage=parse_token_usage(
                        response_payload["usage"]
                    )
                    if isinstance(response_payload.get("usage"), dict)
                    else None,
                )
            except httpx.HTTPError as exc:
                failure = f"DeepSeek API 连接失败：{exc}"
                retryable = True
            except DeepSeekJudgmentError as exc:
                failure = str(exc)
                retryable = exc.retryable
            if not retryable or attempt >= self.max_attempts:
                break
            time.sleep(self.retry_backoff_seconds * attempt)

        error_path.write_text(failure + "\n", encoding="utf-8")
        return JudgmentExecutorResult(
            exit_code=-1,
            stdout_path=response_path,
            stderr_path=error_path,
            output_path=output_path,
            failure=failure or "DeepSeek 判断任务执行失败",
        )

    def _request_payload(
        self,
        prompt: str,
        schema_text: str,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "你是结构化数据生成器。只返回一个符合任务要求、"
                        "可由 JSON 解析的对象，不要输出代码围栏或额外说明。"
                        "输出必须满足以下 JSON Schema；Schema 只用于约束，"
                        "不要复述或解释它：\n"
                        + schema_text
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            "response_format": {"type": "json_object"},
            "thinking": {
                "type": "enabled" if self.thinking else "disabled"
            },
            "max_tokens": self.max_output_tokens,
            "stream": False,
        }
        if self.thinking:
            payload["reasoning_effort"] = self.reasoning_effort
        return payload

    def _request(self, payload: dict[str, Any]) -> dict[str, Any]:
        client = self._client or httpx.Client(timeout=self.timeout_seconds)
        owns_client = self._client is None
        try:
            response = client.post(
                f"{self.base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.token}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
        finally:
            if owns_client:
                client.close()
        if response.status_code >= 400:
            detail = response.text[:800]
            raise DeepSeekJudgmentError(
                f"DeepSeek API 返回 {response.status_code}：{detail}",
                retryable=response.status_code == 429
                or response.status_code >= 500,
                status_code=response.status_code,
            )
        try:
            decoded = response.json()
        except json.JSONDecodeError as exc:
            raise DeepSeekJudgmentError(
                "DeepSeek API 返回的不是有效 JSON",
                retryable=True,
                status_code=response.status_code,
            ) from exc
        if not isinstance(decoded, dict):
            raise DeepSeekJudgmentError(
                "DeepSeek API 响应必须是 JSON 对象",
                retryable=True,
                status_code=response.status_code,
            )
        return decoded


def _response_content(payload: dict[str, Any]) -> str:
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise DeepSeekJudgmentError(
            "DeepSeek API 响应缺少 choices",
            retryable=True,
        )
    choice = choices[0] if isinstance(choices[0], dict) else {}
    if choice.get("finish_reason") == "length":
        raise DeepSeekJudgmentError(
            "DeepSeek 判断输出达到 token 上限并被截断",
            retryable=False,
        )
    message = choice.get("message")
    message = message if isinstance(message, dict) else {}
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        raise DeepSeekJudgmentError(
            "DeepSeek API 返回了空判断结果",
            retryable=True,
        )
    return content


def _parse_json_object(content: str) -> dict[str, object]:
    text = content.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DeepSeekJudgmentError(
            f"DeepSeek 判断结果不是有效 JSON：{exc}",
            retryable=True,
        ) from exc
    if not isinstance(parsed, dict):
        raise DeepSeekJudgmentError(
            "DeepSeek 判断结果必须是 JSON 对象",
            retryable=True,
        )
    return parsed


def _validate_schema(
    payload: dict[str, object],
    schema_path: Path,
) -> None:
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DeepSeekJudgmentError(
            f"无法读取判断结果 Schema：{exc}",
            retryable=False,
        ) from exc
    error = best_match(Draft202012Validator(schema).iter_errors(payload))
    if error is None:
        return
    path = ".".join(str(item) for item in error.absolute_path)
    location = f"{path}: " if path else ""
    raise DeepSeekJudgmentError(
        f"DeepSeek 判断结果不符合 Schema：{location}{error.message}",
        retryable=True,
    )
