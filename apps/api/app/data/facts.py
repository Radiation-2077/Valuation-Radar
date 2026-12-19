from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.data.artifacts import ArtifactStore
from app.data.errors import ErrorCode, ValuationDataError
from app.models import FactObservation, SourceSnapshot


@dataclass(frozen=True)
class FactDraft:
    instrument_id: int
    provider: str
    adapter_id: str
    metric_code: str
    period_start: date | None
    period_end: date
    period_type: str
    frequency: str
    basis: str
    currency: str
    unit: str
    numeric_value: float | None
    text_value: str | None
    observed_at: date
    available_at: date
    available_at_basis: str
    backtest_eligible: bool
    source_snapshot_id: int
    source_attempt_id: int | None
    source_locator: str
    parser_version: str
    quality_status: str = "single_source"
    revision_of_id: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def fact_key(self) -> str:
        payload = {
            "instrument_id": self.instrument_id,
            "provider": self.provider,
            "adapter_id": self.adapter_id,
            "metric_code": self.metric_code,
            "period_start": _json_date(self.period_start),
            "period_end": _json_date(self.period_end),
            "period_type": self.period_type,
            "frequency": self.frequency,
            "basis": self.basis,
            "currency": self.currency,
            "unit": self.unit,
            "numeric_value": self.numeric_value,
            "text_value": self.text_value,
        }
        encoded = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class CrosscheckResult:
    metric_code: str
    period_end: date
    period_type: str
    status: str
    fact_ids: tuple[int, ...]
    relative_diff_pct: float | None
    tolerance_pct: float


class FactStore:
    def __init__(self, session: Session, storage_root: Path) -> None:
        self.session = session
        self.artifacts = ArtifactStore(storage_root / "source_snapshots")

    def save_many(
        self,
        drafts: list[FactDraft],
        *,
        verify_artifacts: bool = True,
    ) -> list[FactObservation]:
        self._validate_drafts(drafts)
        verified_snapshots: set[int] = set()
        saved: list[FactObservation] = []
        with self.session.no_autoflush:
            for draft in drafts:
                snapshot = self._validated_snapshot(draft.source_snapshot_id)
                if (
                    snapshot.instrument_id is not None
                    and snapshot.instrument_id != draft.instrument_id
                ):
                    raise ValuationDataError(
                        ErrorCode.SNAPSHOT_INTEGRITY_ERROR,
                        "source snapshot belongs to a different instrument",
                    )
                if verify_artifacts and snapshot.id not in verified_snapshots:
                    self.artifacts.read_bytes(
                        snapshot.storage_path,
                        expected_sha256=snapshot.content_sha256,
                        expected_bytes=snapshot.content_bytes,
                    )
                    verified_snapshots.add(snapshot.id)
                existing = self.session.scalar(
                    select(FactObservation).where(
                        FactObservation.fact_key == draft.fact_key
                    )
                )
                if existing is not None:
                    saved.append(existing)
                    continue
                fact = FactObservation(
                    fact_key=draft.fact_key,
                    instrument_id=draft.instrument_id,
                    provider=draft.provider,
                    adapter_id=draft.adapter_id,
                    metric_code=draft.metric_code,
                    period_start=draft.period_start,
                    period_end=draft.period_end,
                    period_type=draft.period_type,
                    frequency=draft.frequency,
                    basis=draft.basis,
                    currency=draft.currency,
                    unit=draft.unit,
                    numeric_value=draft.numeric_value,
                    text_value=draft.text_value,
                    observed_at=draft.observed_at,
                    available_at=draft.available_at,
                    available_at_basis=draft.available_at_basis,
                    backtest_eligible=draft.backtest_eligible,
                    source_snapshot_id=draft.source_snapshot_id,
                    source_attempt_id=draft.source_attempt_id,
                    source_locator=draft.source_locator,
                    parser_version=draft.parser_version,
                    quality_status=draft.quality_status,
                    revision_of_id=draft.revision_of_id,
                    metadata_json=draft.metadata,
                )
                self.session.add(fact)
                saved.append(fact)
            self.session.flush()
        return saved

    def _validated_snapshot(self, snapshot_id: int) -> SourceSnapshot:
        snapshot = self.session.get(SourceSnapshot, snapshot_id)
        if snapshot is None:
            raise ValuationDataError(
                ErrorCode.SNAPSHOT_INTEGRITY_ERROR,
                f"source snapshot {snapshot_id} does not exist",
            )
        if not snapshot.validation_passed or not snapshot.content_complete:
            raise ValuationDataError(
                ErrorCode.SNAPSHOT_INTEGRITY_ERROR,
                f"source snapshot {snapshot_id} is not accepted content",
            )
        return snapshot

    @staticmethod
    def _validate_drafts(drafts: list[FactDraft]) -> None:
        for draft in drafts:
            if draft.numeric_value is None and not draft.text_value:
                raise ValueError(f"{draft.metric_code} has no numeric or text value")
            if draft.numeric_value is not None and not math.isfinite(draft.numeric_value):
                raise ValueError(f"{draft.metric_code} has a non-finite value")


def crosscheck_facts(
    session: Session,
    instrument_id: int,
    *,
    checks: dict[str, float],
    fact_ids: list[int] | None = None,
) -> list[CrosscheckResult]:
    results: list[CrosscheckResult] = []
    statement = select(FactObservation).where(
        FactObservation.instrument_id == instrument_id,
        FactObservation.metric_code.in_(checks),
        FactObservation.quality_status != "superseded",
    )
    if fact_ids is not None:
        statement = statement.where(FactObservation.id.in_(fact_ids))
    facts = session.scalars(statement).all()
    groups: dict[tuple[str, date, str, str, str], list[FactObservation]] = {}
    for fact in facts:
        if fact.numeric_value is None:
            continue
        key = (
            fact.metric_code,
            fact.period_end,
            fact.period_type,
            fact.basis,
            fact.unit,
        )
        groups.setdefault(key, []).append(fact)

    for (metric_code, period_end, period_type, _basis, _unit), group in groups.items():
        snapshots = {fact.source_snapshot_id for fact in group}
        tolerance = checks[metric_code]
        if len(snapshots) < 2:
            results.append(
                CrosscheckResult(
                    metric_code=metric_code,
                    period_end=period_end,
                    period_type=period_type,
                    status="single_source",
                    fact_ids=tuple(fact.id for fact in group),
                    relative_diff_pct=None,
                    tolerance_pct=tolerance,
                )
            )
            continue
        values: list[float] = []
        for fact in group:
            numeric_value = fact.numeric_value
            assert numeric_value is not None
            values.append(float(numeric_value))
        low = min(values)
        high = max(values)
        reference = max(abs(low), abs(high), 1e-12)
        relative_diff = (high - low) / reference * 100
        status = "passed" if relative_diff <= tolerance else "conflicted"
        for fact in group:
            fact.quality_status = (
                "crosschecked" if status == "passed" else "conflicted"
            )
        results.append(
            CrosscheckResult(
                metric_code=metric_code,
                period_end=period_end,
                period_type=period_type,
                status=status,
                fact_ids=tuple(fact.id for fact in group),
                relative_diff_pct=relative_diff,
                tolerance_pct=tolerance,
            )
        )
    session.flush()
    return results


def _json_date(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None
