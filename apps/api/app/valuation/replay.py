from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.data.packet.builder import sha256_without
from app.valuation.card_builder import assemble_card
from app.valuation.contracts import ModelInputs
from app.valuation.engine import (
    build_calculation_trace,
    merge_model_inputs,
    model_cache_key,
    run_model,
    sha256_json,
)
from app.valuation.publication import (
    PublicationError,
    canonical_json_bytes,
    verify_publication_bundle,
)
from app.valuation.registry import REGISTRY_VERSION, get_model


class TraceVerificationError(ValueError):
    def __init__(self, report: dict[str, Any]) -> None:
        super().__init__(
            "trace verification failed: "
            + "; ".join(
                failure["message"]
                for failure in report.get("failures", [])
            )
        )
        self.report = report


class ReplayError(ValueError):
    pass


@dataclass(frozen=True)
class ReplayResult:
    report: dict[str, Any]
    packet: dict[str, Any]
    model_results: list[dict[str, Any]]
    trace: dict[str, Any]
    card: dict[str, Any]
    source_hashes: dict[str, str]


def verify_trace(bundle_path: Path) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    model_cache_keys: dict[str, str] = {}
    try:
        verification = verify_publication_bundle(bundle_path)
    except PublicationError as exc:
        return _failed_report(
            run_id=None,
            checks=[
                _check(
                    "bundle_integrity",
                    "failed",
                    [],
                    str(exc),
                )
            ],
            failures=[
                {
                    "code": exc.code,
                    "message": str(exc),
                }
            ],
            model_cache_keys=model_cache_keys,
        )

    artifacts = verification.artifacts
    packet = artifacts["valuation_packet"]
    judgment = artifacts["llm_judgment"]
    model_results = artifacts["model_results"]
    trace = artifacts["calculation_trace"]
    assembly_input = artifacts.get("assembly_input")
    run_id = str(trace["run_id"])
    checks.append(
        _check(
            "bundle_integrity",
            "passed",
            [verification.bundle_sha256],
            "bundle and all artifact hashes are valid",
        )
    )

    _record_check(
        checks,
        failures,
        "packet_hash",
        packet.get("packet_sha256") == sha256_without(packet, "packet_sha256"),
        [packet.get("packet_sha256", "")],
        "packet content hash is valid",
        "packet content hash does not match packet_sha256",
    )
    _record_check(
        checks,
        failures,
        "judgment_packet_binding",
        judgment.get("packet_sha256") == packet.get("packet_sha256"),
        [
            judgment.get("packet_sha256", ""),
            packet.get("packet_sha256", ""),
        ],
        "judgment is bound to the packet",
        "judgment packet hash does not match packet",
    )
    if assembly_input is None:
        _record_check(
            checks,
            failures,
            "assembly_input",
            False,
            [],
            "assembly input is present",
            "published bundle has no card_assembly_input_v1 artifact",
        )
    else:
        checks.append(
            _check(
                "assembly_input",
                "passed",
                [sha256_json(assembly_input)],
                "card assembly input is present",
            )
        )

    if trace.get("model_registry_version") != REGISTRY_VERSION:
        _record_check(
            checks,
            failures,
            "registry_version",
            False,
            [
                str(trace.get("model_registry_version")),
                REGISTRY_VERSION,
            ],
            "model registry version is replayable",
            "model registry version is not available in this checkout",
        )
    else:
        checks.append(
            _check(
                "registry_version",
                "passed",
                [REGISTRY_VERSION],
                "model registry version matches this checkout",
            )
        )

    result_by_id = {
        _result_key(result): result
        for result in model_results
        if isinstance(result, dict)
    }
    assumptions = {
        str(item["key"]): item
        for item in judgment.get("assumptions", [])
    }
    for result in model_results:
        model_id = str(result.get("model_id"))
        try:
            definition = get_model(model_id)
        except LookupError:
            definition = None
        if definition is None:
            _record_check(
                checks,
                failures,
                f"model:{model_id}:registry",
                False,
                [model_id],
                "model is registered",
                f"model is not registered: {model_id}",
            )
            continue
        _record_check(
            checks,
            failures,
            f"model:{model_id}:version",
            result.get("model_version") == definition.version,
            [str(result.get("model_version")), definition.version],
            "model version is replayable",
            f"model version is not replayable: {model_id}",
        )
        required = ("input_values", "input_refs", "parameters", "parameters_hash")
        missing = [key for key in required if key not in result]
        if missing:
            _record_check(
                checks,
                failures,
                f"model:{model_id}:inputs",
                False,
                missing,
                "model inputs are recorded",
                f"model result lacks replay inputs: {', '.join(missing)}",
            )
            continue
        parameters = dict(result["parameters"])
        inputs = ModelInputs(
            values=dict(result["input_values"]),
            refs=dict(result["input_refs"]),
            parameters=parameters,
            market=result.get("market"),
        )
        missing_inputs = set(definition.required_inputs) - set(inputs.values)
        _record_check(
            checks,
            failures,
            f"model:{model_id}:required_inputs",
            not missing_inputs,
            sorted(missing_inputs),
            "all required model inputs are recorded",
            f"model result lacks required inputs: {', '.join(sorted(missing_inputs))}",
        )
        _record_check(
            checks,
            failures,
            f"model:{model_id}:parameters_hash",
            result["parameters_hash"] == sha256_json(parameters),
            [result["parameters_hash"]],
            "parameter hash is valid",
            f"parameter hash mismatch: {model_id}",
        )
        input_hash = sha256_json(merge_model_inputs(inputs, parameters))
        _record_check(
            checks,
            failures,
            f"model:{model_id}:input_hash",
            result.get("input_hash") == input_hash,
            [str(result.get("input_hash")), input_hash],
            "input hash is valid",
            f"input hash mismatch: {model_id}",
        )
        expected_cache_key = model_cache_key(
            input_hash=input_hash,
            model_version=definition.version,
            parameters_hash=result["parameters_hash"],
            market=result.get("market"),
        )
        model_cache_keys[_result_key(result)] = expected_cache_key
        _record_check(
            checks,
            failures,
            f"model:{model_id}:cache_key",
            result.get("cache_key") == expected_cache_key,
            [str(result.get("cache_key")), expected_cache_key],
            "model cache key is valid",
            f"model cache key mismatch: {model_id}",
        )
        unresolved = _unresolved_refs(
            inputs.refs,
            packet=packet,
            assumptions=assumptions,
            parameters=parameters,
            result_by_id=result_by_id,
            assembly_input=assembly_input,
            current_result=result,
        )
        _record_check(
            checks,
            failures,
            f"model:{model_id}:refs",
            not unresolved,
            unresolved,
            "all model input references resolve",
            f"unresolved model input refs: {', '.join(unresolved)}",
        )
        try:
            recomputed = run_model(definition, inputs, run_id=run_id)
        except Exception as exc:
            _record_check(
                checks,
                failures,
                f"model:{model_id}:recompute",
                False,
                [model_id],
                "model recomputes",
                f"model recompute failed: {model_id}: {exc}",
            )
            continue
        _record_check(
            checks,
            failures,
            f"model:{model_id}:recompute",
            recomputed == result,
            [result.get("cache_key", "")],
            "model result reproduces exactly",
            f"recomputed model result differs: {model_id}",
        )

    expected_trace = build_calculation_trace(
        run_id=run_id,
        model_results=model_results,
        registry_version=str(trace.get("model_registry_version")),
    )
    _record_check(
        checks,
        failures,
        "calculation_trace",
        trace == expected_trace,
        [str(trace.get("trace_sha256"))],
        "calculation trace reproduces exactly",
        "calculation trace hash or nodes do not match model results",
    )
    status = "failed" if failures else "passed"
    return {
        "schema_version": "1.0",
        "status": status,
        "run_id": run_id,
        "bundle_sha256": verification.bundle_sha256,
        "checks": checks,
        "failures": failures,
        "model_cache_keys": model_cache_keys,
    }


