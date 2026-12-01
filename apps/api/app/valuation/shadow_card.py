from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.valuation.card_builder import (
    assemble_card,
    build_card_assembly_input,
    build_card_validation_report,
)


class ShadowCardBlocked(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ShadowCardResult:
    card: dict[str, Any]
    assembly_input: dict[str, Any]
    validation_report: dict[str, Any]


def build_shadow_card(
    *,
    run_id: str,
    packet: dict[str, Any],
    judgment: dict[str, Any],
    model_results: list[dict[str, Any]],
    generated_at: str,
) -> ShadowCardResult:
    if len(packet["codes"]) != 1:
        raise ShadowCardBlocked(
            "multi_market_card_not_supported",
            "shadow card assembly currently requires one market",
        )
    market, code = next(iter(packet["codes"].items()))
    facts = _latest_facts(packet)
    metrics = {
        str(metric["metric_id"]): metric
        for metric in packet.get("derived_metrics", [])
    }
    results = {
        str(result["model_id"]): result
        for result in model_results
    }
    required_results = {
        "safety_margin",
        "expected_return_total",
        "position_tranches",
        "position_price_ladder",
        "maximum_drawdown",
    }
    missing_results = sorted(required_results - set(results))
    if missing_results:
        raise ShadowCardBlocked(
            "shadow_card_model_missing",
            "shadow card is missing model results: "
            + ", ".join(missing_results),
        )
    range_result = _range_result(model_results)
    if range_result is None:
        raise ShadowCardBlocked(
            "shadow_card_range_missing",
            "shadow card is missing fair low/mid/high outputs",
        )
    price = _first_fact(
        facts,
        (
            f"quote.price_{market.lower()}",
            "quote.price_cn",
            "quote.price_a",
            "quote.price_h",
            "quote.price_us",
        ),
    )
    pe = _first_fact(facts, ("valuation.pe_ttm", "valuation.pe_lar"))
    pb_fact = _first_fact(facts, ("valuation.pb_mrq",))
    pb_metric = metrics.get("metric:pb")
    dividend = _first_fact(facts, ("dividend.yield_after_tax",))
    after_tax_dividend_result = results.get("after_tax_dividend_yield")
    percentile = _first_fact(facts, ("valuation.pb_percentile",))
    macro = {
        key: _first_fact(facts, (f"macro.{key}",))
        for key in ("rf_cny", "rf_usd", "usd_cny", "hkd_cny")
    }
    missing = {
        "price": price,
        "pe": pe,
        "pb": pb_fact or pb_metric,
        "dividend_yield_after_tax": dividend or after_tax_dividend_result,
        "percentile": percentile,
        **macro,
    }
    missing_names = sorted(
        key
        for key, value in missing.items()
        if value is None
    )
    if missing_names:
        raise ShadowCardBlocked(
            "shadow_card_input_missing",
            "shadow card inputs are missing: " + ", ".join(missing_names),
        )
    assert price is not None
    assert pe is not None
    assert percentile is not None
    range_id = str(range_result["model_id"])
    safety = results["safety_margin"]["outputs"]
    expected = results["expected_return_total"]["outputs"]
    allocation = results["position_tranches"]["outputs"]
    ladder = results["position_price_ladder"]["outputs"]
    drawdown = results["maximum_drawdown"]["outputs"]
    pb_ref = (
        str(pb_fact["fact_id"])
        if pb_fact is not None
        else "metric:pb"
    )
    dividend_ref = (
        str(dividend["fact_id"])
        if dividend is not None
        else "model:after_tax_dividend_yield.outputs.dividend_yield_after_tax"
    )
    macro_refs = {
        key: str(fact["fact_id"])
        for key, fact in macro.items()
        if fact is not None
    }
    macro_refs["as_of"] = macro_refs["rf_cny"]
    market_source = {
        "market": market,
        "code": code,
        "currency": _currency_from_price(price),
        "price_ref": str(price["fact_id"]),
        "fair_low_ref": f"model:{range_id}.outputs.fair_price_low",
        "fair_mid_ref": f"model:{range_id}.outputs.fair_price_mid",
        "fair_high_ref": f"model:{range_id}.outputs.fair_price_high",
        "pe_ref": str(pe["fact_id"]),
        "pb_ref": pb_ref,
        "dividend_yield_after_tax_ref": dividend_ref,
        "percentile_ref": str(percentile["fact_id"]),
        "safety_margin_ref": "model:safety_margin.outputs.safety_margin",
        "downside_ref": "model:maximum_drawdown.outputs.max_drawdown_pct",
        "expected_return_refs": {
            "dividend": "model:expected_return_total.outputs.dividend",
            "growth": "model:expected_return_total.outputs.growth",
            "valuation": "model:expected_return_total.outputs.valuation",
            "fx": "model:expected_return_total.outputs.fx",
            "total": (
                "model:expected_return_total.outputs.expected_return_total"
            ),
        },
        "tranche_refs": [
            {
                "price_ref": (
                    f"model:position_price_ladder.outputs.tranche_price_{level}"
                ),
                "allocation_ref": (
                    "model:position_tranches.outputs."
                    + key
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
    del safety, expected, allocation, ladder, drawdown
    assembly_input = build_card_assembly_input(
        market_sources=[market_source],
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
    return ShadowCardResult(
        card=card,
        assembly_input=assembly_input,
        validation_report=validation,
    )


def _range_result(
    results: list[dict[str, Any]],
) -> dict[str, Any] | None:
    return next(
        (
            result
            for result in results
            if {
                "fair_price_low",
                "fair_price_mid",
                "fair_price_high",
            }.issubset(result.get("outputs", {}))
        ),
        None,
    )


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
