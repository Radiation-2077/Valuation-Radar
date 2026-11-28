from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.data.collectors.base import HttpCapture
from app.data.errors import ErrorCode
from app.models import MacroObservation

DEFAULT_TTL_HOURS = 24.0


@dataclass(frozen=True)
class MacroImportSummary:
    imported: int
    skipped_stale: int
    skipped_invalid: int
    errors: list[str] = field(default_factory=list)
    captures: list[HttpCapture] = field(default_factory=list)


def load_common_macro(session: Session, common_dir: Path) -> int:
    return load_common_macro_report(session, common_dir).imported


def load_common_macro_report(
    session: Session,
    common_dir: Path,
    *,
    now: datetime | None = None,
) -> MacroImportSummary:
    if not common_dir.is_dir():
        return MacroImportSummary(0, 0, 0)
    reference_time = _normalize_utc(now or datetime.now(UTC))
    imported = 0
    skipped_stale = 0
    skipped_invalid = 0
    errors: list[str] = []
    captures: list[HttpCapture] = []
    for path in sorted(common_dir.glob("*.json")):
        started_at = _normalize_utc(now or datetime.now(UTC))
        raw_body: bytes | None = None
        try:
            raw_body = path.read_bytes()
            payload = json.loads(raw_body)
            observed_at = _parse_required_datetime(payload.get("updated_at"))
            ttl_hours = _parse_ttl(payload.get("ttl_hours"))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            skipped_invalid += 1
            errors.append(f"{path.name}: {exc}")
            captures.append(
                _macro_capture(
                    path,
                    raw_body,
                    started_at,
                    error_code=ErrorCode.RESPONSE_SCHEMA_CHANGED,
                    error_message=str(exc),
                )
            )
            continue
        if observed_at + _hours(ttl_hours) < reference_time:
            skipped_stale += 1
            errors.append(f"{path.name}: stale cache ignored")
            captures.append(
                _macro_capture(
                    path,
                    raw_body,
                    started_at,
                    error_code=ErrorCode.STALE_DATA,
                    error_message="cache TTL expired",
                )
            )
            continue
        file_invalid = False
        unit = str(payload.get("unit") or "")
        for key, item in (payload.get("items") or {}).items():
            value = item.get("value")
            as_of = item.get("as_of")
            if not isinstance(value, (int, float)) or not isinstance(as_of, str):
                skipped_invalid += 1
                errors.append(f"{path.name}:{key}: invalid value/as_of")
                file_invalid = True
                continue
            source = str(item.get("source") or payload.get("source") or path.stem)
            try:
                parsed_as_of = date.fromisoformat(as_of)
            except ValueError:
                skipped_invalid += 1
                errors.append(f"{path.name}:{key}: invalid as_of")
                file_invalid = True
                continue
            existing = session.scalar(
                select(MacroObservation).where(
                    MacroObservation.key == key,
                    MacroObservation.source == source,
                    MacroObservation.as_of == parsed_as_of,
                )
            )
            if existing is not None:
                continue
            session.add(
                MacroObservation(
                    key=key,
                    as_of=parsed_as_of,
                    observed_at=observed_at,
                    value=float(value),
                    unit=unit,
                    source=source,
                    raw=dict(item),
                )
            )
            imported += 1
        capture = _macro_capture(path, raw_body, started_at)
        if file_invalid:
            capture.mark_invalid(
                ErrorCode.RESPONSE_SCHEMA_CHANGED,
                "cache contains one or more invalid items",
            )
        else:
            capture.validation_passed = True
        captures.append(capture)
    session.flush()
    return MacroImportSummary(
        imported=imported,
        skipped_stale=skipped_stale,
        skipped_invalid=skipped_invalid,
        errors=errors,
        captures=captures,
    )


def latest_macro_values(session: Session) -> dict[str, float]:
    rows = session.scalars(
        select(MacroObservation).order_by(
            MacroObservation.observed_at.desc(),
            MacroObservation.id.desc(),
        )
    ).all()
    values: dict[str, float] = {}
    for row in rows:
        values.setdefault(row.key, row.value)
    return values


def _parse_required_datetime(value: object) -> datetime:
    if not isinstance(value, str) or not value:
        raise ValueError("updated_at is required")
    return _normalize_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))


def _parse_ttl(value: object) -> float:
    if value is None:
        return DEFAULT_TTL_HOURS
    if not isinstance(value, (int, float)) or value <= 0:
        raise ValueError("ttl_hours must be positive")
    return float(value)


def _normalize_utc(value: datetime) -> datetime:
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _hours(value: float) -> timedelta:
    return timedelta(hours=value)


def _macro_capture(
    path: Path,
    body: bytes | None,
    captured_at: datetime,
    *,
    error_code: ErrorCode | None = None,
    error_message: str = "",
) -> HttpCapture:
    return HttpCapture(
        provider="common",
        adapter_id="common.macro",
        adapter_version="1.0.0",
        url=f"file://{path.resolve()}",
        method="GET",
        params={},
        headers_safe={},
        attempt_number=1,
        started_at=captured_at,
        finished_at=captured_at,
        http_status=None,
        content_type="application/json",
        content_encoding="utf-8",
        body=body,
        error_code=error_code,
        error_message=error_message,
        observed_at=captured_at.date(),
        available_at=captured_at.date(),
        available_at_basis="fetched_at",
        validation_passed=error_code is None,
        metadata={"parser_version": "common.macro.1.0.0", "source_path": str(path)},
    )
