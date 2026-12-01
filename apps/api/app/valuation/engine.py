from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from typing import Any

from app.data.packet.contracts import validate_contract
from app.valuation.contracts import (
    ModelCalculation,
    ModelDefinition,
    ModelInputs,
    ModelNode,
)


class ModelExecutionError(ValueError):
    pass


@dataclass(frozen=True)
class ModelCacheStats:
    computed: tuple[str, ...]
    reused: tuple[str, ...]


def run_model(
    definition: ModelDefinition,
    inputs: ModelInputs,
    *,
    run_id: str,
) -> dict[str, Any]:
    missing = [
        key for key in definition.required_inputs if key not in inputs.values
    ]
    if missing:
        raise ModelExecutionError(
            f"{definition.model_id} missing inputs: {', '.join(missing)}"
        )
    parameters = {
        **definition.parameter_defaults,
        **inputs.parameters,
    }
    input_identity = merge_model_inputs(inputs, parameters)
    input_hash = sha256_json(input_identity)
    parameters_hash = sha256_json(parameters)
    cache_key = model_cache_key(
        input_hash=input_hash,
        model_version=definition.version,
        parameters_hash=parameters_hash,
        market=inputs.market,
    )
    calculation = definition.calculator(
        ModelInputs(
            values=dict(inputs.values),
            refs=dict(inputs.refs),
            parameters=parameters,
            market=inputs.market,
        )
    )
    _validate_calculation(definition, calculation)
    result: dict[str, Any] = {
        "schema_version": "1.0",
        "run_id": run_id,
        "model_id": definition.model_id,
        "model_version": definition.version,
        "input_hash": input_hash,
        "parameters_hash": parameters_hash,
        "input_values": dict(inputs.values),
        "input_refs": dict(inputs.refs),
        "market": inputs.market,
        "parameters": parameters,
        "cache_key": cache_key,
        "outputs": calculation.outputs,
        "nodes": [
            {
                "node_id": node.node_id,
                "kind": node.kind,
                "formula_id": node.formula_id,
                "inputs": node.inputs,
                "output": node.output,
                "output_hash": sha256_json(
                    {
                        "node_id": node.node_id,
                        "formula_id": node.formula_id,
                        "inputs": node.inputs,
                        "output": node.output,
                    }
                ),
            }
            for node in calculation.nodes
        ],
    }
    validate_contract("model_result_v1", result)
    return result


def build_calculation_trace(
    *,
    run_id: str,
    model_results: list[dict[str, Any]],
    registry_version: str,
) -> dict[str, Any]:
    trace: dict[str, Any] = {
        "schema_version": "1.0",
        "run_id": run_id,
        "model_registry_version": registry_version,
        "models": [
            {
                "model_id": result["model_id"],
                "model_version": result["model_version"],
                "input_hash": result["input_hash"],
                "market": result.get("market"),
                "nodes": result["nodes"],
            }
            for result in model_results
        ],
        "trace_sha256": "",
    }
    content = dict(trace)
    content["trace_sha256"] = ""
    trace["trace_sha256"] = sha256_json(content)
    validate_contract("calculation_trace_v1", trace)
    return trace


