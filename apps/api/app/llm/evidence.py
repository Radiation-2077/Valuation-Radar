from __future__ import annotations

import gzip
import json
import re
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.data.artifacts import ArtifactStore
from app.models import FactObservation, SourceSnapshot

MAX_EVIDENCE_CHARS = 4000
LOCATOR_PART = re.compile(r"([^.[\]]+)(?:\[(\d+)\])?")


class EvidenceLookupError(LookupError):
    pass


def get_fact(session: Session, ref: str) -> dict[str, Any]:
    value = ref.removeprefix("fact:")
    fact = (
        session.get(FactObservation, int(value))
        if value.isdigit()
        else session.query(FactObservation)
        .filter(FactObservation.fact_key == value)
        .one_or_none()
    )
    if fact is None:
        raise EvidenceLookupError(f"fact not found: {ref}")
    return {
        "fact_id": f"fact:{fact.id}",
        "fact_key": fact.fact_key,
        "instrument_id": fact.instrument_id,
        "provider": fact.provider,
        "adapter_id": fact.adapter_id,
        "metric_code": fact.metric_code,
        "period_start": (
            fact.period_start.isoformat() if fact.period_start is not None else None
        ),
        "period_end": fact.period_end.isoformat(),
        "period_type": fact.period_type,
        "frequency": fact.frequency,
        "basis": fact.basis,
        "currency": fact.currency,
        "unit": fact.unit,
        "numeric_value": fact.numeric_value,
        "text_value": fact.text_value,
        "observed_at": fact.observed_at.isoformat(),
        "available_at": fact.available_at.isoformat(),
        "quality_status": fact.quality_status,
        "source_snapshot_id": f"snap:{fact.source_snapshot_id}",
        "source_attempt_id": (
            f"attempt:{fact.source_attempt_id}"
            if fact.source_attempt_id is not None
            else None
        ),
        "source_locator": fact.source_locator,
        "parser_version": fact.parser_version,
    }


def get_metric(packet: dict[str, Any], ref: str) -> dict[str, Any]:
    metrics = packet.get("derived_metrics")
    if not isinstance(metrics, list):
        metrics = packet.get("key_metrics", [])
    for metric in metrics:
        if metric.get("metric_id") == ref:
            return metric
    raise EvidenceLookupError(f"metric not found in packet: {ref}")


def get_snapshot_snippet(
    session: Session,
    *,
    storage_root: Path,
    snapshot_ref: str,
    locator: str,
    max_chars: int = MAX_EVIDENCE_CHARS,
) -> dict[str, Any]:
    if max_chars < 1:
        raise EvidenceLookupError("max_chars must be positive")
    value = snapshot_ref.removeprefix("snap:")
    if not value.isdigit():
        raise EvidenceLookupError("snapshot id must use snap:<database-id>")
    snapshot = session.get(SourceSnapshot, int(value))
    if snapshot is None:
        raise EvidenceLookupError(f"snapshot not found: {snapshot_ref}")
    if not snapshot.validation_passed or not snapshot.content_complete:
        raise EvidenceLookupError("snapshot is not accepted complete evidence")
    store = ArtifactStore(storage_root / "source_snapshots")
    content = store.read_bytes(
        snapshot.storage_path,
        expected_sha256=snapshot.content_sha256,
        expected_bytes=snapshot.content_bytes,
    )
    text = _decode_snapshot(content, snapshot)
    try:
        payload: Any = json.loads(text)
        selected = resolve_locator(payload, locator)
        rendered = json.dumps(
            selected,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    except json.JSONDecodeError:
        rendered = text
    truncated = len(rendered) > max_chars
    return {
        "snapshot_id": snapshot_ref,
        "locator": locator,
        "content_type": snapshot.content_type,
        "truncated": truncated,
        "content": rendered[:max_chars],
    }


def _decode_snapshot(
    content: bytes,
    snapshot: SourceSnapshot,
) -> str:
    decoded = content
    if decoded.startswith(b"\x1f\x8b"):
        try:
            decoded = gzip.decompress(decoded)
        except OSError as exc:
            raise EvidenceLookupError(f"snapshot gzip cannot be decoded: {exc}") from exc
    charsets = []
    match = re.search(
        r"charset=([A-Za-z0-9._-]+)",
        snapshot.content_type or "",
        flags=re.IGNORECASE,
    )
    if match:
        charsets.append(match.group(1))
    encoding = (snapshot.content_encoding or "").lower()
    if encoding and encoding not in {"gzip", "identity", "br", "deflate"}:
        charsets.append(encoding)
    charsets.extend(("utf-8", "gb18030"))
    seen: set[str] = set()
    for charset in charsets:
        normalized = charset.lower()
        if normalized in seen:
            continue
        seen.add(normalized)
        try:
            return decoded.decode(charset, errors="strict")
        except (LookupError, UnicodeDecodeError):
            continue
    raise EvidenceLookupError("snapshot cannot be decoded with advertised or fallback charset")


def resolve_locator(payload: Any, locator: str) -> Any:
    current = payload
    cleaned = locator.removeprefix("$").removeprefix(".")
    if not cleaned:
        return current
    for match in LOCATOR_PART.finditer(cleaned):
        key, index = match.groups()
        if isinstance(current, dict):
            if key not in current:
                raise EvidenceLookupError(f"locator key not found: {key}")
            current = current[key]
        elif isinstance(current, list):
            if key:
                raise EvidenceLookupError("array locator must use numeric index")
        else:
            raise EvidenceLookupError(f"locator cannot descend through scalar: {key}")
        if index is not None:
            if not isinstance(current, list):
                raise EvidenceLookupError(f"{key} is not an array")
            position = int(index)
            if position >= len(current):
                raise EvidenceLookupError(f"locator index out of range: {position}")
            current = current[position]
    return current
