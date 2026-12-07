from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from app.models import AiRun
from app.valuation.engine import sha256_json


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    reasoning_output_tokens: int = 0


def record_llm_usage(
    ai_run: AiRun,
    *,
    packet_sha256: str,
    prompt: str,
    output: dict[str, Any],
    context_manifest: dict[str, Any],
    context_manifest_path: str,
    token_usage: TokenUsage,
    model_name: str,
    model_version: str,
    call_type: str,
    affected_sections: list[str],
) -> None:
    ai_run.input_packet_sha256 = packet_sha256
    ai_run.prompt_sha256 = "sha256:" + hashlib.sha256(
        prompt.encode("utf-8")
    ).hexdigest()
    ai_run.output_sha256 = sha256_json(output)
    ai_run.model_name = model_name
    ai_run.model_version = model_version
    ai_run.call_type = call_type
    ai_run.context_manifest_path = context_manifest_path
    ai_run.context_manifest_sha256 = sha256_json(context_manifest)
    ai_run.input_tokens = token_usage.input_tokens
    ai_run.cached_input_tokens = token_usage.cached_input_tokens
    ai_run.output_tokens = token_usage.output_tokens
    ai_run.metadata_json = {
        **(ai_run.metadata_json or {}),
        "reasoning_output_tokens": token_usage.reasoning_output_tokens,
    }
    ai_run.affected_sections_json = affected_sections