def execute_models(
    *,
    run_id: str,
    jobs: list[tuple[ModelDefinition, ModelInputs]],
    registry_version: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    results = [
        run_model(definition, inputs, run_id=run_id)
        for definition, inputs in jobs
    ]
    trace = build_calculation_trace(
        run_id=run_id,
        model_results=results,
        registry_version=registry_version,
    )
    return results, trace


def execute_models_cached(
    *,
    run_id: str,
    jobs: list[tuple[ModelDefinition, ModelInputs]],
    registry_version: str,
    cache: dict[str, dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any], ModelCacheStats]:
    result_cache = cache if cache is not None else {}
    results: list[dict[str, Any]] = []
    computed: list[str] = []
    reused: list[str] = []
    for definition, inputs in jobs:
        parameters = {
            **definition.parameter_defaults,
            **inputs.parameters,
        }
        input_hash = sha256_json(merge_model_inputs(inputs, parameters))
        parameters_hash = sha256_json(parameters)
        cache_key = model_cache_key(
            input_hash=input_hash,
            model_version=definition.version,
            parameters_hash=parameters_hash,
            market=inputs.market,
        )
        cached = result_cache.get(cache_key)
        if cached is not None:
            result = dict(cached)
            result["run_id"] = run_id
            reused.append(definition.model_id)
        else:
            result = run_model(definition, inputs, run_id=run_id)
            result_cache[cache_key] = json.loads(
                json.dumps(result, ensure_ascii=False, sort_keys=True)
            )
            computed.append(definition.model_id)
        results.append(result)
    trace = build_calculation_trace(
        run_id=run_id,
        model_results=results,
        registry_version=registry_version,
    )
    return results, trace, ModelCacheStats(
        computed=tuple(computed),
        reused=tuple(reused),
    )


def merge_model_inputs(
    inputs: ModelInputs,
    parameters: dict[str, Any],
) -> dict[str, Any]:
    return {
        "values": inputs.values,
        "refs": inputs.refs,
        "parameters": parameters,
        "market": inputs.market,
    }


def model_cache_key(
    *,
    input_hash: str,
    model_version: str,
    parameters_hash: str,
    market: str | None = None,
) -> str:
    return sha256_json(
        {
            "input_hash": input_hash,
            "model_version": model_version,
            "parameters_hash": parameters_hash,
            "market": market,
        }
    )


def registry_fingerprint(definitions: list[ModelDefinition]) -> str:
    return sha256_json(
        [
            {
                "model_id": definition.model_id,
                "version": definition.version,
                "paths": sorted(definition.paths),
                "required_inputs": list(definition.required_inputs),
                "output_keys": list(definition.output_keys),
                "formula": {
                    "formula_id": definition.formula.formula_id,
                    "version": definition.formula.version,
                    "latex": definition.formula.latex,
                    "description": definition.formula.description,
                },
                "calculator": (
                    f"{definition.calculator.__module__}."
                    f"{definition.calculator.__qualname__}"
                ),
            }
            for definition in definitions
        ]
    )


def make_node(
    definition: ModelDefinition,
    *,
    node_id: str,
    inputs: dict[str, str],
    output: float,
    kind: str = "formula",
) -> ModelNode:
    return ModelNode(
        node_id=node_id,
        kind=kind,
        formula_id=definition.formula.formula_id,
        inputs=inputs,
        output=output,
    )


def sha256_json(payload: Any) -> str:
    return "sha256:" + hashlib.sha256(
        json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def _validate_calculation(
    definition: ModelDefinition,
    calculation: ModelCalculation,
) -> None:
    missing_outputs = set(definition.output_keys) - set(calculation.outputs)
    if missing_outputs:
        raise ModelExecutionError(
            f"{definition.model_id} missing outputs: {', '.join(sorted(missing_outputs))}"
        )
    for key, value in calculation.outputs.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ModelExecutionError(
                f"{definition.model_id}.{key} must be numeric"
            )
        if not math.isfinite(float(value)):
            raise ModelExecutionError(
                f"{definition.model_id}.{key} is not finite"
            )
    node_ids = [node.node_id for node in calculation.nodes]
    if not node_ids or len(node_ids) != len(set(node_ids)):
        raise ModelExecutionError(
            f"{definition.model_id} must emit unique calculation nodes"
        )
    for node in calculation.nodes:
        if (
            node.formula_id is not None
            and node.formula_id != definition.formula.formula_id
        ):
            raise ModelExecutionError(
                f"{node.node_id} formula does not match registry entry"
            )
        if not math.isfinite(float(node.output)):
            raise ModelExecutionError(f"{node.node_id} output is not finite")
