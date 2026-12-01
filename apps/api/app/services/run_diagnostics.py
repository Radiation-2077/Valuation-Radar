from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import SourceFetchAttempt, SourceSnapshot, ValuationRun

REPAIR_HINTS = {
    "empty_response": "检查上游接口是否返回空体，并保留本次原始响应后重试。",
    "html_error_page": "检查上游是否返回登录页或限流页，更新 adapter 或改用已批准备用源。",
    "response_schema_changed": "核对响应字段位置和 parser 版本，更新 adapter 契约后再重试。",
    "source_timeout": "检查网络和上游延迟，重试或切换已批准备用源；不要复用旧行情。",
    "response_too_large": "检查请求参数和响应体积上限，不能截断后继续估值。",
    "stale_quote": "重新获取当前交易窗口行情；本次估值不得使用过期报价。",
    "conflicting_fact": "补充独立来源并重新交叉核验，冲突未解决前保持 blocked。",
    "snapshot_integrity_error": "恢复原始快照或重新采集；不得从未校验快照生成事实。",
    "missing_required_fact": "补齐该财务期间和口径的必需事实，或配置获准替代来源。",
    "model_input_missing": "检查事实映射和模型输入引用，补齐冻结输入后才允许计算。",
    "card_assembly_blocked": "检查缺失模型输出或未溯源卡片数值，修复来源后重新组装。",
}


class BlockedRunNotFound(LookupError):
    pass


def explain_blocked_run(
    session: Session,
    *,
    run_id: str,
    storage_root: Path,
) -> dict[str, Any]:
    run = session.scalar(
        select(ValuationRun).where(ValuationRun.run_id == run_id)
    )
    attempts = list(
        session.scalars(
            select(SourceFetchAttempt)
            .where(SourceFetchAttempt.run_id == run_id)
            .order_by(SourceFetchAttempt.attempt_number, SourceFetchAttempt.id)
        ).all()
    )
    if run is None and not attempts:
        raise BlockedRunNotFound(f"valuation run does not exist: {run_id}")

    run_dir = _run_directory(run, storage_root) if run is not None else None
    collection = _read_json(
        _resolve_artifact(
            storage_root,
            run.collection_result_path if run is not None else None,
        )
    )
    if collection is None and run_dir is not None:
        collection = _read_json(run_dir / "collection_result.json")
    validation = _read_json(run_dir / "validation_report.json") if run_dir else None
    manifest = _read_json(run_dir / "run_manifest.json") if run_dir else None

    blocking_errors = _blocking_errors(run, collection, manifest, validation)
    snapshot_ids = sorted(
        {
            snapshot_id
            for error in blocking_errors
            for snapshot_id in error.get("snapshot_ids", [])
        }
        | {
            f"snap:{attempt.snapshot_id}"
            for attempt in attempts
            if attempt.snapshot_id is not None
        }
    )
    snapshots = _snapshot_chain(session, snapshot_ids)
    primary = blocking_errors[0] if blocking_errors else None
    status = run.status if run is not None else "blocked"
    return {
        "schema_version": "1.0",
        "run_id": run_id,
        "instrument_id": (
            run.instrument_id
            if run is not None
            else _first_instrument_id(collection, attempts)
        ),
        "status": status,
        "replayable": False,
        "stage": (
            primary.get("stage")
            if primary is not None
            else run.blocked_stage if run is not None else "unknown"
        ),
        "error_code": (
            primary.get("error_code")
            if primary is not None
            else run.blocking_error_code if run is not None else None
        ),
        "retryable": (
            primary.get("retryable")
            if primary is not None
            else run.retryable if run is not None else None
        ),
        "message": (
            primary.get("message")
            if primary is not None
            else run.error if run is not None else ""
        ),
        "blocking_errors": blocking_errors,
        "attempt_chain": [
            _attempt_record(attempt)
            for attempt in attempts
        ],
        "snapshot_chain": snapshots,
        "artifacts": {
            "run_directory": str(run_dir) if run_dir is not None else None,
            "collection_result": collection is not None,
            "run_manifest": manifest is not None,
            "validation_report": validation is not None,
            "publication_bundle": (
                bool(run.bundle_path) if run is not None else False
            ),
        },
        "repair_suggestions": _repair_suggestions(
            primary,
            attempts,
            snapshots,
        ),
        "usage_boundary": (
            "blocked/failed runs expose audit evidence only and cannot be replayed "
            "as valuation results"
        ),
    }


