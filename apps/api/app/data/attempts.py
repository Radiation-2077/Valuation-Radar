from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.data.artifacts import ArtifactStore
from app.data.collectors.base import HttpCapture
from app.data.errors import ErrorCode, ResponseTooLarge
from app.data.policies import SnapshotLimits
from app.models import AdapterHealth, SourceFetchAttempt, SourceSnapshot

DEGRADED_AFTER_FAILURES = 3
DEGRADED_COOLDOWN = timedelta(minutes=10)


class AttemptRecorder:
    def __init__(
        self,
        session: Session,
        storage_root: Path,
        limits: SnapshotLimits,
    ) -> None:
        self.session = session
        self.limits = limits
        self.store = ArtifactStore(storage_root / "source_snapshots")

    def record_capture(
        self,
        capture: HttpCapture,
        *,
        run_id: str,
        metric_group: str,
        instrument_id: int | None = None,
        market: str | None = None,
    ) -> SourceFetchAttempt:
        if capture.error_code is None and not capture.validation_passed:
            capture.mark_invalid(
                ErrorCode.ADAPTER_OUTPUT_CONTRACT_ERROR,
                "adapter did not validate the response contract",
            )
        snapshot: SourceSnapshot | None = None
        if capture.body is not None:
            try:
                snapshot = self._store_snapshot(
                    capture,
                    run_id=run_id,
                    instrument_id=instrument_id,
                )
            except ResponseTooLarge as exc:
                capture.mark_invalid(ErrorCode.RESPONSE_TOO_LARGE, str(exc))

        attempt = SourceFetchAttempt(
            run_id=run_id,
            instrument_id=instrument_id,
            metric_group=metric_group,
            market=market,
            provider=capture.provider,
            adapter_id=capture.adapter_id,
            adapter_version=capture.adapter_version,
            request_fingerprint=request_fingerprint(capture),
            request_json={
                "url": capture.url,
                "method": capture.method,
                "params": capture.params,
                "headers_safe": capture.headers_safe,
            },
            attempt_number=capture.attempt_number,
            started_at=capture.started_at,
            finished_at=capture.finished_at,
            http_status=capture.http_status,
            outcome=capture.outcome,
            error_code=capture.error_code.value if capture.error_code is not None else None,
            error_message=capture.error_message,
            retryable=capture.retryable,
            snapshot_id=snapshot.id if snapshot is not None else None,
        )
        self.session.add(attempt)
        self.session.flush()
        self._update_adapter_health(capture)
        return attempt

    def verify_snapshot(self, snapshot: SourceSnapshot) -> bytes:
        return self.store.read_bytes(
            snapshot.storage_path,
            expected_sha256=snapshot.content_sha256,
            expected_bytes=snapshot.content_bytes,
        )

    def _store_snapshot(
        self,
        capture: HttpCapture,
        *,
        run_id: str,
        instrument_id: int | None,
    ) -> SourceSnapshot:
        assert capture.body is not None
        digest = hashlib.sha256(capture.body).hexdigest()
        existing = self.session.scalar(
            select(SourceSnapshot).where(
                SourceSnapshot.provider == capture.provider,
                SourceSnapshot.adapter_id == capture.adapter_id,
                SourceSnapshot.adapter_version == capture.adapter_version,
                SourceSnapshot.content_sha256 == digest,
            )
        )
        if existing is not None:
            if capture.validation_passed and capture.error_code is None:
                existing.validation_passed = True
                existing.validation_errors_json = []
                existing.parser_version = str(
                    capture.metadata.get("parser_version") or ""
                )
            return existing
        used_bytes = self._run_snapshot_bytes(run_id)
        remaining = self.limits.max_total_run_snapshot_bytes - used_bytes
        if len(capture.body) > remaining:
            raise ResponseTooLarge(
                "run snapshot budget exceeded",
                limit=self.limits.max_total_run_snapshot_bytes,
                observed_bytes=used_bytes + len(capture.body),
            )

        artifact = self.store.store_bytes(
            capture.body,
            max_bytes=self.limits.max_response_bytes,
            suffix=_suffix_for_content_type(capture.content_type),
        )
        snapshot = SourceSnapshot(
            instrument_id=instrument_id,
            provider=capture.provider,
            adapter_id=capture.adapter_id,
            adapter_version=capture.adapter_version,
            retrieved_at=capture.finished_at,
            observed_at=capture.observed_at,
            available_at=capture.available_at,
            available_at_basis=capture.available_at_basis,
            content_type=capture.content_type,
            content_encoding=capture.content_encoding,
            content_bytes=artifact.bytes,
            content_complete=capture.body_complete,
            content_sha256=artifact.sha256,
            storage_path=artifact.storage_path,
            validation_passed=capture.validation_passed and capture.error_code is None,
            validation_errors_json=(
                [capture.error_message]
                if capture.error_message
                else []
            ),
            parser_version=str(capture.metadata.get("parser_version") or ""),
        )
        self.session.add(snapshot)
        self.session.flush()
        return snapshot

    def _run_snapshot_bytes(self, run_id: str) -> int:
        snapshot_ids = select(SourceFetchAttempt.snapshot_id).where(
            SourceFetchAttempt.run_id == run_id,
            SourceFetchAttempt.snapshot_id.is_not(None),
        )
        value = self.session.scalar(
            select(func.coalesce(func.sum(SourceSnapshot.content_bytes), 0))
            .where(SourceSnapshot.id.in_(snapshot_ids))
        )
        return int(value or 0)

    def _update_adapter_health(self, capture: HttpCapture) -> None:
        health = self.session.scalar(
            select(AdapterHealth).where(
                AdapterHealth.provider == capture.provider,
                AdapterHealth.adapter_id == capture.adapter_id,
                AdapterHealth.adapter_version == capture.adapter_version,
            )
        )
        if health is None:
            health = AdapterHealth(
                provider=capture.provider,
                adapter_id=capture.adapter_id,
                adapter_version=capture.adapter_version,
                status="healthy",
                consecutive_failures=0,
            )
            self.session.add(health)
        if capture.validation_passed and capture.error_code is None:
            health.status = "healthy"
            health.consecutive_failures = 0
            health.last_error_code = None
            health.last_success_at = capture.finished_at
            health.cooldown_until = None
            return
        health.consecutive_failures += 1
        health.last_error_code = (
            capture.error_code.value
            if capture.error_code is not None
            else "adapter_output_contract_error"
        )
        if capture.retryable and health.consecutive_failures >= DEGRADED_AFTER_FAILURES:
            health.status = "degraded"
            health.cooldown_until = capture.finished_at + DEGRADED_COOLDOWN
        elif not capture.retryable:
            health.status = "degraded"
            health.cooldown_until = None


