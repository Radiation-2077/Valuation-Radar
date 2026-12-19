from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from app.domain.asset_classification import classify_asset_profile
from app.valuation.contracts import ModelDefinition, ModelInputs
from app.valuation.models.financial import pb_roe_scenarios
from app.valuation.models.stable import gordon_scenarios
from app.valuation.registry import get_model
from app.valuation.tax_policy import (
    INDIVIDUAL_DIVIDEND_TAX_RATE_A,
    INDIVIDUAL_DIVIDEND_TAX_RATE_H,
)


class ModelPlanningError(ValueError):
    def __init__(self, errors: list[dict[str, str]]) -> None:
        super().__init__(
            "; ".join(
                f"{item['model_id']}.{item['field']}: {item['message']}"
                for item in errors
            )
        )
        self.errors = errors


@dataclass(frozen=True)
class PlannedModel:
    definition: ModelDefinition
    inputs: ModelInputs


CONSERVATIVE_REQUIRED_RETURN_A = 9.0
CONSERVATIVE_H_SHARE_PREMIUM = 1.0


def plan_selected_models(
    packet: dict[str, Any],
    judgment: dict[str, Any],
) -> list[PlannedModel]:
    facts = _latest_facts(packet)
    assumptions = {
        str(item["key"]): item
        for item in judgment.get("assumptions", [])
    }
    selection = list(judgment.get("model_selection", []))
    analysis_market = _analysis_market(packet)
    current_price, price_conversion = _analysis_current_price(
        facts,
        market=analysis_market,
        convert_h_price=(
            analysis_market == "H"
            and any(
                str(item.get("model_id")) in {"gordon_reverse", "peg"}
                for item in selection
            )
        ),
    )
    errors: list[dict[str, str]] = []
    planned: list[PlannedModel] = []
    for selected in selection:
        model_id = str(selected["model_id"])
        try:
            definition = get_model(model_id)
        except LookupError:
            errors.append(
                _error(model_id, "model_id", "model is not registered")
            )
            continue
        builder = _BUILDERS.get(model_id)
        if builder is None:
            errors.append(
                _error(
                    model_id,
                    "model_id",
                    "no point-in-time input planner is implemented for this model",
                )
            )
            continue
        inputs, model_errors = builder(
            packet=packet,
            facts=facts,
            assumptions=assumptions,
            current_price=current_price,
        )
        errors.extend(model_errors)
        if not model_errors:
            planned.append(PlannedModel(definition=definition, inputs=inputs))
    if errors:
        raise ModelPlanningError(errors)
    if not planned:
        raise ModelPlanningError(
            [_error("judgment", "model_selection", "no model was selected")]
        )
    if price_conversion is not None:
        planned.insert(0, price_conversion)
    return planned