def _blocking_errors(
    run: ValuationRun | None,
    collection: dict[str, Any] | None,
    manifest: dict[str, Any] | None,
    validation: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    if run is not None:
        errors.extend(
            _normalize_error(error, stage=run.blocked_stage or run.stage)
            for error in run.blocking_errors_json
        )
    if collection is not None:
        errors.extend(
            _normalize_error(error, stage="collect")
            for error in collection.get("blocking_errors", [])
        )
    if manifest is not None and isinstance(manifest.get("blocking_error"), dict):
        errors.append(
            _normalize_error(
                manifest["blocking_error"],
                stage=str(manifest.get("stage") or "unknown"),
            )
        )
    if validation is not None:
        for check in validation.get("checks", []):
            if check.get("status") in {"failed", "blocked"}:
                errors.append(
                    {
                        "error_code": check.get("check_id", "validation_failed"),
                        "stage": validation.get("subject", "validation"),
                        "retryable": False,
                        "message": check.get("message", ""),
                        "attempt_ids": [],
                        "snapshot_ids": [],
                    }
                )
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    stage_priority = {
        "collect": 0,
        "normalize": 1,
        "build_packet": 2,
        "judgment": 3,
        "model": 4,
        "card_assembly": 5,
    }
    for error in errors:
        key = (
            str(error.get("stage")),
            str(error.get("error_code")),
            str(error.get("message")),
        )
        if key not in seen:
            seen.add(key)
            deduped.append(error)
    return sorted(
        deduped,
        key=lambda item: (
            stage_priority.get(str(item.get("stage")), 99),
            str(item.get("error_code")),
        ),
    )


def _normalize_error(error: Any, *, stage: str) -> dict[str, Any]:
    if not isinstance(error, dict):
        return {
            "error_code": "unknown_error",
            "stage": stage,
            "retryable": False,
            "message": str(error),
            "attempt_ids": [],
            "snapshot_ids": [],
        }
    return {
        "error_code": str(error.get("error_code") or "unknown_error"),
        "stage": str(error.get("stage") or stage),
        "retryable": bool(error.get("retryable", False)),
        "market": error.get("market"),
        "metric_codes": list(error.get("metric_codes", [])),
        "attempt_ids": list(error.get("attempt_ids", [])),
        "snapshot_ids": list(error.get("snapshot_ids", [])),
        "message": str(error.get("message") or error.get("reason") or ""),
    }


def _attempt_record(attempt: SourceFetchAttempt) -> dict[str, Any]:
    return {
        "attempt_id": f"attempt:{attempt.id}",
        "attempt_number": attempt.attempt_number,
        "provider": attempt.provider,
        "adapter_id": attempt.adapter_id,
        "adapter_version": attempt.adapter_version,
        "metric_group": attempt.metric_group,
        "market": attempt.market,
        "outcome": attempt.outcome,
        "http_status": attempt.http_status,
        "error_code": attempt.error_code,
        "error_message": attempt.error_message,
        "retryable": attempt.retryable,
        "snapshot_id": (
            f"snap:{attempt.snapshot_id}"
            if attempt.snapshot_id is not None
            else None
        ),
    }


def _snapshot_chain(
    session: Session,
    snapshot_refs: list[str],
) -> list[dict[str, Any]]:
    ids = []
    for ref in snapshot_refs:
        try:
            ids.append(int(ref.removeprefix("snap:")))
        except ValueError:
            continue
    if not ids:
        return []
    snapshots = session.scalars(
        select(SourceSnapshot).where(SourceSnapshot.id.in_(ids))
    ).all()
    by_id = {snapshot.id: snapshot for snapshot in snapshots}
    return [
        {
            "snapshot_id": ref,
            "exists": int(ref.removeprefix("snap:")) in by_id,
            "provider": (
                by_id[int(ref.removeprefix("snap:"))].provider
                if int(ref.removeprefix("snap:")) in by_id
                else None
            ),
            "content_sha256": (
                by_id[int(ref.removeprefix("snap:"))].content_sha256
                if int(ref.removeprefix("snap:")) in by_id
                else None
            ),
            "validation_passed": (
                by_id[int(ref.removeprefix("snap:"))].validation_passed
                if int(ref.removeprefix("snap:")) in by_id
                else False
            ),
        }
        for ref in snapshot_refs
    ]


def _repair_suggestions(
    primary: dict[str, Any] | None,
    attempts: list[SourceFetchAttempt],
    snapshots: list[dict[str, Any]],
) -> list[str]:
    suggestions: list[str] = []
    if primary is not None:
        code = str(primary.get("error_code"))
        if code in REPAIR_HINTS:
            suggestions.append(REPAIR_HINTS[code])
        if primary.get("retryable"):
            suggestions.append("确认上游恢复后从 blocked 阶段重试，并保留新的 attempt 链。")
    if any(attempt.outcome != "success" for attempt in attempts):
        suggestions.append("检查失败 attempt 的 HTTP 状态、错误码和 adapter 版本。")
    if any(not snapshot["validation_passed"] for snapshot in snapshots):
        suggestions.append("修复或重新采集未通过校验的快照；不要直接解析失败快照。")
    if not suggestions:
        suggestions.append("检查 run manifest、collection result 和 validation report 的阻塞证据。")
    suggestions.append("不要复用上一版卡片冒充本次结果；修复后创建新的 valuation run。")
    return list(dict.fromkeys(suggestions))


def _run_directory(run: ValuationRun, storage_root: Path) -> Path | None:
    if run.bundle_path:
        return _resolve_artifact(storage_root, run.bundle_path)
    if run.collection_result_path:
        collection_path = _resolve_artifact(storage_root, run.collection_result_path)
        return collection_path.parent if collection_path is not None else None
    return None


def _resolve_artifact(storage_root: Path, value: str | None) -> Path | None:
    if not value:
        return None
    root = storage_root.resolve()
    candidate = Path(value)
    if candidate.is_absolute():
        return None
    resolved = (root / candidate).resolve()
    if resolved != root and root not in resolved.parents:
        return None
    return resolved


def _read_json(path: Path | None) -> dict[str, Any] | None:
    if path is None or not path.is_file() or path.is_symlink():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _first_instrument_id(
    collection: dict[str, Any] | None,
    attempts: list[SourceFetchAttempt],
) -> int | None:
    if collection is not None:
        for error in collection.get("blocking_errors", []):
            if isinstance(error, dict) and isinstance(error.get("instrument_id"), int):
                return int(error["instrument_id"])
    for attempt in attempts:
        if attempt.instrument_id is not None:
            return attempt.instrument_id
    return None
