from __future__ import annotations

import math
import re
from datetime import date
from html import unescape
from typing import Any

from app.data.collectors.business import BusinessPageBatch, EastmoneyBusinessReportSet
from app.data.collectors.eastmoney import EastmoneyReportBatch
from app.data.facts import FactDraft

BUSINESS_PARSER_VERSION = "eastmoney.business.1.0.0"


def normalize_business_reports(
    report_set: EastmoneyBusinessReportSet,
    *,
    instrument_id: int,
    snapshot_attempt_by_kind: dict[str, tuple[int, int]],
    fallback_available_at: date,
    fallback_available_at_basis: str,
) -> list[FactDraft]:
    drafts: list[FactDraft] = []
    for kind, report in (
        ("operations", report_set.operations),
        ("survey", report_set.survey),
    ):
        drafts.extend(
            _page_drafts(
                report,
                kind=kind,
                instrument_id=instrument_id,
                reference=snapshot_attempt_by_kind.get(kind),
                fallback_available_at=fallback_available_at,
                fallback_available_at_basis=fallback_available_at_basis,
            )
        )
    drafts.extend(
        _mainop_drafts(
            report_set.mainop,
            instrument_id=instrument_id,
            reference=snapshot_attempt_by_kind.get("mainop"),
            fallback_available_at=fallback_available_at,
            fallback_available_at_basis=fallback_available_at_basis,
        )
    )
    return drafts


def _page_drafts(
    report: BusinessPageBatch,
    *,
    kind: str,
    instrument_id: int,
    reference: tuple[int, int] | None,
    fallback_available_at: date,
    fallback_available_at_basis: str,
) -> list[FactDraft]:
    if reference is None:
        return []
    snapshot_id, attempt_id = reference
    observed_at = report.capture.observed_at or fallback_available_at
    available_at = report.capture.available_at or fallback_available_at
    if kind == "survey":
        rows = report.payload.get("jbzl") or []
        row = rows[0] if rows and isinstance(rows[0], dict) else {}
        return _text_drafts(
            (
                ("company.profile", "ORG_PROFILE", "profile"),
                ("company.business_scope", "BUSINESS_SCOPE", "scope"),
                ("company.industry", "EM2016", "industry"),
            ),
            row=row,
            report=report,
            instrument_id=instrument_id,
            snapshot_id=snapshot_id,
            attempt_id=attempt_id,
            observed_at=observed_at,
            available_at=available_at,
            fallback_available_at_basis=fallback_available_at_basis,
        )

    rows = [
        row
        for row in (report.payload.get("hxtc") or [])
        if isinstance(row, dict)
    ]
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(str(row.get("KEY_CLASSIF") or ""), []).append(row)
    drafts: list[FactDraft] = []
    for metric_code, classif, max_chars in (
        ("business.main_business", "主营业务", 4_000),
        ("business.industry_background", "行业背景", 2_500),
        ("business.competitive_advantage", "核心竞争力", 5_500),
    ):
        value = _join_rows(grouped.get(classif, []), max_chars=max_chars)
        if value:
            drafts.append(
                _text_draft(
                    metric_code=metric_code,
                    value=value,
                    report=report,
                    instrument_id=instrument_id,
                    snapshot_id=snapshot_id,
                    attempt_id=attempt_id,
                    observed_at=observed_at,
                    available_at=available_at,
                    available_at_basis=fallback_available_at_basis,
                    locator=f"hxtc[KEY_CLASSIF={classif}]",
                    metadata={"key_classif": classif},
                )
            )
    return drafts


