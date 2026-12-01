from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AnalysisSectionCache
from app.valuation.engine import sha256_json


def put_section(
    session: Session,
    *,
    instrument_id: int,
    section_key: str,
    content: dict[str, Any],
    input_refs: list[str],
    input_hashes: dict[str, str],
    model_versions: dict[str, str],
    created_from_run_id: str,
) -> AnalysisSectionCache:
    row = AnalysisSectionCache(
        instrument_id=instrument_id,
        section_key=section_key,
        content_json=dict(content),
        input_refs_json=sorted(set(input_refs)),
        input_hashes_json=dict(sorted(input_hashes.items())),
        model_versions_json=dict(sorted(model_versions.items())),
        text_sha256=sha256_json(content),
        created_from_run_id=created_from_run_id,
    )
    session.add(row)
    session.flush()
    return row


def get_reusable_section(
    session: Session,
    *,
    instrument_id: int,
    section_key: str,
    input_hashes: dict[str, str],
    model_versions: dict[str, str],
) -> AnalysisSectionCache | None:
    rows = session.scalars(
        select(AnalysisSectionCache)
        .where(
            AnalysisSectionCache.instrument_id == instrument_id,
            AnalysisSectionCache.section_key == section_key,
            AnalysisSectionCache.invalidated_at.is_(None),
        )
        .order_by(AnalysisSectionCache.id.desc())
    ).all()
    expected_hashes = dict(sorted(input_hashes.items()))
    expected_versions = dict(sorted(model_versions.items()))
    for row in rows:
        if (
            row.input_hashes_json == expected_hashes
            and row.model_versions_json == expected_versions
        ):
            return row
    return None


def invalidate_sections(
    session: Session,
    *,
    instrument_id: int,
    changed_refs: set[str],
    changed_models: set[str],
    reason: str,
) -> int:
    rows = session.scalars(
        select(AnalysisSectionCache).where(
            AnalysisSectionCache.instrument_id == instrument_id,
            AnalysisSectionCache.invalidated_at.is_(None),
        )
    ).all()
    now = datetime.now(UTC).replace(tzinfo=None)
    invalidated = 0
    for row in rows:
        refs = set(row.input_refs_json)
        models = set(row.model_versions_json)
        if refs & changed_refs or models & changed_models:
            row.invalidated_at = now
            row.invalidation_reason = reason
            invalidated += 1
    session.flush()
    return invalidated