def plan_market_card_models(
    packet: dict[str, Any],
    judgment: dict[str, Any],
    analysis_results: list[dict[str, Any]],
) -> list[PlannedModel]:
    facts = _latest_facts(packet)
    selection = list(judgment.get("model_selection") or [])
    primary_model_id = (
        str(selection[0]["model_id"]) if selection else ""
    )
    assumptions = {
        str(item["key"]): item
        for item in judgment.get("assumptions", [])
    }
    errors: list[dict[str, str]] = []
    planned: list[PlannedModel] = []
    primary_result = next(
        (
            result
            for result in analysis_results
            if result.get("market") is None
            and str(result.get("model_id")) == primary_model_id
        ),
        None,
    )
    if primary_result is None:
        raise ModelPlanningError(
            [
                _error(
                    primary_model_id or "model_selection",
                    "primary_model_id",
                    "selected primary model produced no result",
                )
            ]
    )
    primary_outputs = primary_result.get("outputs", {})
    for output_prefix in ("fair_price", "fair_value"):
        if {
            f"{output_prefix}_low",
            f"{output_prefix}_mid",
            f"{output_prefix}_high",
        }.issubset(primary_outputs):
            break
    else:
        output_prefix = ""
    if output_prefix:
        range_id = str(primary_result["model_id"])
        range_refs = {
            f"fair_price_{level}": (
                f"model:{range_id}.outputs.{output_prefix}_{level}"
            )
            for level in ("low", "mid", "high")
        }
        range_values = {
            f"fair_price_{level}": float(
                primary_outputs[f"{output_prefix}_{level}"]
            )
            for level in ("low", "mid", "high")
        }
    else:
        raise ModelPlanningError(
            [
                _error(
                    primary_model_id,
                    "fair_price_range",
                    "selected primary model produced no native price range",
                )
            ]
        )
    bps = _first_fact(facts, ("book_value_per_share",))
    eps = _newest_fact(
        facts,
        (
            "eps_ttm_deduct_basic",
            "eps_ttm_basic",
        ),
    ) or _newest_fact(
        facts,
        (
            "eps_deduct_basic",
            "eps_basic",
        ),
    )
    normalized_eps = _first_fact(facts, ("normalized_eps_cycle",))
    ev_per_share = _first_fact(facts, ("ev_per_share",))
    dividend = _first_fact(
        facts,
        (
            "dividend.cash_per_share_ttm",
            "dividend.cash_per_share_pretax",
        ),
    )
    a_tax_rate = INDIVIDUAL_DIVIDEND_TAX_RATE_A
    h_tax_rate = INDIVIDUAL_DIVIDEND_TAX_RATE_H
    roe, roe_ttm, use_ttm_cap = _pb_roe_facts(packet, facts)
    growth = _assumption(
        assumptions,
        "long_term_growth",
        errors,
        "pb_roe",
    )
    market_ranges: dict[
        str,
        tuple[dict[str, str], dict[str, float]],
    ] = {
        "A": (range_refs, range_values),
    }
    if "H" in packet["codes"]:
        h_models, h_range = _plan_h_analysis(
            primary_model_id=primary_model_id,
            facts=facts,
            assumptions=assumptions,
            eps=eps,
            normalized_eps=normalized_eps,
            ev_per_share=ev_per_share,
            dividend=dividend,
            roe=roe,
            roe_ttm=roe_ttm,
            use_ttm_cap=use_ttm_cap,
            bps=bps,
            growth=growth,
        )
        planned.extend(h_models)
        if h_range is not None:
            market_ranges["H"] = h_range
        else:
            errors.append(
                _error(
                    primary_model_id,
                    "market",
                    "H market requires an independently planned valuation model",
                )
            )
    for label, fact in (("book_value_per_share", bps),):
        if fact is None:
            errors.append(
                _error(
                    "market_valuation_metrics",
                    label,
                    f"missing {label} fact",
                )
            )
    if primary_model_id == "pb_roe" and roe is None:
        errors.append(_error("pb_roe", "roe", "missing ROE fact"))
    for market in sorted(packet["codes"]):
        price = _first_fact(facts, (f"quote.price_{market.lower()}",))
        if price is None:
            errors.append(
                _error("market_valuation_metrics", "price_local", f"missing {market} price")
            )
            continue
        if market == "H":
            fx_fact = _first_fact(facts, ("macro.hkd_cny",))
            fx_value = (
                float(fx_fact["value"])
                if fx_fact is not None
                else None
            )
            fx_ref = str(fx_fact["fact_id"]) if fx_fact is not None else ""
            if fx_value is None:
                errors.append(
                    _error("market_valuation_metrics", "fx_to_cny", "missing HKD/CNY")
                )
                continue
        else:
            fx_value = 1.0
            fx_ref = "parameter:fx_to_cny"
        if bps is None:
            continue
        market_tax_rate = (
            h_tax_rate if market == "H" else a_tax_rate
        )
        if market_tax_rate is None:
            continue
        market_tax_ref = (
            "assumption:dividend_tax_rate_h"
            if market == "H" and "dividend_tax_rate_h" in assumptions
            else "assumption:dividend_tax_rate_h"
            if market == "H"
            else "parameter:a_share_dividend_tax_rate"
        )
        metric_values = {
            "price_local": float(price["value"]),
            "fx_to_cny": fx_value,
            "book_value_per_share": float(bps["value"]),
            "tax_rate": market_tax_rate / 100,
        }
        metric_refs = {
            "price_local": str(price["fact_id"]),
            "fx_to_cny": fx_ref,
            "book_value_per_share": str(bps["fact_id"]),
            "tax_rate": market_tax_ref,
        }
        if eps is not None:
            metric_values["eps"] = float(eps["value"])
            metric_refs["eps"] = str(eps["fact_id"])
        if dividend is not None:
            metric_values["dividend_per_share"] = float(dividend["value"])
            metric_refs["dividend_per_share"] = str(dividend["fact_id"])
        planned.append(
            PlannedModel(
                definition=get_model("market_valuation_metrics"),
                inputs=ModelInputs(
                    values=metric_values,
                    refs=metric_refs,
                    parameters={
                        **({"fx_to_cny": 1.0} if market != "H" else {}),
                        **(
                            {"a_share_dividend_tax_rate": a_tax_rate}
                            if market != "H"
                            else {}
                        ),
                    },
                    market=market,
                ),
            )
        )
        market_range_refs, market_range_values = market_ranges.get(
            market,
            market_ranges["A"],
        )
        market_range_refs = dict(market_range_refs)
        market_range_values = dict(market_range_values)
        if market == "H":
            planned.append(
                PlannedModel(
                    definition=get_model("currency_convert_range"),
                    inputs=ModelInputs(
                        values={
                            "low": market_range_values["fair_price_low"],
                            "mid": market_range_values["fair_price_mid"],
                            "high": market_range_values["fair_price_high"],
                            "fx_to_cny": fx_value,
                        },
                        refs={
                            "low": market_range_refs["fair_price_low"],
                            "mid": market_range_refs["fair_price_mid"],
                            "high": market_range_refs["fair_price_high"],
                            "fx_to_cny": fx_ref,
                        },
                        market=market,
                    ),
                )
            )
            market_range_refs = {
                key: f"model:currency_convert_range@{market}.outputs.{key}"
                for key in range_refs
            }
            market_range_values = {
                key: value / fx_value
                for key, value in market_range_values.items()
            }
        planned.append(
            PlannedModel(
                definition=get_model("safety_margin"),
                inputs=ModelInputs(
                    values={
                        "fair_value": market_range_values["fair_price_mid"],
                        "current_price": float(price["value"]),
                    },
                    refs={
                        "fair_value": market_range_refs["fair_price_mid"],
                        "current_price": str(price["fact_id"]),
                    },
                    market=market,
                ),
            )
        )
        market_dividend_yield = (
            float(dividend["value"])
            * (1 - market_tax_rate / 100)
            / (float(price["value"]) * fx_value)
            * 100
            if dividend is not None
            else 0.0
        )
        risk_free = (
            _first_fact(facts, ("macro.rf_usd", "macro.rf_cny"))
            if market == "H"
            else _first_fact(facts, ("macro.rf_cny",))
        )
        payout_ratio = (
            float(dividend["value"]) / float(eps["value"]) * 100
            if dividend is not None
            and eps is not None
            and float(eps["value"]) > 0
            else 0.0
        )
        operating_cash = _first_fact(
            facts,
            ("operating_cash_flow_ttm",),
        ) or _latest_fact_for_period_types(
            packet,
            "operating_cash_flow",
            ("annual",),
        )
        equity_parent = _first_fact(facts, ("equity_parent",))
        if (
            risk_free is not None
            and dividend is not None
            and operating_cash is not None
            and equity_parent is not None
        ):
            planned.append(
                PlannedModel(
                    definition=get_model("dividend_attractiveness"),
                    inputs=ModelInputs(
                        values={
                            "dividend_yield": market_dividend_yield,
                            "risk_free_rate": float(risk_free["value"]),
                            "payout_ratio": payout_ratio,
                            "dividend_per_share": float(dividend["value"]),
                            "equity_parent": float(equity_parent["value"]),
                            "book_value_per_share": float(bps["value"]),
                            "operating_cash_flow": float(
                                operating_cash["value"]
                            ),
                        },
                        refs={
                            "dividend_yield": (
                                f"model:market_valuation_metrics@{market}"
                                ".outputs.dividend_yield_after_tax"
                            ),
                            "risk_free_rate": str(risk_free["fact_id"]),
                            "payout_ratio": (
                                f"model:market_valuation_metrics@{market}"
                                ".outputs.payout_ratio"
                            ),
                            "dividend_per_share": str(dividend["fact_id"]),
                            "equity_parent": str(equity_parent["fact_id"]),
                            "book_value_per_share": str(bps["fact_id"]),
                            "operating_cash_flow": str(
                                operating_cash["fact_id"]
                            ),
                        },
                        market=market,
                    ),
                )
            )
        expected_valuation_key = (
            "expected_valuation_h"
            if market == "H" and "expected_valuation_h" in assumptions
            else "expected_valuation"
        )
        expected_values = {
            "dividend": market_dividend_yield,
            "growth": _assumption_or_fact(
                assumptions,
                facts,
                "expected_growth",
                (),
                errors,
                "expected_return_total",
            ),
            "fx": _assumption_or_fact(
                assumptions,
                facts,
                "expected_fx",
                (),
                errors,
                "expected_return_total",
            ),
            "valuation": _assumption_or_fact(
                assumptions,
                facts,
                expected_valuation_key,
                (),
                errors,
                "expected_return_total",
            ),
        }
        planned.append(
            PlannedModel(
                definition=get_model("expected_return_total"),
                inputs=ModelInputs(
                    values=expected_values,
                    refs={
                        "dividend": (
                            "model:market_valuation_metrics@"
                            f"{market}.outputs.dividend_yield_after_tax"
                        ),
                        "growth": "assumption:expected_growth",
                        "fx": "assumption:expected_fx",
                        "valuation": (
                            f"assumption:{expected_valuation_key}"
                        ),
                    },
                    market=market,
                ),
            )
        )
        planned.append(
            PlannedModel(
                definition=get_model("position_tranches"),
                inputs=ModelInputs(values={}, market=market),
            )
        )
        planned.append(
            PlannedModel(
                definition=get_model("position_price_ladder"),
                inputs=ModelInputs(
                    values={
                        "current_price": float(price["value"]),
                        "fair_low": market_range_values["fair_price_low"],
                    },
                    refs={
                        "current_price": str(price["fact_id"]),
                        "fair_low": market_range_refs["fair_price_low"],
                    },
                    market=market,
                ),
            )
        )
        stress_price_key = (
            "stress_price_h"
            if market == "H" and "stress_price_h" in assumptions
            else "stress_price"
        )
        stress_price = _assumption(
            assumptions,
            stress_price_key,
            [],
            "maximum_drawdown",
        )
        if stress_price is not None:
            local_stress = (
                stress_price / fx_value
                if market == "H"
                else stress_price
            )
            planned.append(
                PlannedModel(
                    definition=get_model("maximum_drawdown"),
                    inputs=ModelInputs(
                        values={
                            "stress_value": local_stress,
                            "current_price": float(price["value"]),
                        },
                        refs={
                            "stress_value": (
                                f"assumption:{stress_price_key}"
                            ),
                            "current_price": str(price["fact_id"]),
                        },
                        market=market,
                    ),
                )
            )
    if {"A", "H"}.issubset(packet["codes"]):
        price_a = _first_fact(facts, ("quote.price_a",))
        price_h = _first_fact(facts, ("quote.price_h",))
        hkd_cny = _first_fact(facts, ("macro.hkd_cny",))
        if price_a is None or price_h is None or hkd_cny is None:
            errors.append(
                _error(
                    "nominal_premium",
                    "price_h",
                    "A/H nominal premium requires A/H prices and HKD/CNY",
                )
            )
        else:
            planned.append(
                PlannedModel(
                    definition=get_model("nominal_premium"),
                    inputs=ModelInputs(
                        values={
                            "price_a": float(price_a["value"]),
                            "price_h": float(price_h["value"]),
                            "hkd_cny": float(hkd_cny["value"]),
                        },
                        refs={
                            "price_a": str(price_a["fact_id"]),
                            "price_h": str(price_h["fact_id"]),
                            "hkd_cny": str(hkd_cny["fact_id"]),
                        },
                    ),
                )
            )
    if errors:
        raise ModelPlanningError(errors)
    return planned