def _mainop_drafts(
    report: EastmoneyReportBatch,
    *,
    instrument_id: int,
    reference: tuple[int, int] | None,
    fallback_available_at: date,
    fallback_available_at_basis: str,
) -> list[FactDraft]:
    if reference is None or not report.rows:
        return []
    snapshot_id, attempt_id = reference
    latest_period = max(
        (
            str(row.get("REPORT_DATE") or "")[:10]
            for row in report.rows
        ),
        default="",
    )
    if not latest_period:
        return []
    try:
        period_end = date.fromisoformat(latest_period)
    except ValueError:
        return []
    rows = [
        row
        for row in report.rows
        if str(row.get("REPORT_DATE") or "")[:10] == latest_period
        and str(row.get("MAINOP_TYPE") or "") in {"2", "3"}
    ]
    if not rows:
        return []
    groups: dict[str, list[str]] = {"2": [], "3": []}
    for row in rows:
        group = str(row.get("MAINOP_TYPE") or "")
        item = str(row.get("ITEM_NAME") or "").strip()
        if not item or group not in groups:
            continue
        income = _number(row.get("MAIN_BUSINESS_INCOME"))
        ratio = _number(row.get("MBI_RATIO"))
        gross_margin = _number(row.get("GROSS_RPOFIT_RATIO"))
        parts = [item]
        if income is not None:
            parts.append(f"收入{income / 100_000_000:.2f}亿元")
        if ratio is not None:
            parts.append(f"占主营业务收入{ratio:.1f}%")
        if gross_margin is not None:
            parts.append(f"毛利率{gross_margin:.1f}%")
        groups[group].append("，".join(parts))
    labels = (("2", "按产品或服务"), ("3", "按地区"))
    lines = [
        f"{label}：{'；'.join(groups[key])}"
        for key, label in labels
        if groups[key]
    ]
    if not lines:
        return []
    observed_at = report.capture.observed_at or fallback_available_at
    available_at = report.capture.available_at or fallback_available_at
    return [
        _text_draft(
            metric_code="business.segment_mix",
            value=f"{latest_period} " + "。".join(lines),
            report=report,
            instrument_id=instrument_id,
            snapshot_id=snapshot_id,
            attempt_id=attempt_id,
            observed_at=observed_at,
            available_at=available_at,
            available_at_basis=(
                report.capture.available_at_basis
                or fallback_available_at_basis
            ),
            locator="result.data[REPORT_DATE=latest]",
            metadata={
                "report_period": latest_period,
                "item_count": len(rows),
            },
            period_end=period_end,
            period_type="ytd",
        )
    ]


def _text_drafts(
    fields: tuple[tuple[str, str, str], ...],
    *,
    row: dict[str, Any],
    report: BusinessPageBatch,
    instrument_id: int,
    snapshot_id: int,
    attempt_id: int,
    observed_at: date,
    available_at: date,
    fallback_available_at_basis: str,
) -> list[FactDraft]:
    drafts: list[FactDraft] = []
    for metric_code, field_name, locator_name in fields:
        value = _clean_text(row.get(field_name))
        if not value:
            continue
        drafts.append(
            _text_draft(
                metric_code=metric_code,
                value=value,
                report=report,
                instrument_id=instrument_id,
                snapshot_id=snapshot_id,
                attempt_id=attempt_id,
                observed_at=observed_at,
                available_at=available_at,
                available_at_basis=fallback_available_at_basis,
                locator=f"jbzl[0].{field_name}",
                metadata={"raw_field": field_name, "locator_name": locator_name},
            )
        )
    return drafts


def _text_draft(
    *,
    metric_code: str,
    value: str,
    report: BusinessPageBatch | EastmoneyReportBatch,
    instrument_id: int,
    snapshot_id: int,
    attempt_id: int,
    observed_at: date,
    available_at: date,
    available_at_basis: str,
    locator: str,
    metadata: dict[str, Any],
    period_end: date | None = None,
    period_type: str = "point_in_time",
) -> FactDraft:
    return FactDraft(
        instrument_id=instrument_id,
        provider="eastmoney",
        adapter_id=report.adapter_id,
        metric_code=metric_code,
        period_start=None,
        period_end=period_end or observed_at,
        period_type=period_type,
        frequency="event",
        basis="reported",
        currency="N/A",
        unit="text",
        numeric_value=None,
        text_value=value,
        observed_at=observed_at,
        available_at=available_at,
        available_at_basis=available_at_basis,
        backtest_eligible=False,
        source_snapshot_id=snapshot_id,
        source_attempt_id=attempt_id,
        source_locator=locator,
        parser_version=BUSINESS_PARSER_VERSION,
        quality_status="single_source",
        metadata=metadata,
    )


def _join_rows(rows: list[dict[str, Any]], *, max_chars: int) -> str:
    parts: list[str] = []
    consumed = 0
    for row in rows:
        keyword = _clean_text(row.get("KEYWORD"))
        content = _clean_text(row.get("MAINPOINT_CONTENT"))
        if not content:
            continue
        text = f"{keyword}：{content}" if keyword else content
        remaining = max_chars - consumed
        if remaining <= 0:
            break
        if len(text) > remaining:
            text = text[:remaining].rstrip("，,；;、 ")
        parts.append(text)
        consumed += len(text) + 1
    return "；".join(parts)


def _clean_text(value: object) -> str:
    text = unescape(re.sub(r"<[^>]+>", " ", str(value or "")))
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value.replace(",", "").strip())
        except ValueError:
            return None
    else:
        return None
    return number if math.isfinite(number) else None
