from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from app.data.packet.contracts import PacketContractError, validate_contract
from app.services.card_contract import CardContractError, validate_v1_2_card
from app.valuation.engine import sha256_json

ARTIFACT_FILES = {
    "run_manifest": "run_manifest.json",
    "collection_result": "collection_result.json",
    "source_attempts": "source_attempts.json",
    "source_snapshot_manifest": "source_snapshot_manifest.json",
    "valuation_packet": "valuation_packet.json",
    "valuation_packet_summary": "valuation_packet_summary.json",
    "change_set_pre_model": "change_set.pre_model.json",
    "change_set": "change_set.json",
    "context_manifest": "context_manifest.json",
    "assembly_input": "card_assembly_input.json",
    "llm_usage": "llm_usage.json",
    "llm_judgment": "llm_judgment.json",
    "model_results": "model_results.json",
    "calculation_trace": "calculation_trace.json",
    "card": "card.json",
    "validation_report": "validation_report.json",
}
OPTIONAL_ARTIFACTS = {"context_manifest", "assembly_input", "llm_usage"}
BUNDLE_FILENAME = "publication_bundle.json"
BUNDLE_ALGORITHM = "sha256-canonical-manifest-v1"
class PublicationError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class BundlePublication:
    path: Path
    bundle_sha256: str
    manifest: dict[str, Any]


@dataclass(frozen=True)
class BundleVerification:
    path: Path
    bundle_sha256: str
    manifest: dict[str, Any]
    artifacts: dict[str, Any]