def _plan_h_analysis(
    *,
    primary_model_id: str,
    facts: dict[str, dict[str, Any]],
    assumptions: dict[str, dict[str, Any]],
    eps: dict[str, Any] | None,
    normalized_eps: dict[str, Any] | None,
    ev_per_share: dict[str, Any] | None,
    dividend: dict[str, Any] | None,
    roe: dict[str, Any] | None,
    roe_ttm: dict[str, Any] | None,
    use_ttm_cap: bool,
    bps: dict[str, Any] | None,
    growth: float | None,
) -> tuple[
    list[PlannedModel],
    tuple[dict[str, str], dict[str, float]] | None,
]:
    if primary_model_id not in {
        "pb_roe",
        "pev_sensitivity",
        "normalized_earnings_pe",
        "growth_scenario",
        "distress_recovery",
        "gordon_reverse",
        "peg",
    }:
        return [], None
    planned: list[PlannedModel] = []
    price_h = _first_fact(facts, ("quote.price_h",))
    fx = _first_fact(facts, ("macro.hkd_cny",))
    price_cny: float | None = None
    price_cny_ref = ""
    if (
        primary_model_id in {"gordon_reverse", "peg"}
        and price_h is not None
        and fx is not None
    ):
        fx_value = float(fx["value"])
        price_cny = float(price_h["value"]) * fx_value
        price_cny_ref = "model:local_currency_to_cny@H.outputs.value_cny"
        planned.append(
            PlannedModel(
                definition=get_model("local_currency_to_cny"),
                inputs=ModelInputs(
                    values={
                        "value_local": float(price_h["value"]),
                        "fx_to_cny": fx_value,
                    },
                    refs={
                        "value_local": str(price_h["fact_id"]),
                        "fx_to_cny": str(fx["fact_id"]),
                    },
                    market="H",
                ),
            )
        )
    required_h = _required_return_for_market(assumptions, "H")
    if primary_model_id == "pb_roe":
        if roe is None or roe_ttm is None or bps is None or growth is None:
            return planned, None
        effective_roe = (
            min(float(roe["value"]), float(roe_ttm["value"]))
            if use_ttm_cap and float(roe_ttm["value"]) > 0
            else float(roe["value"])
        )
        scenarios = pb_roe_scenarios(
            roe=effective_roe,
            growth=growth,
            required_return=required_h,
            book_value_per_share=float(bps["value"]),
        )
        planned.append(
            PlannedModel(
                definition=get_model("pb_roe"),
                inputs=ModelInputs(
                    values={
                        "roe": float(roe["value"]),
                        "roe_ttm": float(roe_ttm["value"]),
                        "growth": growth,
                        "required_return": required_h,
                        "book_value_per_share": float(bps["value"]),
                    },
                    refs={
                        "roe": str(roe["fact_id"]),
                        "roe_ttm": str(roe_ttm["fact_id"]),
                        "growth": "assumption:long_term_growth",
                        "required_return": _required_return_ref("H"),
                        "book_value_per_share": str(bps["fact_id"]),
                    },
                    parameters={"use_ttm_cap": 1.0 if use_ttm_cap else 0.0},
                    market="H",
                ),
            )
        )
        return planned, _h_model_range(
            "pb_roe",
            {
                level: scenarios[f"fair_price_{level}"]
                for level in ("low", "mid", "high")
            },
        )
    if primary_model_id == "gordon_reverse":
        if (
            price_cny is None
            or dividend is None
            or growth is None
            or required_h <= growth
        ):
            return planned, None
        tax_rate = INDIVIDUAL_DIVIDEND_TAX_RATE_H / 100
        after_tax_dividend = float(dividend["value"]) * (1 - tax_rate)
        scenarios = gordon_scenarios(
            dividend_current=after_tax_dividend,
            required_return=required_h / 100,
            growth=growth / 100,
        )
        planned.append(
            PlannedModel(
                definition=get_model("gordon_reverse"),
                inputs=ModelInputs(
                    values={
                        "dividend_current": float(dividend["value"]),
                        "dividend_tax_rate": tax_rate,
                        "required_return": required_h / 100,
                        "growth": growth / 100,
                        "current_price": price_cny,
                    },
                    refs={
                        "dividend_current": str(dividend["fact_id"]),
                        "dividend_tax_rate": "assumption:dividend_tax_rate_h",
                        "required_return": _required_return_ref("H"),
                        "growth": "assumption:long_term_growth",
                        "current_price": price_cny_ref,
                    },
                    market="H",
                ),
            )
        )
        return planned, _h_model_range(
            "gordon_reverse",
            {
                level: scenarios[f"fair_value_{level}"]
                for level in ("low", "mid", "high")
            },
            key_prefix="fair_value",
        )
    if primary_model_id == "pev_sensitivity":
        if ev_per_share is None:
            return planned, None
        raw_multiples = {
            level: _optional_assumption(assumptions, f"pev_h_{level}")
            for level in ("low", "mid", "high")
        }
        if any(value is None for value in raw_multiples.values()):
            return planned, None
        multiples = {
            level: float(value)
            for level, value in raw_multiples.items()
            if value is not None
        }
        planned.append(
            PlannedModel(
                definition=get_model("pev_sensitivity"),
                inputs=ModelInputs(
                    values={
                        "ev_per_share": float(ev_per_share["value"]),
                        **{
                            f"pev_{level}": value
                            for level, value in multiples.items()
                        },
                    },
                    refs={
                        "ev_per_share": str(ev_per_share["fact_id"]),
                        **{
                            f"pev_{level}": f"assumption:pev_h_{level}"
                            for level in multiples
                        },
                    },
                    market="H",
                ),
            )
        )
        return planned, _h_model_range(
            "pev_sensitivity",
            {
                level: float(ev_per_share["value"]) * value
                for level, value in multiples.items()
            },
        )
    if primary_model_id == "normalized_earnings_pe":
        if normalized_eps is None:
            return planned, None
        raw_multiples = {
            level: _optional_assumption(assumptions, f"fair_pe_h_{level}")
            for level in ("low", "mid", "high")
        }
        if any(value is None for value in raw_multiples.values()):
            return planned, None
        multiples = {
            level: float(value)
            for level, value in raw_multiples.items()
            if value is not None
        }
        planned.append(
            PlannedModel(
                definition=get_model("normalized_earnings_pe"),
                inputs=ModelInputs(
                    values={
                        "normalized_eps": float(normalized_eps["value"]),
                        **{
                            f"fair_pe_{level}": value
                            for level, value in multiples.items()
                        },
                    },
                    refs={
                        "normalized_eps": str(normalized_eps["fact_id"]),
                        **{
                            f"fair_pe_{level}": f"assumption:fair_pe_h_{level}"
                            for level in multiples
                        },
                    },
                    market="H",
                ),
            )
        )
        return planned, _h_model_range(
            "normalized_earnings_pe",
            {
                level: float(normalized_eps["value"]) * value
                for level, value in multiples.items()
            },
        )
    if primary_model_id == "growth_scenario":
        revenue = _first_fact(facts, ("revenue_ttm",))
        equity = _first_fact(facts, ("equity_parent",))
        if (
            revenue is None
            or equity is None
            or bps is None
            or float(equity["value"]) <= 0
            or float(bps["value"]) <= 0
        ):
            return planned, None
        raw_multiples = {
            level: _optional_assumption(assumptions, f"fair_ps_h_{level}")
            for level in ("low", "mid", "high")
        }
        if any(value is None for value in raw_multiples.values()):
            return planned, None
        multiples = {
            level: float(value)
            for level, value in raw_multiples.items()
            if value is not None
        }
        sales_per_share = float(revenue["value"]) / (
            float(equity["value"]) / float(bps["value"])
        )
        planned.append(
            PlannedModel(
                definition=get_model("growth_scenario"),
                inputs=ModelInputs(
                    values={
                        "revenue": float(revenue["value"]),
                        "equity_parent": float(equity["value"]),
                        "book_value_per_share": float(bps["value"]),
                        **{
                            f"fair_ps_{level}": value
                            for level, value in multiples.items()
                        },
                    },
                    refs={
                        "revenue": str(revenue["fact_id"]),
                        "equity_parent": str(equity["fact_id"]),
                        "book_value_per_share": str(bps["fact_id"]),
                        **{
                            f"fair_ps_{level}": f"assumption:fair_ps_h_{level}"
                            for level in multiples
                        },
                    },
                    market="H",
                ),
            )
        )
        return planned, _h_model_range(
            "growth_scenario",
            {
                level: sales_per_share * value
                for level, value in multiples.items()
            },
        )
    if primary_model_id == "distress_recovery":
        if bps is None:
            return planned, None
        probabilities = {
            level: _optional_assumption(
                assumptions,
                f"survival_probability_{level}",
            )
            for level in ("low", "mid", "high")
        }
        going_concern_pb = _optional_assumption(
            assumptions,
            "going_concern_pb",
        )
        liquidation_recovery = _optional_assumption(
            assumptions,
            "liquidation_recovery_pct",
        )
        discount = _optional_assumption(
            assumptions,
            "distress_discount_h",
        )
        if (
            any(value is None for value in probabilities.values())
            or going_concern_pb is None
            or liquidation_recovery is None
            or discount is None
        ):
            return planned, None
        typed_probabilities = {
            level: float(value)
            for level, value in probabilities.items()
            if value is not None
        }
        discount_ratio = float(discount) / 100
        planned.append(
            PlannedModel(
                definition=get_model("distress_recovery"),
                inputs=ModelInputs(
                    values={
                        "book_value_per_share": float(bps["value"]),
                        "going_concern_pb": float(going_concern_pb),
                        "liquidation_recovery_pct": float(
                            liquidation_recovery
                        ),
                        "market_discount": discount_ratio,
                        **{
                            f"survival_probability_{level}": value
                            for level, value in typed_probabilities.items()
                        },
                    },
                    refs={
                        "book_value_per_share": str(bps["fact_id"]),
                        "going_concern_pb": "assumption:going_concern_pb",
                        "liquidation_recovery_pct": (
                            "assumption:liquidation_recovery_pct"
                        ),
                        "market_discount": "assumption:distress_discount_h",
                        **{
                            f"survival_probability_{level}": (
                                f"assumption:survival_probability_{level}"
                            )
                            for level in typed_probabilities
                        },
                    },
                    market="H",
                ),
            )
        )
        return planned, _h_model_range(
            "distress_recovery",
            {
                level: max(
                    0.0,
                    float(bps["value"])
                    * (
                        probability * float(going_concern_pb)
                        + (1 - probability) * float(liquidation_recovery)
                    )
                    * (1 - discount_ratio),
                )
                for level, probability in typed_probabilities.items()
            },
        )
    growth_pct = _assumption(
        assumptions,
        "growth_pct",
        [],
        "peg",
    )
    target_peg_h = _optional_assumption(assumptions, "target_peg_h")
    if (
        price_cny is not None
        and eps is not None
        and growth_pct is not None
        and target_peg_h is not None
    ):
        planned.append(
            PlannedModel(
                definition=get_model("peg"),
                inputs=ModelInputs(
                    values={
                        "eps": float(eps["value"]),
                        "growth_pct": growth_pct,
                        "target_peg": target_peg_h,
                        "current_price": price_cny,
                    },
                    refs={
                        "eps": str(eps["fact_id"]),
                        "growth_pct": "assumption:growth_pct",
                        "target_peg": "assumption:target_peg_h",
                        "current_price": price_cny_ref,
                    },
                    market="H",
                ),
            )
        )
        fair_h = float(eps["value"]) * growth_pct * target_peg_h
        return planned, _h_model_range(
            "peg",
            {
                "low": fair_h * 0.8,
                "mid": fair_h,
                "high": fair_h * 1.2,
            },
        )
    return planned, None


