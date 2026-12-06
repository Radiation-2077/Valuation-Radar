from __future__ import annotations

from datetime import date
from typing import Any

from app.data.facts import FactDraft

FORECAST_PARSER_VERSION = "eastmoney.forecasts.1.0.0"


def normalize_forecast_rows(
    rows: list[dict[str, Any]],
    *,
    instrument_id: int,
    source_snapshot_id: int,
    source_attempt_id: int | None,
    fallback_available_at: date,
    fallback_available_at_basis: str,
) -> list[FactDraft]:
    consensus = next(
        (
            row
            for row in rows
            if isinstance(row.get("ORG_NAME_ABBR"), str)
            and "平均" in str(row["ORG_NAME_ABBR"])
        ),
        None,
    )
    if consensus is None:
        raise ValueError("consensus average row is missing")
    published_at = _publication_date(consensus)
    available_at = published_at or fallback_available_at
    common: dict[str, Any] = {
        "instrument_id": instrument_id,
        "provider": "eastmoney",
        "adapter_id": "eastmoney.forecasts",
        "frequency": "annual",
        "basis": "consensus",
        "currency": "CNY",
        "observed_at": available_at,
        "available_at": available_at,
        "available_at_basis": (
            "notice_date" if published_at is not None else fallback_available_at_basis
        ),
        "backtest_eligible": True,
        "source_snapshot_id": source_snapshot_id,
        "source_attempt_id": source_attempt_id,
        "parser_version": FORECAST_PARSER_VERSION,
        "quality_status": "single_source",
    }
    drafts: list[FactDraft] = []
    series: list[tuple[int, float, str]] = []
    for index in range(1, 5):
        year = _integer(consensus.get(f"YEAR{index}"))
        eps = _number(consensus.get(f"EPS{index}"))
        mark = str(consensus.get(f"YEAR_MARK{index}") or "")
        if year is None or eps is None:
            continue
        series.append((year, eps, mark))
        metric_code = (
            f"consensus.eps_forecast_{index - 1}"
            if mark == "E"
            else f"consensus.eps_actual_{year}"
        )
        drafts.append(
            FactDraft(
                **common,
                metric_code=metric_code,
                period_start=date(year, 1, 1),
                period_end=date(year, 12, 31),
                period_type="annual",
                unit="CNY/share",
                numeric_value=eps,
                text_value=None,
                source_locator=f"jgyc[consensus].EPS{index}",
                metadata={
                    "year": year,
                    "year_mark": mark,
                    "analyst_org": consensus.get("ORG_NAME_ABBR"),
                },
            )
        )
    estimates = [item for item in series if item[2] == "E"]
    actual = next((item for item in series if item[2] == "A"), None)
    if estimates and actual is not None:
        actual_year, actual_value, _ = actual
        first_year, first_estimate, _ = estimates[0]
        if actual_value > 0:
            drafts.append(
                FactDraft(
                    **common,
                    metric_code="consensus.eps_growth_next_fy",
                    period_start=date(actual_year, 1, 1),
                    period_end=date(first_year, 12, 31),
                    period_type="annual",
                    unit="%",
                    numeric_value=(first_estimate / actual_value - 1) * 100,
                    text_value=None,
                    source_locator="derived.consensus.next_fy_growth",
                    metadata={
                        "formula": "first_estimate / actual_eps - 1",
                        "actual_year": actual_year,
                        "first_estimate_year": first_year,
                        "actual_eps": actual_value,
                        "first_estimate": first_estimate,
                    },
                )
            )
        final_year, final_value, _ = estimates[-1]
        if (
            actual_value > 0
            and final_year > actual_year
        ):
            years = final_year - actual_year
            drafts.append(
                FactDraft(
                    **common,
                    metric_code=f"consensus.eps_cagr_{years}y",
                    period_start=date(actual_year, 1, 1),
                    period_end=date(final_year, 12, 31),
                    period_type="annual",
                    unit="%",
                    numeric_value=(
                        (final_value / actual_value) ** (1 / years) - 1
                    )
                    * 100,
                    text_value=None,
                    source_locator="derived.consensus.eps_cagr",
                    metadata={
                        "formula": "(final_eps / actual_eps)^(1/years) - 1",
                        "actual_year": actual_year,
                        "final_year": final_year,
                        "years": years,
                        "actual_eps": actual_value,
                        "final_eps": final_value,
                    },
                )
            )
    return drafts


def _publication_date(row: dict[str, Any]) -> date | None:
    raw = row.get("PUBLISH_DATE")
    if not isinstance(raw, str):
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _integer(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)
