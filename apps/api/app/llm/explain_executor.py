from __future__ import annotations

import os
import signal
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.llm.usage import TokenUsage
from app.services.codex_activity import extract_codex_usage


@dataclass(frozen=True)
class ExplanationExecutorResult:
    exit_code: int
    stdout_path: Path
    stderr_path: Path
    output_path: Path
    timed_out: bool = False
    failure: str = ""
    usage: TokenUsage | None = None


class ExplanationExecutor(Protocol):
    def run(
        self,
        *,
        cwd: Path,
        prompt: str,
        output_schema: Path,
        output_path: Path,
    ) -> ExplanationExecutorResult: ...


class CodexExplanationExecutor:
    def __init__(
        self,
        *,
        binary: str = "codex",
        timeout_seconds: int = 300,
        model: str | None = None,
    ) -> None:
        self.binary = binary
        self.timeout_seconds = timeout_seconds
        self.model = model

    def run(
        self,
        *,
        cwd: Path,
        prompt: str,
        output_schema: Path,
        output_path: Path,
    ) -> ExplanationExecutorResult:
        stdout_path = cwd / "codex.stdout.jsonl"
        stderr_path = cwd / "codex.stderr.log"
        command = build_codex_explanation_command(
            binary=self.binary,
            cwd=cwd,
            prompt=prompt,
            output_schema=output_schema,
            output_path=output_path,
            model=self.model,
        )
        timed_out = False
        failure = ""
        try:
            with (
                stdout_path.open("w", encoding="utf-8") as stdout_file,
                stderr_path.open("w", encoding="utf-8") as stderr_file,
            ):
                process = subprocess.Popen(
                    command,
                    cwd=cwd,
                    stdin=subprocess.DEVNULL,
                    stdout=stdout_file,
                    stderr=stderr_file,
                    text=True,
                    start_new_session=True,
                )
                try:
                    exit_code = process.wait(timeout=self.timeout_seconds)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    _terminate_process_group(process)
                    exit_code = -1
                    failure = "Codex explanation execution timed out"
        except OSError as exc:
            exit_code = -1
            failure = f"Codex explanation execution failed to start: {exc}"
            stdout_path.write_text("", encoding="utf-8")
            stderr_path.write_text(failure, encoding="utf-8")

        stdout = (
            stdout_path.read_text(encoding="utf-8", errors="replace")
            if stdout_path.is_file()
            else ""
        )
        usage_data = extract_codex_usage(stdout)
        usage = (
            TokenUsage(
                input_tokens=int(usage_data.get("input_tokens", 0)),
                cached_input_tokens=int(usage_data.get("cached_input_tokens", 0)),
                output_tokens=int(usage_data.get("output_tokens", 0)),
                reasoning_output_tokens=int(
                    usage_data.get("reasoning_output_tokens", 0)
                ),
            )
            if usage_data is not None
            else None
        )
        if exit_code != 0 and not failure:
            stderr = (
                stderr_path.read_text(encoding="utf-8", errors="replace")
                if stderr_path.is_file()
                else ""
            )
            failure = stderr.strip() or f"Codex exited with code {exit_code}"
        return ExplanationExecutorResult(
            exit_code=exit_code,
            stdout_path=stdout_path,
            stderr_path=stderr_path,
            output_path=output_path,
            timed_out=timed_out,
            failure=failure,
            usage=usage,
        )


def build_codex_explanation_command(
    *,
    binary: str,
    cwd: Path,
    prompt: str,
    output_schema: Path,
    output_path: Path,
    model: str | None = None,
) -> list[str]:
    command = [
        binary,
        "exec",
        "--json",
        "--skip-git-repo-check",
        "--sandbox",
        "workspace-write",
        "--config",
        "sandbox_workspace_write.network_access=false",
        "--output-schema",
        str(output_schema),
        "--output-last-message",
        str(output_path),
        "-C",
        str(cwd),
    ]
    if model:
        command.extend(["--model", model])
    command.append(prompt)
    return command


def _terminate_process_group(process: subprocess.Popen[str]) -> None:
    try:
        os.killpg(os.getpgid(process.pid), signal.SIGTERM)
    except (OSError, ProcessLookupError):
        process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