def _h_model_range(
    model_id: str,
    values: dict[str, float],
    *,
    key_prefix: str = "fair_price",
) -> tuple[dict[str, str], dict[str, float]]:
    return (
        {
            f"fair_price_{level}": (
                f"model:{model_id}@H.outputs.{key_prefix}_{level}"
            )
            for level in ("low", "mid", "high")
        },
        {
            f"fair_price_{level}": values[level]
            for level in ("low", "mid", "high")
        },
    )


def _build_pb_roe(
    *,
    packet: dict[str, Any],
    facts: dict[str, dict[str, Any]],
    assumptions: dict[str, dict[str, Any]],
    current_price: dict[str, Any] | None,
) -> tuple[ModelInputs, list[dict[str, str]]]:
    del current_price
    errors: list[dict[str, str]] = []
    roe, roe_ttm, use_ttm_cap = _pb_roe_facts(packet, facts)
    bps = _first_fact(facts, ("book_value_per_share",))
    growth = _assumption(assumptions, "long_term_growth", errors, "pb_roe")
    analysis_market = _analysis_market(packet)
    required = _required_return_for_market(assumptions, analysis_market)
    if roe is None or roe_ttm is None:
        errors.append(
            _error("pb_roe", "roe", "missing ROE fact in packet")
        )
    if bps is None:
        errors.append(
            _error(
                "pb_roe",
                "book_value_per_share",
                "missing book value per share fact in packet",
            )
        )
    values = {
        "roe": roe["value"] if roe is not None else None,
        "roe_ttm": roe_ttm["value"] if roe_ttm is not None else None,
        "growth": growth,
        "required_return": required,
        "book_value_per_share": bps["value"] if bps is not None else None,
    }
    refs = {
        "roe": roe["fact_id"] if roe is not None else "",
        "roe_ttm": roe_ttm["fact_id"] if roe_ttm is not None else "",
        "growth": "assumption:long_term_growth",
        "required_return": _required_return_ref(analysis_market),
        "book_value_per_share": bps["fact_id"] if bps is not None else "",
    }
    return (
        _inputs(
            values,
            refs,
            errors,
            "pb_roe",
            parameters={"use_ttm_cap": 1.0 if use_ttm_cap else 0.0},
        ),
        errors,
    )


