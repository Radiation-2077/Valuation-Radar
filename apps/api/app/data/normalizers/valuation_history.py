from __future__ import annotations

from datetime import date
from typing import Any

from app.data.facts import FactDraft

VALUATION_PARSER_VERSION = "eastmoney.valuation_history.1.0.0"

VALUATION_FIELDS = (
    ("PE_TTM", "valuation.pe_ttm", "x"),
    ("PE_LAR", "valuation.pe_lar", "x"),
    ("PB_MRQ", "valuation.pb_mrq", "x"),
    ("PS_TTM", "valuation.ps_ttm", "x"),
    ("PCF_OCF_TTM", "valuation.pcf_ocf_ttm", "x"),
    ("TOTAL_MARKET_CAP", "market.total_market_cap", "CNY"),
    ("NOTLIMITED_MARKETCAP_A", "market.free_float_market_cap", "CNY"),
    ("TOTAL_SHARES", "market.total_shares", "shares"),
    ("FREE_SHARES_A", "market.free_float_shares", "shares"),
    ("CLOSE_PRICE", "market.close_price", "CNY/share"),
)


def normalize_valuation_history_rows(
    rows: list[dict[str, Any]],
    *,
    instrument_id: int,
    source_snapshot_id: int,
    source_attempt_id: int | None,
    fetched_at: date,
    market: str | None = None,
) -> list[FactDraft]:
    drafts: list[FactDraft] = []
    ordered_rows = sorted(
        enumerate(rows),
        key=lambda item: (_date(item[1].get("TRADE_DATE")), item[0]),
    )
    pb_history: list[float] = []
    for index, row in ordered_rows:
        trade_date = _date(row.get("TRADE_DATE"))
        for field_name, metric_code, unit in VALUATION_FIELDS:
            if market is not None:
                metric_code = metric_code.replace(
                    "valuation.",
                    f"valuation.{market.lower()}.",
                    1,
                )
            value = _number(row.get(field_name))
            if value is None:
                continue
            drafts.append(
                FactDraft(
                    instrument_id=instrument_id,
                    provider="eastmoney",
                    adapter_id="eastmoney.valuation_history",
                    metric_code=metric_code,
                    period_start=None,
                    period_end=trade_date,
                    period_type="point_in_time",
                    frequency="daily",
                    basis="reported",
                    currency="CNY",
                    unit=unit,
                    numeric_value=value,
                    text_value=None,
                    observed_at=trade_date,
                    available_at=fetched_at,
                    available_at_basis="fetched_at",
                    backtest_eligible=False,
                    source_snapshot_id=source_snapshot_id,
                    source_attempt_id=source_attempt_id,
                    source_locator=f"result.data[{index}].{field_name}",
                    parser_version=VALUATION_PARSER_VERSION,
                    quality_status="single_source",
                    metadata={
                        "report_name": "RPT_VALUEANALYSIS_DET",
                        "raw_field": field_name,
                    },
                )
            )
        pb_value = _number(row.get("PB_MRQ"))
        if pb_value is not None:
            pb_history.append(pb_value)
            percentile = (
                sum(item <= pb_value for item in pb_history)
                / len(pb_history)
                * 100
            )
            drafts.append(
                FactDraft(
                    instrument_id=instrument_id,
                    provider="eastmoney",
                    adapter_id="eastmoney.valuation_history",
                    metric_code=(
                        f"valuation.{market.lower()}.pb_percentile"
                        if market is not None
                        else "valuation.pb_percentile"
                    ),
                    period_start=None,
                    period_end=trade_date,
                    period_type="point_in_time",
                    frequency="daily",
                    basis="reported",
                    currency="CNY",
                    unit="%",
                    numeric_value=percentile,
                    text_value=None,
                    observed_at=trade_date,
                    available_at=fetched_at,
                    available_at_basis="fetched_at",
                    backtest_eligible=False,
                    source_snapshot_id=source_snapshot_id,
                    source_attempt_id=source_attempt_id,
                    source_locator=f"result.data[{index}].PB_MRQ",
                    parser_version=VALUATION_PARSER_VERSION,
                    quality_status="single_source",
                    metadata={
                        "report_name": "RPT_VALUEANALYSIS_DET",
                        "derived_from": "PB_MRQ history",
                    },
                )
            )
    return drafts


def normalize_component_rows(
    rows: list[dict[str, Any]],
    *,
    subject_kind: str,
    instrument_id: int,
    source_snapshot_id: int,
    source_attempt_id: int | None,
    fallback_available_at: date,
) -> list[FactDraft]:
    drafts: list[FactDraft] = []
    for index, row in enumerate(rows):
        observed_at = _date(row.get("TRADE_DATE"))
        component_code = str(row.get("COMPONENT_CODE") or "")
        weight = _number(row.get("WEIGHT_PCT"))
        pb = _number(row.get("PB"))
        if not component_code:
            raise ValueError(f"component row {index} has no code")
        common: dict[str, Any] = {
            "instrument_id": instrument_id,
            "provider": "eastmoney",
            "adapter_id": f"{subject_kind}.components",
            "period_start": None,
            "period_end": observed_at,
            "period_type": "point_in_time",
            "frequency": "event",
            "basis": "reported",
            "currency": "CNY",
            "observed_at": observed_at,
            "available_at": fallback_available_at,
            "available_at_basis": "fetched_at",
            "backtest_eligible": False,
            "source_snapshot_id": source_snapshot_id,
            "source_attempt_id": source_attempt_id,
            "parser_version": f"{subject_kind}.components.1.0.0",
            "quality_status": "single_source",
            "metadata": {
                "subject_kind": subject_kind,
                "component_code": component_code,
            },
        }
        if weight is not None:
            drafts.append(
                FactDraft(
                    **common,
                    metric_code="index.component_weight",
                    unit="%",
                    numeric_value=weight,
                    text_value=None,
                    source_locator=f"result.data[{index}].WEIGHT_PCT",
                )
            )
        if pb is not None:
            drafts.append(
                FactDraft(
                    **common,
                    metric_code="index.component_pb",
                    unit="x",
                    numeric_value=pb,
                    text_value=None,
                    source_locator=f"result.data[{index}].PB",
                )
            )
    return drafts


def _date(value: object) -> date:
    if not isinstance(value, str):
        raise ValueError("trade date is missing")
    return date.fromisoformat(value[:10])


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)

