from __future__ import annotations

import copy
from typing import Any

from app.data.packet.contracts import validate_contract
from app.valuation.engine import sha256_json

ALLOWED_TOP_LEVEL = {
    "path_decision",
    "quality_judgment",
    "assumptions",
    "model_selection",
    "warnings",
}


class PatchBaseMismatch(ValueError):
    pass


class InvalidPatch(ValueError):
    pass


def apply_judgment_patch(
    current_judgment: dict[str, Any],
    patch: dict[str, Any],
    *,
    expected_base_sha256: str,
    expected_packet_sha256: str,
) -> tuple[dict[str, Any], str]:
    validate_contract("llm_judgment_patch_v1", patch)
    actual_base_sha256 = sha256_json(current_judgment)
    if actual_base_sha256 != expected_base_sha256:
        raise PatchBaseMismatch("judgment base hash does not match published base")
    if patch["base_judgment_sha256"] != expected_base_sha256:
        raise PatchBaseMismatch("patch targets a different base judgment")
    if current_judgment.get("packet_sha256") != expected_packet_sha256:
        raise PatchBaseMismatch("current judgment belongs to a different packet")
    if patch["packet_sha256"] != expected_packet_sha256:
        raise PatchBaseMismatch("patch targets a different packet")

    updated = copy.deepcopy(current_judgment)
    for operation in patch["operations"]:
        _apply_operation(updated, operation)
    validate_contract("llm_judgment_v1", updated)
    return updated, sha256_json(updated)


def _apply_operation(document: dict[str, Any], operation: dict[str, Any]) -> None:
    tokens = _parse_pointer(operation["path"])
    if not tokens or tokens[0] not in ALLOWED_TOP_LEVEL:
        raise InvalidPatch(
            f"judgment patch cannot modify top-level field: {operation['path']}"
        )
    parent: Any = document
    for token in tokens[:-1]:
        parent = _descend(parent, token)
    final = tokens[-1]
    op = operation["op"]
    if isinstance(parent, dict):
        _apply_mapping_op(parent, final, op, operation["value"])
    elif isinstance(parent, list):
        _apply_list_op(parent, final, op, operation["value"])
    else:
        raise InvalidPatch(f"cannot patch scalar at {operation['path']}")


def _parse_pointer(path: str) -> list[str]:
    if not path.startswith("/"):
        raise InvalidPatch("judgment patch path must be a JSON pointer")
    return [
        token.replace("~1", "/").replace("~0", "~")
        for token in path[1:].split("/")
    ]


def _descend(parent: Any, token: str) -> Any:
    if isinstance(parent, dict):
        if token not in parent:
            raise InvalidPatch(f"path segment does not exist: {token}")
        return parent[token]
    if isinstance(parent, list):
        index = _list_index(token, parent, allow_end=False)
        return parent[index]
    raise InvalidPatch("patch path descends through a scalar")


def _apply_mapping_op(
    parent: dict[str, Any],
    key: str,
    op: str,
    value: Any,
) -> None:
    if op == "remove":
        if key not in parent:
            raise InvalidPatch(f"cannot remove missing key: {key}")
        del parent[key]
    elif op == "replace":
        if key not in parent:
            raise InvalidPatch(f"cannot replace missing key: {key}")
        parent[key] = value
    elif op == "add":
        parent[key] = value
    else:
        raise InvalidPatch(f"unsupported patch operation: {op}")


def _apply_list_op(
    parent: list[Any],
    token: str,
    op: str,
    value: Any,
) -> None:
    if op == "add" and token == "-":
        parent.append(value)
        return
    index = _list_index(token, parent, allow_end=op == "add")
    if op == "remove":
        parent.pop(index)
    elif op == "replace":
        parent[index] = value
    elif op == "add":
        parent.insert(index, value)
    else:
        raise InvalidPatch(f"unsupported patch operation: {op}")


def _list_index(token: str, parent: list[Any], *, allow_end: bool) -> int:
    if not token.isdigit():
        raise InvalidPatch(f"list index must be numeric: {token}")
    index = int(token)
    limit = len(parent) if allow_end else len(parent) - 1
    if index < 0 or index > limit:
        raise InvalidPatch(f"list index out of range: {index}")
    return index