def _build_pev(
    *,
    packet: dict[str, Any],
    facts: dict[str, dict[str, Any]],
    assumptions: dict[str, dict[str, Any]],
    current_price: dict[str, Any] | None,
) -> tuple[ModelInputs, list[dict[str, str]]]:
    del packet, current_price
    errors: list[dict[str, str]] = []
    evps = _first_fact(facts, ("ev_per_share",))
    if evps is None:
        errors.append(
            _error(
                "pev_sensitivity",
                "ev_per_share",
                "missing EV per share fact in packet",
            )
        )
    multiples = {
        key: _assumption(assumptions, key, errors, "pev_sensitivity")
        for key in ("pev_low", "pev_mid", "pev_high")
    }
    values = {
        "ev_per_share": evps["value"] if evps is not None else None,
        **multiples,
    }
    refs = {
        "ev_per_share": evps["fact_id"] if evps is not None else "",
        **{
            key: f"assumption:{key}"
            for key in multiples
        },
    }
    return _inputs(values, refs, errors, "pev_sensitivity"), errors


def _build_normalized_pe(
    *,
    packet: dict[str, Any],
    facts: dict[str, dict[str, Any]],
    assumptions: dict[str, dict[str, Any]],
    current_price: dict[str, Any] | None,
) -> tuple[ModelInputs, list[dict[str, str]]]:
    del packet, current_price
    errors: list[dict[str, str]] = []
    eps = _first_fact(facts, ("normalized_eps_cycle",))
    if eps is None:
        errors.append(
            _error(
                "normalized_earnings_pe",
                "normalized_eps",
                "missing normalized_eps_cycle fact",
            )
        )
    multiples = {
        key: _assumption(
            assumptions,
            key,
            errors,
            "normalized_earnings_pe",
        )
        for key in ("fair_pe_low", "fair_pe_mid", "fair_pe_high")
    }
    values = {
        "normalized_eps": eps["value"] if eps is not None else None,
        **multiples,
    }
    refs = {
        "normalized_eps": eps["fact_id"] if eps is not None else "",
        **{
            key: f"assumption:{key}"
            for key in multiples
        },
    }
    return _inputs(
        values,
        refs,
        errors,
        "normalized_earnings_pe",
    ), errors