def verify_trace_or_raise(bundle_path: Path) -> dict[str, Any]:
    report = verify_trace(bundle_path)
    if report["status"] != "passed":
        raise TraceVerificationError(report)
    return report


def replay_publication(
    bundle_path: Path,
    *,
    output_dir: Path | None = None,
) -> ReplayResult:
    trace_report = verify_trace_or_raise(bundle_path)
    verification = verify_publication_bundle(
        bundle_path,
        expected_sha256=trace_report.get("bundle_sha256"),
    )
    artifacts = verification.artifacts
    packet = artifacts["valuation_packet"]
    judgment = artifacts["llm_judgment"]
    original_results = artifacts["model_results"]
    original_trace = artifacts["calculation_trace"]
    original_card = artifacts["card"]
    assembly_input = artifacts.get("assembly_input")
    if not isinstance(assembly_input, dict):
        raise ReplayError("bundle has no card assembly input")

    recomputed_results = [
        run_model(
            get_model(str(result["model_id"])),
            ModelInputs(
                values=dict(result["input_values"]),
                refs=dict(result["input_refs"]),
                parameters=dict(result["parameters"]),
                market=result.get("market"),
            ),
            run_id=str(packet["run_id"]),
        )
        for result in original_results
    ]
    recomputed_trace = build_calculation_trace(
        run_id=str(packet["run_id"]),
        model_results=recomputed_results,
        registry_version=str(original_trace["model_registry_version"]),
    )
    if recomputed_trace != original_trace:
        raise ReplayError("recomputed calculation trace differs from bundle")
    rebuilt_card = assemble_card(
        packet=packet,
        judgment=judgment,
        model_results=recomputed_results,
        market_sources=assembly_input["market_sources"],
        macro_refs=assembly_input["macro_refs"],
        generated_at=assembly_input["generated_at"],
        reusable_sections=assembly_input["reusable_sections"],
    )
    if canonical_json_bytes(rebuilt_card) != canonical_json_bytes(original_card):
        raise ReplayError("rebuilt card differs from publication bundle")

    source_hashes = {
        "valuation_packet": sha256_json(packet),
        "model_results": sha256_json(recomputed_results),
        "calculation_trace": sha256_json(recomputed_trace),
        "card": sha256_json(rebuilt_card),
    }
    report = {
        "schema_version": "1.0",
        "status": "passed",
        "run_id": packet["run_id"],
        "bundle_sha256": verification.bundle_sha256,
        "source_hashes": source_hashes,
        "cache_keys": trace_report["model_cache_keys"],
        "checks": trace_report["checks"],
    }
    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        _write_json(output_dir / "valuation_packet.json", packet)
        _write_json(output_dir / "model_results.json", recomputed_results)
        _write_json(output_dir / "calculation_trace.json", recomputed_trace)
        _write_json(output_dir / "card.json", rebuilt_card)
        _write_json(output_dir / "replay_report.json", report)
    return ReplayResult(
        report=report,
        packet=packet,
        model_results=recomputed_results,
        trace=recomputed_trace,
        card=rebuilt_card,
        source_hashes=source_hashes,
    )


