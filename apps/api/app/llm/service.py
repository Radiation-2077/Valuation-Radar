from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.data.packet.contracts import validate_contract
from app.llm.context import ContextBundle, estimate_tokens, write_context_bundle
from app.llm.executor import JudgmentExecutor, read_envelope
from app.llm.judgment import (
    DEFAULT_ASSUMPTION_RANGES,
    apply_judgment_patch,
    normalize_evidence_refs,
    normalize_required_return_assumptions,
    validate_judgment,
    validate_patch_evidence,
)
from app.llm.usage import TokenUsage, record_llm_usage
from app.models import AiRun
from app.valuation.engine import sha256_json


class JudgmentExecutionError(RuntimeError):
    pass


class JudgmentTaskBlocked(RuntimeError):
    def __init__(self, payload: dict[str, Any]) -> None:
        super().__init__(str(payload.get("message") or "judgment task blocked"))
        self.payload = payload


@dataclass(frozen=True)
class JudgmentRunResult:
    status: str
    judgment: dict[str, Any] | None
    patch: dict[str, Any] | None
    output_hash: str
    warnings: list[str]
    files: list[Path]
    token_usage: TokenUsage


def run_judgment_task(
    *,
    context: ContextBundle,
    base_judgment: dict[str, Any] | None,
    output_dir: Path,
    executor: JudgmentExecutor,
    assumption_ranges: dict[str, tuple[float, float]] | None = None,
    required_assumptions: tuple[str, ...] = ("long_term_growth",),
    ai_run: AiRun | None = None,
    model_name: str = "deepseek",
    model_version: str = "",
) -> JudgmentRunResult:
    if (context.previous_judgment is None) != (base_judgment is None):
        raise JudgmentExecutionError(
            "context mode and base judgment presence do not match"
        )
    if context.packet_summary["data_quality"]["status"] not in {
        "complete",
        "complete_with_optional_warnings",
    }:
        raise JudgmentExecutionError("packet quality is not accepted for LLM")
    files = write_context_bundle(context, output_dir)
    output_schema = output_dir / "llm_judgment.schema.json"
    output_path = output_dir / "llm_task_result.json"
    execution = executor.run(
        cwd=output_dir,
        prompt=context.prompt,
        output_schema=output_schema,
        output_path=output_path,
    )
    if execution.exit_code != 0:
        raise JudgmentExecutionError(
            execution.failure or f"judgment executor exited {execution.exit_code}"
        )
    if not output_path.is_file():
        raise JudgmentExecutionError("judgment executor did not write task result")
    envelope = read_envelope(output_path)
    envelope = _bind_server_managed_fields(
        envelope,
        context=context,
        incremental=base_judgment is not None,
    )
    validation_summary = _validation_packet_summary(context)
    usage = execution.usage or TokenUsage(
        input_tokens=int(context.manifest["estimated_input_tokens"]),
        cached_input_tokens=0,
        output_tokens=estimate_tokens(
            json.dumps(envelope, ensure_ascii=False, sort_keys=True)
        ),
    )
    if ai_run is not None:
        # Persist response usage before semantic validation. Successful and
        # blocked outcomes overwrite call_type below.
        record_llm_usage(
            ai_run,
            packet_sha256=context.packet_summary["packet_sha256"],
            prompt=context.prompt,
            output=envelope,
            context_manifest=context.manifest,
            context_manifest_path=str(output_dir / "context_manifest.json"),
            token_usage=usage,
            model_name=model_name,
            model_version=model_version,
            call_type="judgment_response",
            affected_sections=context.change_set["affected_sections"],
        )
    validate_contract("llm_task_result_v1", envelope)
    if envelope["status"] == "blocked":
        blocked = envelope["payload"]
        if not isinstance(blocked, dict):
            raise JudgmentExecutionError("blocked payload must be an object")
        validate_contract("llm_task_blocked_v1", blocked)
        blocked_path = _write_json(output_dir / "llm_task_blocked.json", blocked)
        if ai_run is not None:
            record_llm_usage(
                ai_run,
                packet_sha256=context.packet_summary["packet_sha256"],
                prompt=context.prompt,
                output=blocked,
                context_manifest=context.manifest,
                context_manifest_path=str(
                    output_dir / "context_manifest.json"
                ),
                token_usage=usage,
                model_name=model_name,
                model_version=model_version,
                call_type="judgment_blocked",
                affected_sections=context.change_set["affected_sections"],
            )
        files.append(blocked_path)
        raise JudgmentTaskBlocked(blocked)

    payload = envelope["payload"]
    if not isinstance(payload, dict):
        raise JudgmentExecutionError("completed payload must be an object")
    patch_path: Path | None = None
    patch: dict[str, Any] | None = None
    if base_judgment is None:
        judgment = payload
    else:
        patch = payload
        validate_patch_evidence(
            patch,
            packet_summary=validation_summary,
        )
        judgment, _ = apply_judgment_patch(
            base_judgment,
            patch,
            expected_base_sha256=context.manifest["previous_judgment_sha256"] or "",
            expected_packet_sha256=context.packet_summary["packet_sha256"],
        )
    # Fail on the model's actual shape before normalizers assume list/dict types.
    validate_contract("llm_judgment_v1", judgment)
    judgment = normalize_required_return_assumptions(
        judgment,
        packet_summary=validation_summary,
    )
    judgment = normalize_evidence_refs(
        judgment,
        packet_summary=validation_summary,
    )
    validation = validate_judgment(
        judgment,
        packet_summary=validation_summary,
        allowed_model_registry=context.allowed_model_registry,
        assumption_ranges=(
            DEFAULT_ASSUMPTION_RANGES
            if assumption_ranges is None
            else assumption_ranges
        ),
        required_assumptions=required_assumptions,
    )
    if patch is not None:
        patch_path = _write_json(
            output_dir / "llm_judgment_patch.json",
            patch,
        )
        files.append(patch_path)
    judgment_path = _write_json(
        output_dir / "llm_judgment.json",
        judgment,
    )
    files.append(judgment_path)
    output_hash = sha256_json(judgment)
    if ai_run is not None:
        record_llm_usage(
            ai_run,
            packet_sha256=context.packet_summary["packet_sha256"],
            prompt=context.prompt,
            output=judgment,
            context_manifest=context.manifest,
            context_manifest_path=str(output_dir / "context_manifest.json"),
            token_usage=usage,
            model_name=model_name,
            model_version=model_version,
            call_type="judgment",
            affected_sections=context.change_set["affected_sections"],
        )
    return JudgmentRunResult(
        status="completed",
        judgment=judgment,
        patch=patch,
        output_hash=output_hash,
        warnings=validation.warnings,
        files=files,
        token_usage=usage,
    )