def _build_growth_scenario(
    *,
    packet: dict[str, Any],
    facts: dict[str, dict[str, Any]],
    assumptions: dict[str, dict[str, Any]],
    current_price: dict[str, Any] | None,
) -> tuple[ModelInputs, list[dict[str, str]]]:
    del packet, current_price
    errors: list[dict[str, str]] = []
    revenue = _first_fact(facts, ("revenue_ttm",))
    equity = _first_fact(facts, ("equity_parent",))
    bps = _first_fact(facts, ("book_value_per_share",))
    for label, fact in (
        ("revenue", revenue),
        ("equity_parent", equity),
        ("book_value_per_share", bps),
    ):
        if fact is None:
            errors.append(
                _error(
                    "growth_scenario",
                    label,
                    f"missing {label} fact",
                )
            )
    multiples = {
        level: _assumption(
            assumptions,
            f"fair_ps_{level}",
            errors,
            "growth_scenario",
        )
        for level in ("low", "mid", "high")
    }
    values = {
        "revenue": revenue["value"] if revenue is not None else None,
        "equity_parent": equity["value"] if equity is not None else None,
        "book_value_per_share": bps["value"] if bps is not None else None,
        **{
            f"fair_ps_{level}": value
            for level, value in multiples.items()
        },
    }
    refs = {
        "revenue": revenue["fact_id"] if revenue is not None else "",
        "equity_parent": equity["fact_id"] if equity is not None else "",
        "book_value_per_share": bps["fact_id"] if bps is not None else "",
        **{
            f"fair_ps_{level}": f"assumption:fair_ps_{level}"
            for level in multiples
        },
    }
    return _inputs(values, refs, errors, "growth_scenario"), errors


def _build_distress_recovery(
    *,
    packet: dict[str, Any],
    facts: dict[str, dict[str, Any]],
    assumptions: dict[str, dict[str, Any]],
    current_price: dict[str, Any] | None,
) -> tuple[ModelInputs, list[dict[str, str]]]:
    del current_price
    errors: list[dict[str, str]] = []
    bps = _first_fact(facts, ("book_value_per_share",))
    if bps is None:
        errors.append(
            _error(
                "distress_recovery",
                "book_value_per_share",
                "missing book_value_per_share fact",
            )
        )
    probabilities = {
        level: _assumption(
            assumptions,
            f"survival_probability_{level}",
            errors,
            "distress_recovery",
        )
        for level in ("low", "mid", "high")
    }
    going_concern_pb = _assumption(
        assumptions,
        "going_concern_pb",
        errors,
        "distress_recovery",
    )
    liquidation_recovery = _assumption(
        assumptions,
        "liquidation_recovery_pct",
        errors,
        "distress_recovery",
    )
    analysis_market = _analysis_market(packet)
    if analysis_market == "H":
        market_discount = _assumption(
            assumptions,
            "distress_discount_h",
            errors,
            "distress_recovery",
        )
        discount_value = (
            market_discount / 100 if market_discount is not None else None
        )
        discount_ref = "assumption:distress_discount_h"
    else:
        discount_value = 0.0
        discount_ref = "parameter:market_discount"
    values = {
        "book_value_per_share": bps["value"] if bps is not None else None,
        "going_concern_pb": going_concern_pb,
        "liquidation_recovery_pct": liquidation_recovery,
        "market_discount": discount_value,
        **{
            f"survival_probability_{level}": value
            for level, value in probabilities.items()
        },
    }
    refs = {
        "book_value_per_share": bps["fact_id"] if bps is not None else "",
        "going_concern_pb": "assumption:going_concern_pb",
        "liquidation_recovery_pct": "assumption:liquidation_recovery_pct",
        "market_discount": discount_ref,
        **{
            f"survival_probability_{level}": (
                f"assumption:survival_probability_{level}"
            )
            for level in probabilities
        },
    }
    return (
        _inputs(values, refs, errors, "distress_recovery"),
        errors,
    )