def request_fingerprint(capture: HttpCapture) -> str:
    payload: dict[str, Any] = {
        "url": capture.url,
        "method": capture.method,
        "params": capture.params,
        "headers_safe": capture.headers_safe,
    }
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def cleanup_snapshot_orphans(
    session: Session,
    store: ArtifactStore,
    *,
    referenced_paths: set[str],
    older_than: datetime,
) -> int:
    snapshots = session.scalars(
        select(SourceSnapshot).where(SourceSnapshot.created_at < older_than)
    ).all()
    removed_rows = 0
    for snapshot in snapshots:
        if snapshot.storage_path in referenced_paths:
            continue
        session.delete(snapshot)
        removed_rows += 1
    session.flush()
    removed_files = store.cleanup_unreferenced(
        referenced_paths,
        older_than=older_than,
    )
    return removed_rows + removed_files


def _suffix_for_content_type(content_type: str) -> str:
    normalized = content_type.lower().split(";", 1)[0].strip()
    if "json" in normalized:
        return ".json"
    if "html" in normalized:
        return ".html"
    if "pdf" in normalized:
        return ".pdf"
    if "spreadsheet" in normalized or "excel" in normalized:
        return ".xlsx"
    if normalized.startswith("text/"):
        return ".txt"
    return ".bin"