def canonical_json_bytes(payload: Any) -> bytes:
    return (
        json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8")


def publish_publication_bundle(
    *,
    output_root: Path,
    run_id: str,
    instrument_id: int,
    analysis_date: str,
    created_at: str,
    artifacts: Mapping[str, Any],
    snapshot_files: Mapping[str, bytes | Path] | None = None,
) -> BundlePublication:
    if not run_id or len(run_id) > 100 or any(
        char in run_id for char in ("/", "\\", "\x00")
    ):
        raise PublicationError(
            "invalid_run_id",
            "run_id must be non-empty, at most 100 characters, and contain no path separators",
        )
    missing = {
        key
        for key in ARTIFACT_FILES
        if key not in OPTIONAL_ARTIFACTS and key not in artifacts
    }
    if snapshot_files is not None:
        missing.discard("source_snapshot_manifest")
    if missing:
        raise PublicationError(
            "missing_bundle_artifact",
            "missing bundle artifacts: " + ", ".join(sorted(missing)),
        )
    unknown = set(artifacts) - set(ARTIFACT_FILES)
    if unknown:
        raise PublicationError(
            "unknown_bundle_artifact",
            "unknown bundle artifacts: " + ", ".join(sorted(unknown)),
        )

    root = output_root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    directory_name = _bundle_directory_name(run_id)
    final_path = root / directory_name
    if final_path.exists():
        raise PublicationError(
            "bundle_already_exists",
            f"publication bundle already exists: {run_id}",
        )
    staging = root / f".staging-{directory_name}-{uuid.uuid4().hex}"
    staging.mkdir(mode=0o700)
    try:
        payloads = dict(artifacts)
        if snapshot_files is not None:
            payloads["source_snapshot_manifest"] = _write_snapshots(
                staging,
                packet=payloads["valuation_packet"],
                snapshot_files=snapshot_files,
            )
        _write_artifacts(staging, payloads)
        files = {
            key: _artifact_entry(staging, filename)
            for key, filename in ARTIFACT_FILES.items()
            if (staging / filename).is_file()
        }
        manifest: dict[str, Any] = {
            "schema_version": "1.0",
            "run_id": run_id,
            "instrument_id": instrument_id,
            "analysis_date": analysis_date,
            "created_at": created_at,
            "files": files,
            "bundle_algorithm": BUNDLE_ALGORITHM,
            "bundle_sha256": "",
        }
        manifest["bundle_sha256"] = bundle_hash(manifest)
        validate_contract("publication_bundle_v1", manifest)
        _write_bytes(staging / BUNDLE_FILENAME, canonical_json_bytes(manifest))
        verify_publication_bundle(
            staging,
            expected_sha256=manifest["bundle_sha256"],
        )
        os.rename(staging, final_path)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return BundlePublication(
        path=final_path,
        bundle_sha256=manifest["bundle_sha256"],
        manifest=manifest,
    )


def verify_publication_bundle(
    bundle_path: Path,
    *,
    expected_sha256: str | None = None,
    validate_current_contracts: bool = True,
) -> BundleVerification:
    root = _bundle_root(bundle_path)
    bundle_file = root / BUNDLE_FILENAME
    if not bundle_file.is_file() or bundle_file.is_symlink():
        raise PublicationError(
            "bundle_manifest_missing",
            f"publication manifest is missing: {bundle_file}",
        )
    manifest = _read_json_object(bundle_file, "publication manifest")
    if bundle_file.read_bytes() != canonical_json_bytes(manifest):
        raise PublicationError(
            "bundle_not_canonical",
            "publication manifest must use canonical JSON bytes",
        )
    try:
        validate_contract("publication_bundle_v1", manifest)
    except PacketContractError as exc:
        raise PublicationError("bundle_contract_failed", str(exc)) from exc

    actual_bundle_hash = bundle_hash(manifest)
    if manifest["bundle_sha256"] != actual_bundle_hash:
        raise PublicationError(
            "bundle_hash_mismatch",
            "publication bundle hash does not match its canonical manifest",
        )
    if expected_sha256 is not None and expected_sha256 != actual_bundle_hash:
        raise PublicationError(
            "bundle_hash_mismatch",
            "publication bundle hash does not match the database record",
        )

    artifacts: dict[str, Any] = {}
    seen_paths: set[str] = set()
    for key, entry in manifest["files"].items():
        expected_path = ARTIFACT_FILES[key]
        if entry["path"] != expected_path:
            raise PublicationError(
                "bundle_artifact_path_mismatch",
                f"{key} must be stored as {expected_path}",
            )
        if entry["path"] in seen_paths:
            raise PublicationError(
                "bundle_duplicate_artifact_path",
                f"duplicate bundle artifact path: {entry['path']}",
            )
        seen_paths.add(entry["path"])
        artifact_path = _safe_bundle_path(root, entry["path"])
        if artifact_path.is_symlink():
            raise PublicationError(
                "bundle_symlink_forbidden",
                f"bundle artifact must not be a symlink: {entry['path']}",
            )
        if not artifact_path.is_file():
            raise PublicationError(
                "bundle_artifact_missing",
                f"bundle artifact is missing: {entry['path']}",
            )
        content = artifact_path.read_bytes()
        if len(content) != entry["bytes"]:
            raise PublicationError(
                "bundle_artifact_size_mismatch",
                f"bundle artifact size mismatch: {entry['path']}",
            )
        actual_hash = "sha256:" + hashlib.sha256(content).hexdigest()
        if actual_hash != entry["sha256"]:
            raise PublicationError(
                "bundle_artifact_hash_mismatch",
                f"bundle artifact hash mismatch: {entry['path']}",
            )
        decoded = _decode_json(content, entry["path"])
        if content != canonical_json_bytes(decoded):
            raise PublicationError(
                "bundle_not_canonical",
                f"bundle artifact must use canonical JSON bytes: {entry['path']}",
            )
        artifacts[key] = decoded

    _verify_lineage(
        manifest,
        artifacts,
        root,
        validate_current_contracts=validate_current_contracts,
    )
    return BundleVerification(
        path=root,
        bundle_sha256=actual_bundle_hash,
        manifest=manifest,
        artifacts=artifacts,
    )


def bundle_hash(manifest: dict[str, Any]) -> str:
    content = dict(manifest)
    content["bundle_sha256"] = ""
    return "sha256:" + hashlib.sha256(canonical_json_bytes(content)).hexdigest()


def _bundle_directory_name(run_id: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", run_id).strip("._")[:80] or "run"
    digest = hashlib.sha256(run_id.encode("utf-8")).hexdigest()[:12]
    return f"{safe}-{digest}"


def mark_bundle_orphan(bundle_path: Path) -> Path:
    root = _bundle_root(bundle_path)
    marker = root / ".orphan"
    _write_bytes(marker, b"database transaction failed\n")
    return marker


def _verify_lineage(
    manifest: dict[str, Any],
    artifacts: dict[str, Any],
    root: Path,
    *,
    validate_current_contracts: bool,
) -> None:
    run_manifest = _object_artifact(artifacts, "run_manifest")
    packet = _object_artifact(artifacts, "valuation_packet")
    judgment = _object_artifact(artifacts, "llm_judgment")
    trace = _object_artifact(artifacts, "calculation_trace")
    card = _object_artifact(artifacts, "card")
    validation = _object_artifact(artifacts, "validation_report")
    collection = _object_artifact(artifacts, "collection_result")
    assembly_input = artifacts.get("assembly_input")
    llm_usage = artifacts.get("llm_usage")
    if validate_current_contracts:
        try:
            validate_contract("run_manifest_v1", run_manifest)
            validate_contract("collection_result_v1", collection)
            validate_contract("valuation_packet_v1", packet)
            validate_contract("llm_judgment_v1", judgment)
            validate_contract("calculation_trace_v1", trace)
            validate_contract("validation_report_v1", validation)
            validate_v1_2_card(card)
            if assembly_input is not None:
                validate_contract("card_assembly_input_v1", assembly_input)
            if llm_usage is not None:
                validate_contract("llm_usage_v1", llm_usage)
        except (PacketContractError, CardContractError) as exc:
            raise PublicationError(
                "bundle_artifact_contract_failed",
                str(exc),
            ) from exc

    for key, payload in (
        ("run_manifest", run_manifest),
        ("valuation_packet", packet),
        ("calculation_trace", trace),
    ):
        if payload.get("run_id") != manifest["run_id"]:
            raise PublicationError(
                "bundle_lineage_mismatch",
                f"{key}.run_id does not match bundle run_id",
            )
    if run_manifest.get("instrument_id") != manifest["instrument_id"]:
        raise PublicationError(
            "bundle_lineage_mismatch",
            "run manifest instrument does not match bundle",
        )
    if packet.get("instrument", {}).get("id") != manifest["instrument_id"]:
        raise PublicationError(
            "bundle_lineage_mismatch",
            "packet instrument does not match bundle",
        )
    if run_manifest.get("analysis_date") != manifest["analysis_date"]:
        raise PublicationError(
            "bundle_lineage_mismatch",
            "run manifest analysis date does not match bundle",
        )
    if packet.get("analysis_date") != manifest["analysis_date"]:
        raise PublicationError(
            "bundle_lineage_mismatch",
            "packet analysis date does not match bundle",
        )
    if run_manifest.get("packet_sha256") != packet.get("packet_sha256"):
        raise PublicationError(
            "bundle_lineage_mismatch",
            "run manifest packet hash does not match packet",
        )
    if run_manifest.get("collection_result_sha256") != collection.get(
        "collection_result_sha256"
    ):
        raise PublicationError(
            "bundle_lineage_mismatch",
            "run manifest collection hash does not match collection result",
        )
    if judgment.get("packet_sha256") != packet.get("packet_sha256"):
        raise PublicationError(
            "bundle_lineage_mismatch",
            "judgment packet hash does not match packet",
        )
    if card.get("name") != packet.get("instrument", {}).get("name"):
        raise PublicationError(
            "bundle_lineage_mismatch",
            "card name does not match packet instrument",
        )
    if (
        assembly_input is not None
        and assembly_input.get("generated_at") != card.get("generated_at")
    ):
        raise PublicationError(
            "bundle_lineage_mismatch",
            "card assembly input generated_at does not match card",
        )
    if llm_usage is not None and llm_usage.get("run_id") != manifest["run_id"]:
        raise PublicationError(
            "bundle_lineage_mismatch",
            "LLM usage summary belongs to another run",
        )
    if validation.get("run_id") != manifest["run_id"]:
        raise PublicationError(
            "bundle_lineage_mismatch",
            "validation report run_id does not match bundle",
        )
    if validation.get("status") != "passed":
        raise PublicationError(
            "bundle_validation_not_passed",
            "validation report did not pass",
        )

    model_results = artifacts["model_results"]
    if not isinstance(model_results, list) or not model_results:
        raise PublicationError(
            "bundle_lineage_mismatch",
            "model_results must be a non-empty array",
        )
    for index, result in enumerate(model_results):
        if not isinstance(result, dict) or result.get("run_id") != manifest["run_id"]:
            raise PublicationError(
                "bundle_lineage_mismatch",
                f"model_results[{index}] belongs to another run",
            )
        if validate_current_contracts:
            try:
                validate_contract("model_result_v1", result)
            except PacketContractError as exc:
                raise PublicationError(
                    "bundle_artifact_contract_failed",
                    f"model_results[{index}]: {exc}",
                ) from exc
        _verify_model_hashes(result, index)
    trace_models = trace.get("models")
    if not isinstance(trace_models, list):
        raise PublicationError(
            "bundle_lineage_mismatch",
            "calculation trace has no model list",
        )
    trace_by_id = {
        (item["model_id"], item.get("market"), item["input_hash"]): item
        for item in trace_models
        if isinstance(item, dict)
    }
    result_by_id = {
        (item["model_id"], item.get("market"), item["input_hash"]): item
        for item in model_results
    }
    if set(trace_by_id) != set(result_by_id):
        raise PublicationError(
            "bundle_lineage_mismatch",
            "calculation trace does not match model results",
        )
    for model_key, result in result_by_id.items():
        traced = trace_by_id[model_key]
        if (
            traced.get("model_version") != result["model_version"]
            or traced.get("nodes") != result["nodes"]
        ):
            raise PublicationError(
                "bundle_lineage_mismatch",
                "calculation trace nodes or model version do not match model results",
            )
    trace_content = dict(trace)
    trace_content["trace_sha256"] = ""
    if trace.get("trace_sha256") != sha256_json(trace_content):
        raise PublicationError(
            "bundle_lineage_mismatch",
            "calculation trace hash does not match content",
        )

    _verify_snapshot_manifest(
        root=root,
        snapshot_manifest=_object_artifact(artifacts, "source_snapshot_manifest"),
        packet=packet,
    )


def _verify_model_hashes(result: dict[str, Any], index: int) -> None:
    for node_index, node in enumerate(result["nodes"]):
        actual = sha256_json(
            {
                "node_id": node["node_id"],
                "formula_id": node["formula_id"],
                "inputs": node["inputs"],
                "output": node["output"],
            }
        )
        if node["output_hash"] != actual:
            raise PublicationError(
                "model_node_hash_mismatch",
                f"model_results[{index}].nodes[{node_index}] hash mismatch",
            )


def _verify_snapshot_manifest(
    *,
    root: Path,
    snapshot_manifest: dict[str, Any],
    packet: dict[str, Any],
) -> None:
    snapshots = snapshot_manifest.get("snapshots")
    if not isinstance(snapshots, list):
        raise PublicationError(
            "snapshot_manifest_incomplete",
            "source snapshot manifest must contain a snapshots array",
        )
    by_id = {item.get("snapshot_id"): item for item in snapshots if isinstance(item, dict)}
    packet_snapshots = packet.get("source_snapshots") or []
    for source in packet_snapshots:
        snapshot_id = source["snapshot_id"]
        item = by_id.get(snapshot_id)
        if item is None:
            raise PublicationError(
                "snapshot_manifest_incomplete",
                f"snapshot is missing from manifest: {snapshot_id}",
            )
        if item.get("validation_passed") is not True:
            raise PublicationError(
                "snapshot_validation_failed",
                f"snapshot did not pass validation: {snapshot_id}",
            )
        if item.get("content_sha256") != source.get("content_sha256"):
            raise PublicationError(
                "snapshot_hash_mismatch",
                f"snapshot content hash does not match packet: {snapshot_id}",
            )
        for key in ("path", "bytes", "sha256"):
            if key not in item:
                raise PublicationError(
                    "snapshot_manifest_incomplete",
                    f"snapshot manifest entry lacks {key}: {snapshot_id}",
                )
        snapshot_path = _safe_bundle_path(root, item["path"])
        if snapshot_path.is_symlink() or not snapshot_path.is_file():
            raise PublicationError(
                "snapshot_file_missing",
                f"snapshot file is missing or unsafe: {item['path']}",
            )
        content = snapshot_path.read_bytes()
        if len(content) != item["bytes"]:
            raise PublicationError(
                "snapshot_size_mismatch",
                f"snapshot size mismatch: {snapshot_id}",
            )
        actual = "sha256:" + hashlib.sha256(content).hexdigest()
        if actual != item["sha256"]:
            raise PublicationError(
                "snapshot_hash_mismatch",
                f"snapshot file hash mismatch: {snapshot_id}",
            )
        normalized_content_hash = _normalize_sha256(item["content_sha256"])
        if normalized_content_hash and normalized_content_hash != actual:
            raise PublicationError(
                "snapshot_hash_mismatch",
                f"snapshot content hash does not match file bytes: {snapshot_id}",
            )


def _write_snapshots(
    staging: Path,
    *,
    packet: dict[str, Any],
    snapshot_files: Mapping[str, bytes | Path],
) -> dict[str, Any]:
    entries: list[dict[str, Any]] = []
    for source in packet.get("source_snapshots") or []:
        snapshot_id = str(source["snapshot_id"])
        supplied = snapshot_files.get(snapshot_id)
        if supplied is None:
            raise PublicationError(
                "snapshot_file_missing",
                f"snapshot bytes were not supplied: {snapshot_id}",
            )
        content = (
            supplied.read_bytes()
            if isinstance(supplied, Path)
            else bytes(supplied)
        )
        digest = hashlib.sha256(content).hexdigest()
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", snapshot_id)
        relative = f"snapshots/{safe_name}-{digest[:12]}.json"
        target = staging / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        _write_bytes(target, content)
        entries.append(
            {
                "snapshot_id": snapshot_id,
                "path": relative,
                "bytes": len(content),
                "sha256": f"sha256:{digest}",
                "content_sha256": source["content_sha256"],
                "validation_passed": source["validation_passed"],
            }
        )
    return {
        "schema_version": "1.0",
        "snapshots": entries,
    }


def _write_artifacts(staging: Path, artifacts: Mapping[str, Any]) -> None:
    for key, payload in artifacts.items():
        filename = ARTIFACT_FILES[key]
        _write_bytes(staging / filename, canonical_json_bytes(payload))


def _artifact_entry(root: Path, filename: str) -> dict[str, Any]:
    path = root / filename
    content = path.read_bytes()
    return {
        "path": filename,
        "bytes": len(content),
        "sha256": "sha256:" + hashlib.sha256(content).hexdigest(),
    }


def _bundle_root(bundle_path: Path) -> Path:
    raw_candidate = bundle_path.parent if bundle_path.is_file() else bundle_path
    if raw_candidate.is_symlink():
        raise PublicationError(
            "bundle_symlink_forbidden",
            "publication bundle root must not be a symlink",
        )
    candidate = raw_candidate.resolve()
    if not candidate.is_dir():
        raise PublicationError(
            "bundle_not_found",
            f"publication bundle directory does not exist: {bundle_path}",
        )
    return candidate


def _safe_bundle_path(root: Path, value: Any) -> Path:
    if not isinstance(value, str) or not value:
        raise PublicationError("unsafe_bundle_path", "bundle path must be a string")
    pure = PurePosixPath(value)
    if (
        pure.is_absolute()
        or "\\" in value
        or any(part in {"", ".", ".."} for part in pure.parts)
    ):
        raise PublicationError(
            "unsafe_bundle_path",
            f"unsafe bundle-relative path: {value}",
        )
    resolved = (root / pure).resolve()
    if resolved != root and root not in resolved.parents:
        raise PublicationError(
            "unsafe_bundle_path",
            f"bundle path escapes root: {value}",
        )
    return resolved


def _read_json_object(path: Path, label: str) -> dict[str, Any]:
    payload = _decode_json(path.read_bytes(), label)
    if not isinstance(payload, dict):
        raise PublicationError(
            "bundle_json_invalid",
            f"{label} must be a JSON object",
        )
    return payload


def _decode_json(content: bytes, label: str) -> Any:
    try:
        return json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PublicationError(
            "bundle_json_invalid",
            f"invalid UTF-8 JSON artifact: {label}",
        ) from exc


def _object_artifact(artifacts: dict[str, Any], key: str) -> dict[str, Any]:
    value = artifacts.get(key)
    if not isinstance(value, dict):
        raise PublicationError(
            "bundle_lineage_mismatch",
            f"{key} must be a JSON object",
        )
    return value


def _normalize_sha256(value: str) -> str | None:
    if not isinstance(value, str):
        return None
    digest = value.removeprefix("sha256:")
    if len(digest) != 64:
        return None
    try:
        int(digest, 16)
    except ValueError:
        return None
    return "sha256:" + digest.lower()


def _write_bytes(path: Path, content: bytes) -> None:
    temporary = path.with_name(path.name + f".tmp-{uuid.uuid4().hex}")
    temporary.write_bytes(content)
    temporary.replace(path)