def _build_gordon(
    *,
    packet: dict[str, Any],
    facts: dict[str, dict[str, Any]],
    assumptions: dict[str, dict[str, Any]],
    current_price: dict[str, Any] | None,
) -> tuple[ModelInputs, list[dict[str, str]]]:
    errors: list[dict[str, str]] = []
    dividend = _first_fact(
        facts,
        (
            "dividend_per_share_cash",
            "dividend.cash_per_share_ttm",
            "dividend.cash_per_share_pretax",
        ),
    )
    if dividend is None:
        errors.append(
            _error(
                "gordon_reverse",
                "dividend_current",
                "missing current dividend per share fact",
            )
        )
    if current_price is None:
        errors.append(
            _error("gordon_reverse", "current_price", "missing current price fact")
        )
    analysis_market = _analysis_market(packet)
    required = _required_return_for_market(assumptions, analysis_market)
    growth = _assumption(
        assumptions,
        "long_term_growth",
        errors,
        "gordon_reverse",
    )
    market_tax_rate = (
        INDIVIDUAL_DIVIDEND_TAX_RATE_H
        if analysis_market == "H"
        else INDIVIDUAL_DIVIDEND_TAX_RATE_A
    )
    values = {
        "dividend_current": dividend["value"] if dividend is not None else None,
        "dividend_tax_rate": market_tax_rate / 100,
        "required_return": required / 100 if required is not None else None,
        "growth": growth / 100 if growth is not None else None,
        "current_price": (
            current_price["value"] if current_price is not None else None
        ),
    }
    refs = {
        "dividend_current": dividend["fact_id"] if dividend is not None else "",
        "dividend_tax_rate": (
            "assumption:dividend_tax_rate_h"
            if analysis_market == "H"
            else "parameter:a_share_dividend_tax_rate"
        ),
        "required_return": _required_return_ref(analysis_market),
        "growth": "assumption:long_term_growth",
        "current_price": (
            current_price["fact_id"] if current_price is not None else ""
        ),
    }
    return _inputs(values, refs, errors, "gordon_reverse"), errors


def _build_peg(
    *,
    packet: dict[str, Any],
    facts: dict[str, dict[str, Any]],
    assumptions: dict[str, dict[str, Any]],
    current_price: dict[str, Any] | None,
) -> tuple[ModelInputs, list[dict[str, str]]]:
    errors: list[dict[str, str]] = []
    eps = _forward_peg_eps(packet, facts)
    if eps is None:
        errors.append(
            _error("peg", "eps", "missing forward consensus EPS fact")
        )
    if current_price is None:
        errors.append(
            _error("peg", "current_price", "missing current price fact")
        )
    growth = _assumption(assumptions, "growth_pct", errors, "peg")
    target_peg = _assumption(assumptions, "target_peg", errors, "peg")
    values = {
        "eps": eps["value"] if eps is not None else None,
        "growth_pct": growth,
        "target_peg": target_peg,
        "current_price": (
            current_price["value"] if current_price is not None else None
        ),
    }
    refs = {
        "eps": eps["fact_id"] if eps is not None else "",
        "growth_pct": "assumption:growth_pct",
        "target_peg": "assumption:target_peg",
        "current_price": (
            current_price["fact_id"] if current_price is not None else ""
        ),
    }
    return _inputs(values, refs, errors, "peg"), errors


