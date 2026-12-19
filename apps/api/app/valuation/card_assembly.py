from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.valuation.card_builder import (
    assemble_card,
    build_card_assembly_input,
    build_card_validation_report,
)


class CardAssemblyBlocked(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class CardAssemblyResult:
    card: dict[str, Any]
    assembly_input: dict[str, Any]
    validation_report: dict[str, Any]


def assemble_valuation_card(
    *,
    run_id: str,
    packet: dict[str, Any],
    judgment: dict[str, Any],
    model_results: list[dict[str, Any]],
    generated_at: str,
) -> CardAssemblyResult:
    facts = _latest_facts(packet)
    results = {
        _result_key(result): result
        for result in model_results
    }
    macro = {
        key: _first_fact(facts, (f"macro.{key}",))
        for key in ("rf_cny", "rf_usd", "usd_cny", "hkd_cny")
    }
    required_macro = {"rf_cny"}
    if "H" in packet["codes"]:
        required_macro.add("hkd_cny")
    missing_macro = sorted(
        key
        for key in required_macro
        if macro.get(key) is None
    )
    if missing_macro:
        raise CardAssemblyBlocked(
            "card_macro_missing",
            "card macro inputs are missing: "
            + ", ".join(missing_macro),
        )
    macro_refs = {
        key: str(fact["fact_id"])
        for key, fact in macro.items()
        if fact is not None
    }
    macro_refs["as_of"] = macro_refs["rf_cny"]
    primary_model_id = str(
        (judgment.get("model_selection") or [{}])[0].get("model_id") or ""
    )
    market_sources = [
        _market_source(
            market=market,
            code=code,
            facts=facts,
            results=results,
            primary_model_id=primary_model_id,
        )
        for market, code in sorted(packet["codes"].items())
    ]
    assembly_input = build_card_assembly_input(
        market_sources=market_sources,
        macro_refs=macro_refs,
        generated_at=generated_at,
    )
    card = assemble_card(
        packet=packet,
        judgment=judgment,
        model_results=model_results,
        market_sources=assembly_input["market_sources"],
        macro_refs=assembly_input["macro_refs"],
        generated_at=generated_at,
        reusable_sections=assembly_input["reusable_sections"],
    )
    validation = build_card_validation_report(
        run_id=run_id,
        card=card,
        packet=packet,
        judgment=judgment,
        model_results=model_results,
    )
    return CardAssemblyResult(
        card=card,
        assembly_input=assembly_input,
        validation_report=validation,
    )


def _market_source(
    *,
    market: str,
    code: str,
    facts: dict[str, dict[str, Any]],
    results: dict[str, dict[str, Any]],
    primary_model_id: str,
) -> dict[str, Any]:
    price = _first_fact(facts, (f"quote.price_{market.lower()}",))
    if price is None:
        raise CardAssemblyBlocked(
            "card_price_missing",
            f"{market} price is missing",
        )
    percentile = _first_fact(
        facts,
        (
            f"valuation.{market.lower()}.pb_percentile",
            *(
                ("valuation.pb_percentile",)
                if market == "A"
                else ()
            ),
        ),
    )
    if percentile is None:
        raise CardAssemblyBlocked(
            "card_percentile_missing",
            f"{market} PB percentile is missing",
        )
    required_models = {
        "market_valuation_metrics",
        "safety_margin",
        "expected_return_total",
        "position_tranches",
        "position_price_ladder",
        "maximum_drawdown",
    }
    missing_models = sorted(
        model_id
        for model_id in required_models
        if f"{model_id}@{market}" not in results
    )
    if missing_models:
        raise CardAssemblyBlocked(
            "card_model_missing",
            f"{market} card is missing models: "
            + ", ".join(missing_models),
        )
    if market == "H":
        range_id = "currency_convert_range"
        range_field_prefix = "fair_price"
    else:
        range_id, range_field_prefix = _global_range_result(
            results,
            primary_model_id,
        )
    range_prefix = _model_prefix(range_id, market if market == "H" else None)
    metrics_prefix = _model_prefix("market_valuation_metrics", market)
    return {
        "market": market,
        "code": code,
        "currency": _currency_from_price(price),
        "price_ref": str(price["fact_id"]),
        "fair_low_ref": (
            f"{range_prefix}.outputs.{range_field_prefix}_low"
        ),
        "fair_mid_ref": (
            f"{range_prefix}.outputs.{range_field_prefix}_mid"
        ),
        "fair_high_ref": (
            f"{range_prefix}.outputs.{range_field_prefix}_high"
        ),
        "pe_ref": f"{metrics_prefix}.outputs.pe",
        "pb_ref": f"{metrics_prefix}.outputs.pb",
        "dividend_yield_after_tax_ref": (
            f"{metrics_prefix}.outputs.dividend_yield_after_tax"
        ),
        "percentile_ref": str(percentile["fact_id"]),
        "safety_margin_ref": (
            f"{_model_prefix('safety_margin', market)}.outputs.safety_margin"
        ),
        "downside_ref": (
            f"{_model_prefix('maximum_drawdown', market)}"
            ".outputs.max_drawdown_pct"
        ),
        "expected_return_refs": {
            "dividend": (
                f"{_model_prefix('expected_return_total', market)}"
                ".outputs.dividend"
            ),
            "growth": (
                f"{_model_prefix('expected_return_total', market)}"
                ".outputs.growth"
            ),
            "valuation": (
                f"{_model_prefix('expected_return_total', market)}"
                ".outputs.valuation"
            ),
            "fx": (
                f"{_model_prefix('expected_return_total', market)}"
                ".outputs.fx"
            ),
            "total": (
                f"{_model_prefix('expected_return_total', market)}"
                ".outputs.expected_return_total"
            ),
        },
        "tranche_refs": [
            {
                "price_ref": (
                    f"{_model_prefix('position_price_ladder', market)}"
                    f".outputs.tranche_price_{level}"
                ),
                "allocation_ref": (
                    f"{_model_prefix('position_tranches', market)}"
                    f".outputs.{key}"
                ),
            }
            for level, key in enumerate(
                (
                    "tranche_valuation",
                    "tranche_evidence",
                    "tranche_stabilization",
                    "tranche_catalyst",
                ),
                start=1,
            )
        ],
    }


def _global_range_result(
    results: dict[str, dict[str, Any]],
    primary_model_id: str,
) -> tuple[str, str]:
    for model_id in (
        primary_model_id,
        "pev_sensitivity",
        "normalized_earnings_pe",
        "growth_scenario",
        "distress_recovery",
    ):
        result = results.get(model_id)
        if result is None:
            continue
        outputs = result.get("outputs", {})
        for field_prefix in ("fair_price", "fair_value"):
            if {
                f"{field_prefix}_low",
                f"{field_prefix}_mid",
                f"{field_prefix}_high",
            }.issubset(outputs):
                return model_id, field_prefix
    raise CardAssemblyBlocked(
        "card_range_missing",
        "card is missing fair low/mid/high outputs",
    )


def _model_prefix(model_id: str, market: str | None) -> str:
    return f"model:{model_id}@{market}" if market else f"model:{model_id}"


def _result_key(result: dict[str, Any]) -> str:
    model_id = str(result["model_id"])
    market = result.get("market")
    return f"{model_id}@{market}" if market else model_id


def _latest_facts(packet: dict[str, Any]) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for fact in packet.get("facts", []):
        code = str(fact["metric_code"])
        current = latest.get(code)
        if current is None or str(fact["period_end"]) > str(current["period_end"]):
            latest[code] = fact
    return latest


def _first_fact(
    facts: dict[str, dict[str, Any]],
    codes: tuple[str, ...],
) -> dict[str, Any] | None:
    for code in codes:
        fact = facts.get(code)
        if fact is not None and isinstance(fact.get("value"), (int, float)):
            return fact
    return None


def _currency_from_price(fact: dict[str, Any]) -> str:
    unit = str(fact.get("unit") or "CNY/share")
    return unit.split("/", 1)[0]