def _validation_packet_summary(
    context: ContextBundle,
) -> dict[str, Any]:
    summary = dict(context.packet_summary)
    evidence_index = [
        dict(item)
        for item in summary.get("evidence_index", [])
        if isinstance(item, dict)
    ]
    known = {
        str(item.get("ref") or "")
        for item in evidence_index
    }
    for ref, evidence in context.affected_evidence.items():
        if ref in known or not isinstance(evidence, dict):
            continue
        evidence_index.append(
            {
                "ref": ref,
                "label": str(
                    evidence.get("metric_code")
                    or evidence.get("label")
                    or ""
                ),
                "source_id": str(
                    evidence.get("source_snapshot_id")
                    or evidence.get("source_id")
                    or ""
                ),
            }
        )
        known.add(ref)
    summary["evidence_index"] = evidence_index
    return summary


def _write_json(path: Path, payload: dict[str, Any]) -> Path:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)
    return path


def _bind_server_managed_fields(
    envelope: dict[str, object],
    *,
    context: ContextBundle,
    incremental: bool,
) -> dict[str, object]:
    if envelope.get("status") != "completed":
        return envelope
    payload = envelope.get("payload")
    if not isinstance(payload, dict):
        return envelope
    bound = dict(payload)
    bound["packet_sha256"] = context.packet_summary["packet_sha256"]
    if incremental:
        previous_hash = context.manifest.get("previous_judgment_sha256")
        if isinstance(previous_hash, str) and previous_hash:
            bound["base_judgment_sha256"] = previous_hash
    return {**envelope, "payload": bound}