def diff_publication_bundles(
    previous_path: Path,
    current_path: Path,
) -> dict[str, Any]:
    previous = verify_publication_bundle(previous_path)
    current = verify_publication_bundle(current_path)
    previous_artifacts = previous.artifacts
    current_artifacts = current.artifacts
    previous_packet = previous_artifacts["valuation_packet"]
    current_packet = current_artifacts["valuation_packet"]
    previous_judgment = previous_artifacts["llm_judgment"]
    current_judgment = current_artifacts["llm_judgment"]

    facts = _diff_indexed(
        previous_packet.get("facts", []),
        current_packet.get("facts", []),
        key="fact_id",
    )
    metrics = _diff_indexed(
        previous_packet.get("derived_metrics", []),
        current_packet.get("derived_metrics", []),
        key="metric_id",
    )
    assumptions = _diff_indexed(
        previous_judgment.get("assumptions", []),
        current_judgment.get("assumptions", []),
        key="key",
    )
    model_outputs = _diff_model_outputs(
        previous_artifacts["model_results"],
        current_artifacts["model_results"],
    )
    card_sections = _diff_card_text(
        previous_artifacts["card"],
        current_artifacts["card"],
    )
    changed_sections = {item["section"] for item in card_sections}
    previous_sections = _section_text_map(previous_artifacts["card"])
    current_sections = _section_text_map(current_artifacts["card"])
    reused_sections = sorted(
        key
        for key in previous_sections.keys() & current_sections.keys()
        if key not in changed_sections
    )
    invalidated = _invalidation_reasons(
        current_artifacts.get("change_set") or {}
    )
    previous_usage = _usage_summary(previous_artifacts.get("llm_usage"))
    current_usage = _usage_summary(current_artifacts.get("llm_usage"))
    current_change_set = current_artifacts.get("change_set") or {}
    current_changes = current_change_set.get("changes", [])
    deterministic_change_types = {
        "price_changed",
        "fx_changed",
        "rate_changed",
        "model_version_changed",
        "model_output_changed",
        "copy_only",
    }
    summary = {
        "facts": len(facts),
        "metrics": len(metrics),
        "assumptions": len(assumptions),
        "model_outputs": len(model_outputs),
        "card_text": len(card_sections),
    }
    return {
        "schema_version": "1.0",
        "from_run_id": previous_packet["run_id"],
        "to_run_id": current_packet["run_id"],
        "from_bundle_sha256": previous.bundle_sha256,
        "to_bundle_sha256": current.bundle_sha256,
        "summary": summary,
        "facts": facts,
        "metrics": metrics,
        "assumptions": assumptions,
        "model_outputs": model_outputs,
        "card_text": card_sections,
        "section_lineage": {
            "changed": sorted(changed_sections),
            "reused": reused_sections,
            "invalidated": invalidated,
        },
        "llm_usage": {
            "from": previous_usage,
            "to": current_usage,
            "price_only_zero_llm_calls": (
                current_usage["available"]
                and current_usage["calls"] == 0
                and current_change_set.get("requires_judgment_llm") is False
                and all(
                    change.get("change_type") in deterministic_change_types
                    and change.get("requires_judgment_llm") is False
                    for change in current_changes
                )
                and any(
                    change.get("change_type") == "price_changed"
                    for change in current_changes
                )
            ),
        },
    }


