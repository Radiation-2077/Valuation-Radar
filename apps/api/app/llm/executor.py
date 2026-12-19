from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.llm.usage import TokenUsage


@dataclass(frozen=True)
class JudgmentExecutorResult:
    exit_code: int
    stdout_path: Path
    stderr_path: Path
    output_path: Path
    timed_out: bool = False
    failure: str = ""
    usage: TokenUsage | None = None


class JudgmentExecutor(Protocol):
    def run(
        self,
        *,
        cwd: Path,
        prompt: str,
        output_schema: Path,
        output_path: Path,
    ) -> JudgmentExecutorResult: ...


def read_envelope(path: Path) -> dict[str, object]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"judgment output is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("judgment output must be an object")
    return payload