def _forward_peg_eps(
    packet: dict[str, Any],
    facts: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    try:
        analysis_date = date.fromisoformat(str(packet["analysis_date"]))
    except (KeyError, ValueError):
        return None
    candidates: list[tuple[date, dict[str, Any]]] = []
    for code, fact in facts.items():
        if not code.startswith("consensus.eps_forecast_"):
            continue
        value = fact.get("value")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        try:
            period_end = date.fromisoformat(str(fact.get("period_end")))
        except ValueError:
            continue
        if period_end >= analysis_date:
            candidates.append((period_end, fact))
    if not candidates:
        return None
    return min(candidates, key=lambda item: item[0])[1]


def _latest_facts(packet: dict[str, Any]) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for fact in packet.get("facts", []):
        code = str(fact["metric_code"])
        current = latest.get(code)
        if current is None or _fact_freshness(fact) > _fact_freshness(current):
            latest[code] = fact
    return latest


def _latest_fact_for_period_types(
    packet: dict[str, Any],
    metric_code: str,
    period_types: tuple[str, ...],
) -> dict[str, Any] | None:
    candidates = [
        fact
        for fact in packet.get("facts", [])
        if str(fact.get("metric_code") or "") == metric_code
        and str(fact.get("period_type") or "") in period_types
        and isinstance(fact.get("value"), (int, float))
    ]
    if not candidates:
        return None
    return max(
        candidates,
        key=lambda fact: (
            str(fact.get("period_end") or ""),
            str(fact.get("available_at") or ""),
            _reference_number(fact.get("fact_id")),
        ),
    )


def _pb_roe_facts(
    packet: dict[str, Any],
    facts: dict[str, dict[str, Any]],
) -> tuple[
    dict[str, Any] | None,
    dict[str, Any] | None,
    bool,
]:
    normalized_roe = _newest_fact(facts, ("normalized_roe_3y",))
    ttm_roe = _newest_fact(facts, ("roe_ttm",))
    selected = normalized_roe or ttm_roe or _newest_fact(
        facts,
        ("roe_weighted_ytd", "roe_weighted"),
    )
    selected_ttm = ttm_roe or selected
    instrument = packet.get("instrument")
    instrument = instrument if isinstance(instrument, dict) else {}
    candidate_path = (
        packet.get("path_candidates") or [{}]
    )[0].get("path")
    profile = str(
        instrument.get("profile") or ""
    ) or classify_asset_profile(
        path=str(instrument.get("path") or candidate_path or ""),
        industry=str(instrument.get("industry") or ""),
        name=str(instrument.get("name") or ""),
    )
    use_ttm_cap = (
        profile in {"bank", "stable"}
        and normalized_roe is not None
        and ttm_roe is not None
        and float(ttm_roe["value"]) > 0
        and float(normalized_roe["value"]) > float(ttm_roe["value"])
    )
    return selected, selected_ttm, use_ttm_cap


def _fact_freshness(fact: dict[str, Any]) -> tuple[str, int, int]:
    return (
        str(fact.get("period_end") or ""),
        _reference_number(fact.get("source_attempt_id")),
        _reference_number(fact.get("fact_id")),
    )


def _reference_number(value: object) -> int:
    reference = str(value or "")
    raw = reference.rsplit(":", 1)[-1]
    try:
        return int(raw)
    except ValueError:
        return 0


def _first_fact(
    facts: dict[str, dict[str, Any]],
    codes: tuple[str, ...],
) -> dict[str, Any] | None:
    for code in codes:
        fact = facts.get(code)
        if fact is not None and isinstance(fact.get("value"), (int, float)):
            return fact
    for code in codes:
        for fact in facts.values():
            if str(fact["metric_code"]).startswith(code) and isinstance(
                fact.get("value"),
                (int, float),
            ):
                return fact
    return None


def _newest_fact(
    facts: dict[str, dict[str, Any]],
    codes: tuple[str, ...],
) -> dict[str, Any] | None:
    candidates: list[tuple[int, dict[str, Any]]] = []
    for priority, code in enumerate(codes):
        fact = facts.get(code)
        if fact is not None and isinstance(fact.get("value"), (int, float)):
            candidates.append((priority, fact))
    if not candidates:
        return None
    return max(
        candidates,
        key=lambda item: (
            str(item[1].get("period_end") or ""),
            str(item[1].get("available_at") or ""),
            -item[0],
        ),
    )[1]


def _assumption(
    assumptions: dict[str, dict[str, Any]],
    key: str,
    errors: list[dict[str, str]],
    model_id: str,
) -> float | None:
    item = assumptions.get(key)
    if item is None:
        errors.append(
            _error(
                model_id,
                key,
                f"missing judgment assumption: {key}",
            )
        )
        return None
    value = item.get("value")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        errors.append(
            _error(model_id, key, f"assumption is not numeric: {key}")
        )
        return None
    return float(value)


def _optional_assumption(
    assumptions: dict[str, dict[str, Any]],
    key: str,
) -> float | None:
    item = assumptions.get(key)
    if item is None:
        return None
    value = item.get("value")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _required_return_for_market(
    assumptions: dict[str, dict[str, Any]],
    market: str,
) -> float:
    direct = assumptions.get(
        "required_return_h"
        if market == "H"
        else "required_return_a"
    )
    if direct is not None:
        return float(direct["value"])
    return_a = _required_return_a(assumptions)
    if market == "H":
        premium = assumptions.get("h_share_premium")
        return return_a + (
            float(premium["value"])
            if premium is not None
            else CONSERVATIVE_H_SHARE_PREMIUM
        )
    return return_a


def _analysis_market(packet: dict[str, Any]) -> str:
    codes = packet.get("codes")
    if not isinstance(codes, dict):
        return "A"
    for market in ("A", "H", "CN", "US"):
        if market in codes:
            return market
    return "A"


def _analysis_current_price(
    facts: dict[str, dict[str, Any]],
    *,
    market: str,
    convert_h_price: bool,
) -> tuple[dict[str, Any] | None, PlannedModel | None]:
    price = _first_fact(facts, (f"quote.price_{market.lower()}",))
    if price is None or market != "H" or not convert_h_price:
        return price, None
    fx = _first_fact(facts, ("macro.hkd_cny",))
    if fx is None:
        return None, None
    fx_value = float(fx["value"])
    local_price = float(price["value"])
    conversion = PlannedModel(
        definition=get_model("local_currency_to_cny"),
        inputs=ModelInputs(
            values={
                "value_local": local_price,
                "fx_to_cny": fx_value,
            },
            refs={
                "value_local": str(price["fact_id"]),
                "fx_to_cny": str(fx["fact_id"]),
            },
        ),
    )
    converted = {
        **price,
        "value": local_price * fx_value,
        "fact_id": "model:local_currency_to_cny.outputs.value_cny",
    }
    return converted, conversion


def _required_return_a(
    assumptions: dict[str, dict[str, Any]],
) -> float:
    direct = assumptions.get("required_return_a")
    if direct is not None:
        return float(direct["value"])
    return CONSERVATIVE_REQUIRED_RETURN_A


def _required_return_ref(market: str) -> str:
    return (
        "assumption:required_return_h"
        if market == "H"
        else "assumption:required_return_a"
    )


def _assumption_or_fact(
    assumptions: dict[str, dict[str, Any]],
    facts: dict[str, dict[str, Any]],
    key: str,
    fallback_codes: tuple[str, ...],
    errors: list[dict[str, str]],
    model_id: str,
) -> float:
    assumption = _assumption(assumptions, key, [], model_id)
    if assumption is not None:
        return assumption
    if not any(error["model_id"] == model_id and error["field"] == key for error in errors):
        for code in fallback_codes:
            fact = facts.get(code)
            if fact is not None and isinstance(fact.get("value"), (int, float)):
                return float(fact["value"])
        errors.append(
            _error(
                model_id,
                key,
                f"missing judgment assumption: {key}",
            )
        )
    return 0.0


def _fact_ref_for_any(
    facts: dict[str, dict[str, Any]],
    codes: tuple[str, ...],
) -> str:
    for code in codes:
        fact = facts.get(code)
        if fact is not None:
            return str(fact["fact_id"])
    return ""


def _inputs(
    values: dict[str, Any],
    refs: dict[str, str],
    errors: list[dict[str, str]],
    model_id: str,
    *,
    parameters: dict[str, Any] | None = None,
) -> ModelInputs:
    missing = [
        key
        for key, value in values.items()
        if value is None or not refs.get(key)
    ]
    for key in missing:
        if not any(
            error["model_id"] == model_id and error["field"] == key
            for error in errors
        ):
            errors.append(_error(model_id, key, f"missing input: {key}"))
    return ModelInputs(
        values={
            key: value
            for key, value in values.items()
            if value is not None
        },
        refs={
            key: ref
            for key, ref in refs.items()
            if ref
        },
        parameters=dict(parameters or {}),
    )


def _error(model_id: str, field: str, message: str) -> dict[str, str]:
    return {
        "model_id": model_id,
        "field": field,
        "message": message,
    }


_BUILDERS = {
    "pb_roe": _build_pb_roe,
    "pev_sensitivity": _build_pev,
    "normalized_earnings_pe": _build_normalized_pe,
    "growth_scenario": _build_growth_scenario,
    "distress_recovery": _build_distress_recovery,
    "gordon_reverse": _build_gordon,
    "peg": _build_peg,
}