def read_context_budget(bundle_path: Path) -> dict[str, Any]:
    verification = verify_publication_bundle(bundle_path)
    context = verification.artifacts.get("context_manifest")
    usage = verification.artifacts.get("llm_usage")
    if not isinstance(context, dict):
        raise ReplayError("bundle has no context manifest")
    totals = {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0}
    calls: list[dict[str, Any]] = []
    if isinstance(usage, dict):
        calls = list(usage.get("calls", []))
        for key in totals:
            totals[key] = sum(
                int(call.get(key, 0))
                for call in calls
                if isinstance(call, dict)
            )
    change_set = verification.artifacts.get("change_set") or {}
    return {
        "schema_version": "1.0",
        "run_id": verification.manifest["run_id"],
        "estimated_input_tokens": context.get("estimated_input_tokens", 0),
        "max_input_tokens": context.get("max_input_tokens", 0),
        "selected_evidence_refs": context.get("selected_evidence_refs", []),
        "affected_sections": change_set.get("affected_sections", []),
        "usage": {
            "available": isinstance(usage, dict),
            "calls": len(calls),
            **totals,
        },
    }


def _unresolved_refs(
    refs: Mapping[str, str],
    *,
    packet: dict[str, Any],
    assumptions: dict[str, dict[str, Any]],
    parameters: Mapping[str, Any],
    result_by_id: dict[str, dict[str, Any]],
    assembly_input: dict[str, Any] | None,
    current_result: dict[str, Any],
) -> list[str]:
    fact_ids = {fact["fact_id"] for fact in packet.get("facts", [])}
    metric_ids = {
        metric["metric_id"] for metric in packet.get("derived_metrics", [])
    }
    node_ids = {
        node["node_id"] for node in current_result.get("nodes", [])
    }
    macro_refs = (
        assembly_input.get("macro_refs", {})
        if isinstance(assembly_input, dict)
        else {}
    )
    unresolved: set[str] = set()
    for ref in refs.values():
        if ref in fact_ids or ref in metric_ids:
            continue
        if ref.startswith("assumption:"):
            if ref.split(":", 1)[1] in assumptions:
                continue
        elif ref.startswith("parameter:"):
            if ref.split(":", 1)[1] in parameters:
                continue
        elif ref.startswith("node:"):
            if ref.split(":", 1)[1] in node_ids:
                continue
        elif ref.startswith("model:"):
            if _model_ref_exists(ref, result_by_id):
                continue
        elif ref.startswith("macro:"):
            macro_key = ref.split(":", 1)[1]
            target_ref = macro_refs.get(macro_key)
            if target_ref in fact_ids or target_ref in metric_ids:
                continue
        unresolved.add(ref)
    return sorted(unresolved)


def _model_ref_exists(
    ref: str,
    result_by_id: dict[str, dict[str, Any]],
) -> bool:
    body = ref.removeprefix("model:")
    if ".outputs." in body:
        model_id, key = body.split(".outputs.", 1)
        result = result_by_id.get(model_id)
        return result is not None and key in result.get("outputs", {})
    if ".nodes." in body:
        model_id, node_id = body.split(".nodes.", 1)
        result = result_by_id.get(model_id)
        return result is not None and any(
            node.get("node_id") == node_id for node in result.get("nodes", [])
        )
    return False


def _result_key(result: dict[str, Any]) -> str:
    model_id = str(result.get("model_id"))
    market = result.get("market")
    return f"{model_id}@{market}" if market else model_id


def _diff_indexed(
    previous: list[dict[str, Any]],
    current: list[dict[str, Any]],
    *,
    key: str,
) -> list[dict[str, Any]]:
    before = {str(item[key]): item for item in previous}
    after = {str(item[key]): item for item in current}
    changes = []
    for item_id in sorted(before.keys() | after.keys()):
        old = before.get(item_id)
        new = after.get(item_id)
        if old == new:
            continue
        changes.append(
            {
                "id": item_id,
                "change": _change_kind(old, new),
                "before": old,
                "after": new,
            }
        )
    return changes


def _diff_model_outputs(
    previous: list[dict[str, Any]],
    current: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    before = {result["model_id"]: result.get("outputs", {}) for result in previous}
    after = {result["model_id"]: result.get("outputs", {}) for result in current}
    changes = []
    for model_id in sorted(before.keys() | after.keys()):
        old = before.get(model_id, {})
        new = after.get(model_id, {})
        for key in sorted(old.keys() | new.keys()):
            if old.get(key) != new.get(key):
                changes.append(
                    {
                        "model_id": model_id,
                        "output": key,
                        "before": old.get(key),
                        "after": new.get(key),
                    }
                )
    return changes


def _diff_card_text(
    previous: dict[str, Any],
    current: dict[str, Any],
) -> list[dict[str, Any]]:
    before = _section_text_map(previous)
    after = _section_text_map(current)
    changes = []
    for section_key in sorted(before.keys() | after.keys()):
        old = before.get(section_key, {})
        new = after.get(section_key, {})
        fields = [
            {
                "path": path,
                "before": old.get(path),
                "after": new.get(path),
            }
            for path in sorted(old.keys() | new.keys())
            if old.get(path) != new.get(path)
        ]
        if fields:
            changes.append({"section": section_key, "fields": fields})
    return changes


def _section_text_map(card: dict[str, Any]) -> dict[str, dict[str, str]]:
    sections = card.get("presentation", {}).get("sections", [])
    result: dict[str, dict[str, str]] = {}
    for section in sections:
        key = (
            section["role"]
            if section["market"] == "common"
            else f"{section['role']}:{section['market']}"
        )
        texts: dict[str, str] = {}
        _collect_strings(section, "", texts)
        result[key] = texts
    return result


def _collect_strings(
    value: Any,
    path: str,
    output: dict[str, str],
) -> None:
    if isinstance(value, str):
        output[path or "/"] = value
    elif isinstance(value, dict):
        for key, item in value.items():
            _collect_strings(item, f"{path}/{key}", output)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _collect_strings(item, f"{path}/{index}", output)


def _invalidation_reasons(
    change_set: dict[str, Any],
) -> list[dict[str, Any]]:
    reasons: dict[str, list[str]] = {}
    for change in change_set.get("changes", []):
        reason = str(change.get("reason") or change.get("change_type") or "")
        for section in change.get("affected_sections", []):
            reasons.setdefault(str(section), []).append(reason)
    return [
        {
            "section": section,
            "reasons": list(dict.fromkeys(section_reasons)),
        }
        for section, section_reasons in sorted(reasons.items())
    ]


def _usage_summary(usage: Any) -> dict[str, Any]:
    calls = usage.get("calls", []) if isinstance(usage, dict) else []
    valid_calls = [call for call in calls if isinstance(call, dict)]
    return {
        "available": isinstance(usage, dict),
        "calls": len(valid_calls),
        "input_tokens": sum(int(call.get("input_tokens", 0)) for call in valid_calls),
        "cached_input_tokens": sum(
            int(call.get("cached_input_tokens", 0)) for call in valid_calls
        ),
        "output_tokens": sum(int(call.get("output_tokens", 0)) for call in valid_calls),
    }


def _change_kind(before: Any, after: Any) -> str:
    if before is None:
        return "added"
    if after is None:
        return "removed"
    return "modified"


def _record_check(
    checks: list[dict[str, Any]],
    failures: list[dict[str, Any]],
    check_id: str,
    passed: bool,
    refs: list[str],
    success_message: str,
    failure_message: str,
) -> None:
    status = "passed" if passed else "failed"
    message = success_message if passed else failure_message
    checks.append(_check(check_id, status, refs, message))
    if not passed:
        failures.append(
            {
                "code": check_id,
                "message": message,
                "refs": refs,
            }
        )


def _check(
    check_id: str,
    status: str,
    refs: list[str],
    message: str,
) -> dict[str, Any]:
    return {
        "check_id": check_id,
        "status": status,
        "refs": list(dict.fromkeys(str(ref) for ref in refs if ref)),
        "message": message,
    }


def _failed_report(
    *,
    run_id: str | None,
    checks: list[dict[str, Any]],
    failures: list[dict[str, Any]],
    model_cache_keys: dict[str, str],
) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "status": "failed",
        "run_id": run_id,
        "checks": checks,
        "failures": failures,
        "model_cache_keys": model_cache_keys,
    }


def _write_json(path: Path, payload: Any) -> None:
    path.write_bytes(canonical_json_bytes(payload))
