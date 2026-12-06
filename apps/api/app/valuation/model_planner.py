from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.valuation.contracts import ModelDefinition, ModelInputs
from app.valuation.registry import get_model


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


CONSERVATIVE_REQUIRED_RETURN_A = 11.5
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
    current_price = _first_fact(
        facts,
        ("quote.price_cn", "quote.price_a", "quote.price_h", "quote.price_us"),
    )
    errors: list[dict[str, str]] = []
    planned: list[PlannedModel] = []
    for selection in judgment.get("model_selection", []):
        model_id = str(selection["model_id"])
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
    return planned


def plan_shadow_card_models(
    packet: dict[str, Any],
    judgment: dict[str, Any],
    analysis_results: list[dict[str, Any]],
) -> list[PlannedModel]:
    facts = _latest_facts(packet)
    assumptions = {
        str(item["key"]): item
        for item in judgment.get("assumptions", [])
    }
    current_price = _first_fact(
        facts,
        ("quote.price_cn", "quote.price_a", "quote.price_h", "quote.price_us"),
    )
    errors: list[dict[str, str]] = []
    planned: list[PlannedModel] = []
    range_result = next(
        (
            result
            for result in analysis_results
            if {
                "fair_price_low",
                "fair_price_mid",
                "fair_price_high",
            }.issubset(result.get("outputs", {}))
        ),
        None,
    )
    if range_result is None:
        fair_result = next(
            (
                result
                for result in analysis_results
                if isinstance(
                    result.get("outputs", {}).get("fair_price"),
                    (int, float),
                )
                or isinstance(
                    result.get("outputs", {}).get("fair_value"),
                    (int, float),
                )
            ),
            None,
        )
        if fair_result is None:
            errors.append(
                _error(
                    "fair_value_range",
                    "fair_value",
                    "selected analysis models produced no fair value",
                )
            )
            raise ModelPlanningError(errors)
        fair_value = fair_result["outputs"].get(
            "fair_price",
            fair_result["outputs"].get("fair_value"),
        )
        fair_ref = (
            f"model:{fair_result['model_id']}.outputs."
            + (
                "fair_price"
                if "fair_price" in fair_result["outputs"]
                else "fair_value"
            )
        )
        range_definition = get_model("fair_value_range")
        planned.append(
            PlannedModel(
                definition=range_definition,
                inputs=ModelInputs(
                    values={"fair_value": fair_value},
                    refs={"fair_value": fair_ref},
                ),
            )
        )
        range_refs = {
            key: f"model:fair_value_range.outputs.{key}"
            for key in (
                "fair_price_low",
                "fair_price_mid",
                "fair_price_high",
            )
        }
        range_values = {
            "fair_price_low": float(fair_value) * 0.85,
            "fair_price_mid": float(fair_value),
            "fair_price_high": float(fair_value) * 1.15,
        }
        range_id = "fair_value_range"
    else:
        range_id = str(range_result["model_id"])
        range_refs = {
            key: f"model:{range_id}.outputs.{key}"
            for key in (
                "fair_price_low",
                "fair_price_mid",
                "fair_price_high",
            )
        }
        range_values = {
            key: float(range_result["outputs"][key])
            for key in range_refs
        }
    if current_price is None:
        errors.append(
            _error("safety_margin", "current_price", "missing current price")
        )
    else:
        planned.append(
            PlannedModel(
                definition=get_model("safety_margin"),
                inputs=ModelInputs(
                    values={
                        "fair_value": range_values["fair_price_mid"],
                        "current_price": float(current_price["value"]),
                    },
                    refs={
                        "fair_value": range_refs["fair_price_mid"],
                        "current_price": str(current_price["fact_id"]),
                    },
                ),
            )
        )
    pretax_dividend = _first_fact(facts, ("dividend.yield_reported",))
    after_tax_dividend = _first_fact(
        facts,
        ("dividend.yield_after_tax",),
    )
    dividend_tax_rate = _assumption(
        assumptions,
        "dividend_tax_rate",
        [],
        "after_tax_dividend_yield",
    )
    if (
        after_tax_dividend is None
        and pretax_dividend is not None
        and dividend_tax_rate is not None
    ):
        planned.append(
            PlannedModel(
                definition=get_model("after_tax_dividend_yield"),
                inputs=ModelInputs(
                    values={
                        "yield_pretax": float(pretax_dividend["value"]),
                        "tax_rate": dividend_tax_rate / 100,
                    },
                    refs={
                        "yield_pretax": str(pretax_dividend["fact_id"]),
                        "tax_rate": "assumption:dividend_tax_rate",
                    },
                ),
            )
        )
    expected_values = {
        "dividend": _assumption_or_fact(
            assumptions,
            facts,
            "expected_dividend",
            ("dividend.yield_after_tax", "dividend.yield_reported"),
            errors,
            "expected_return_total",
        ),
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
            "expected_valuation",
            (),
            errors,
            "expected_return_total",
        ),
    }
    expected_refs = {
        "dividend": (
            "assumption:expected_dividend"
            if "expected_dividend" in assumptions
            else _fact_ref_for_any(
                facts,
                ("dividend.yield_after_tax", "dividend.yield_reported"),
            )
        ),
        "growth": "assumption:expected_growth",
        "fx": "assumption:expected_fx",
        "valuation": "assumption:expected_valuation",
    }
    if not errors:
        planned.append(
            PlannedModel(
                definition=get_model("expected_return_total"),
                inputs=ModelInputs(
                    values=expected_values,
                    refs=expected_refs,
                ),
            )
        )
    planned.append(
        PlannedModel(
            definition=get_model("position_tranches"),
            inputs=ModelInputs(values={}),
        )
    )
    planned.append(
        PlannedModel(
            definition=get_model("position_price_ladder"),
            inputs=ModelInputs(
                values={
                    "current_price": (
                        float(current_price["value"])
                        if current_price is not None
                        else 0.0
                    ),
                    "fair_low": range_values["fair_price_low"],
                },
                refs={
                    "current_price": (
                        str(current_price["fact_id"])
                        if current_price is not None
                        else ""
                    ),
                    "fair_low": range_refs["fair_price_low"],
                },
            ),
        )
    )
    stress_price = _assumption(
        assumptions,
        "stress_price",
        errors,
        "maximum_drawdown",
    )
    if current_price is not None:
        planned.append(
            PlannedModel(
                definition=get_model("maximum_drawdown"),
                inputs=ModelInputs(
                    values={
                        "stress_value": (
                            stress_price if stress_price is not None else 0.0
                        ),
                        "current_price": float(current_price["value"]),
                    },
                    refs={
                        "stress_value": "assumption:stress_price",
                        "current_price": str(current_price["fact_id"]),
                    },
                ),
            )
        )
    if errors:
        raise ModelPlanningError(errors)
    return planned


def plan_market_card_models(
    packet: dict[str, Any],
    judgment: dict[str, Any],
    analysis_results: list[dict[str, Any]],
) -> list[PlannedModel]:
    facts = _latest_facts(packet)
    assumptions = {
        str(item["key"]): item
        for item in judgment.get("assumptions", [])
    }
    errors: list[dict[str, str]] = []
    planned: list[PlannedModel] = []
    range_result = next(
        (
            result
            for result in analysis_results
            if result.get("market") is None
            and {
                "fair_price_low",
                "fair_price_mid",
                "fair_price_high",
            }.issubset(result.get("outputs", {}))
        ),
        None,
    )
    if range_result is None:
        fair_result = next(
            (
                result
                for result in analysis_results
                if result.get("market") is None
                and (
                    isinstance(
                        result.get("outputs", {}).get("fair_price"),
                        (int, float),
                    )
                    or isinstance(
                        result.get("outputs", {}).get("fair_value"),
                        (int, float),
                    )
                )
            ),
            None,
        )
        if fair_result is None:
            raise ModelPlanningError(
                [
                    _error(
                        "fair_value_range",
                        "fair_value",
                        "selected analysis models produced no fair value",
                    )
                ]
            )
        output_key = (
            "fair_price"
            if "fair_price" in fair_result["outputs"]
            else "fair_value"
        )
        fair_value = float(fair_result["outputs"][output_key])
        fair_ref = f"model:{fair_result['model_id']}.outputs.{output_key}"
        planned.append(
            PlannedModel(
                definition=get_model("fair_value_range"),
                inputs=ModelInputs(
                    values={"fair_value": fair_value},
                    refs={"fair_value": fair_ref},
                ),
            )
        )
        range_id = "fair_value_range"
        range_refs = {
            key: f"model:{range_id}.outputs.{key}"
            for key in (
                "fair_price_low",
                "fair_price_mid",
                "fair_price_high",
            )
        }
        range_values = {
            "fair_price_low": fair_value * 0.85,
            "fair_price_mid": fair_value,
            "fair_price_high": fair_value * 1.15,
        }
    else:
        range_id = str(range_result["model_id"])
        range_refs = {
            key: f"model:{range_id}.outputs.{key}"
            for key in (
                "fair_price_low",
                "fair_price_mid",
                "fair_price_high",
            )
        }
        range_values = {
            key: float(range_result["outputs"][key])
            for key in range_refs
        }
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
    dividend = _first_fact(
        facts,
        (
            "dividend.cash_per_share_ttm",
            "dividend.cash_per_share_pretax",
        ),
    )
    a_tax_item = assumptions.get("dividend_tax_rate_a")
    a_tax_rate = (
        float(a_tax_item["value"])
        if a_tax_item is not None
        else 0.0
    )
    h_tax_item = (
        assumptions.get("dividend_tax_rate_h")
        or assumptions.get("dividend_tax_rate")
    )
    h_tax_rate = (
        float(h_tax_item["value"])
        if h_tax_item is not None
        else None
    )
    if "H" in packet["codes"] and h_tax_rate is None:
        errors.append(
            _error(
                "market_valuation_metrics",
                "dividend_tax_rate_h",
                "missing H-share dividend tax assumption",
            )
        )
    roe = _newest_fact(
        facts,
        ("roe_ttm",),
    ) or _newest_fact(facts, ("roe_weighted_ytd", "roe_weighted"))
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
    if (
        "H" in packet["codes"]
        and roe is not None
        and bps is not None
        and growth is not None
    ):
        required_h = _required_return_for_market(assumptions, "H")
        fair_h = _financial_fair_value(
            roe=float(roe["value"]),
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
                        "growth": growth,
                        "required_return": required_h,
                        "book_value_per_share": float(bps["value"]),
                    },
                    refs={
                        "roe": str(roe["fact_id"]),
                        "growth": "assumption:long_term_growth",
                        "required_return": _required_return_ref("H"),
                        "book_value_per_share": str(bps["fact_id"]),
                    },
                    market="H",
                ),
            )
        )
        planned.append(
            PlannedModel(
                definition=get_model("fair_value_range"),
                inputs=ModelInputs(
                    values={"fair_value": fair_h},
                    refs={
                        "fair_value": (
                            "model:pb_roe@H.outputs.fair_price"
                        )
                    },
                    market="H",
                ),
            )
        )
        h_refs = {
            key: f"model:fair_value_range@H.outputs.{key}"
            for key in (
                "fair_price_low",
                "fair_price_mid",
                "fair_price_high",
            )
        }
        h_values = {
            "fair_price_low": fair_h * 0.85,
            "fair_price_mid": fair_h,
            "fair_price_high": fair_h * 1.15,
        }
        market_ranges["H"] = (h_refs, h_values)
    for label, fact in (
        ("book_value_per_share", bps),
        ("eps", eps),
        ("dividend_per_share", dividend),
    ):
        if fact is None:
            errors.append(
                _error(
                    "market_valuation_metrics",
                    label,
                    f"missing {label} fact",
                )
            )
    if roe is None:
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
        if bps is None or eps is None or dividend is None:
            continue
        market_tax_rate = (
            h_tax_rate if market == "H" else a_tax_rate
        )
        if market_tax_rate is None:
            continue
        market_tax_ref = (
            "assumption:dividend_tax_rate_h"
            if market == "H" and "dividend_tax_rate_h" in assumptions
            else "assumption:dividend_tax_rate"
            if market == "H"
            else "parameter:a_share_dividend_tax_rate"
        )
        planned.append(
            PlannedModel(
                definition=get_model("market_valuation_metrics"),
                inputs=ModelInputs(
                    values={
                        "price_local": float(price["value"]),
                        "fx_to_cny": fx_value,
                        "eps": float(eps["value"]),
                        "book_value_per_share": float(bps["value"]),
                        "dividend_per_share": float(dividend["value"]),
                        "tax_rate": market_tax_rate / 100,
                    },
                    refs={
                        "price_local": str(price["fact_id"]),
                        "fx_to_cny": fx_ref,
                        "eps": str(eps["fact_id"]),
                        "book_value_per_share": str(bps["fact_id"]),
                        "dividend_per_share": str(dividend["fact_id"]),
                        "tax_rate": market_tax_ref,
                    },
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
                            "low": range_values["fair_price_low"],
                            "mid": range_values["fair_price_mid"],
                            "high": range_values["fair_price_high"],
                            "fx_to_cny": fx_value,
                        },
                        refs={
                            "low": range_refs["fair_price_low"],
                            "mid": range_refs["fair_price_mid"],
                            "high": range_refs["fair_price_high"],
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
                for key, value in range_values.items()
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
        )
        risk_free = _first_fact(facts, ("macro.rf_cny",))
        if risk_free is None:
            errors.append(
                _error(
                    "dividend_attractiveness",
                    "risk_free_rate",
                    "missing CNY risk-free rate",
                )
            )
        payout_ratio = float(dividend["value"]) / float(eps["value"]) * 100
        operating_cash = _first_fact(
            facts,
            (
                "cash_flow.operating_ttm",
                "cash_flow.operating_cash_flow_ttm",
            ),
        )
        cash_dividends = _first_fact(
            facts,
            ("dividend.cash_total_ttm", "dividend.total_cash_paid_ttm"),
        )
        if payout_ratio > 100:
            funding_score = 0.0
        elif operating_cash is not None and cash_dividends is not None:
            coverage = float(operating_cash["value"]) / max(
                float(cash_dividends["value"]),
                1e-9,
            )
            funding_score = min(max(coverage / 1.5 * 100, 0.0), 100.0)
        elif packet["path_candidates"][0]["path"] == "financial":
            funding_score = 70.0
        else:
            funding_score = 50.0
        if risk_free is not None:
            planned.append(
                PlannedModel(
                    definition=get_model("dividend_attractiveness"),
                    inputs=ModelInputs(
                        values={
                            "dividend_yield": market_dividend_yield,
                            "risk_free_rate": float(risk_free["value"]),
                            "payout_ratio": payout_ratio,
                            "funding_score": funding_score,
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
                            "funding_score": "parameter:funding_score",
                        },
                        parameters={"funding_score": funding_score},
                        market=market,
                    ),
                )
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
                "expected_valuation",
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
                        "valuation": "assumption:expected_valuation",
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
        stress_price = _assumption(
            assumptions,
            "stress_price",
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
                            "stress_value": "assumption:stress_price",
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


def _build_pb_roe(
    *,
    packet: dict[str, Any],
    facts: dict[str, dict[str, Any]],
    assumptions: dict[str, dict[str, Any]],
    current_price: dict[str, Any] | None,
) -> tuple[ModelInputs, list[dict[str, str]]]:
    del packet, current_price
    errors: list[dict[str, str]] = []
    roe = _newest_fact(
        facts,
        ("roe_ttm",),
    ) or _newest_fact(facts, ("roe_weighted_ytd", "roe_weighted"))
    bps = _first_fact(facts, ("book_value_per_share",))
    growth = _assumption(assumptions, "long_term_growth", errors, "pb_roe")
    required = _required_return_for_market(assumptions, "A")
    if roe is None:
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
        "growth": growth,
        "required_return": required,
        "book_value_per_share": bps["value"] if bps is not None else None,
    }
    refs = {
        "roe": roe["fact_id"] if roe is not None else "",
        "growth": "assumption:long_term_growth",
        "required_return": _required_return_ref("A"),
        "book_value_per_share": bps["fact_id"] if bps is not None else "",
    }
    return _inputs(values, refs, errors, "pb_roe"), errors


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
    eps = _first_fact(facts, ("normalized_eps",)) or _newest_fact(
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
    if eps is None:
        errors.append(
            _error(
                "normalized_earnings_pe",
                "normalized_eps",
                "missing normalized or basic EPS fact",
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


def _build_gordon(
    *,
    packet: dict[str, Any],
    facts: dict[str, dict[str, Any]],
    assumptions: dict[str, dict[str, Any]],
    current_price: dict[str, Any] | None,
) -> tuple[ModelInputs, list[dict[str, str]]]:
    del packet
    errors: list[dict[str, str]] = []
    dividend = _first_fact(
        facts,
        ("dividend_per_share_cash", "dividend_next"),
    )
    if dividend is None:
        errors.append(
            _error(
                "gordon_reverse",
                "dividend_next",
                "missing next dividend per share fact",
            )
        )
    if current_price is None:
        errors.append(
            _error("gordon_reverse", "current_price", "missing current price fact")
        )
    required = _required_return_for_market(assumptions, "A")
    growth = _assumption(
        assumptions,
        "long_term_growth",
        errors,
        "gordon_reverse",
    )
    values = {
        "dividend_next": dividend["value"] if dividend is not None else None,
        "required_return": required,
        "growth": growth,
        "current_price": (
            current_price["value"] if current_price is not None else None
        ),
    }
    refs = {
        "dividend_next": dividend["fact_id"] if dividend is not None else "",
        "required_return": _required_return_ref("A"),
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
    del packet
    errors: list[dict[str, str]] = []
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
    if eps is None:
        errors.append(
            _error("peg", "eps", "missing basic or deducted EPS fact")
        )
    if current_price is None:
        errors.append(
            _error("peg", "current_price", "missing current price fact")
        )
    growth = _assumption(assumptions, "growth_pct", errors, "peg")
    values = {
        "eps": eps["value"] if eps is not None else None,
        "growth_pct": growth,
        "current_price": (
            current_price["value"] if current_price is not None else None
        ),
    }
    refs = {
        "eps": eps["fact_id"] if eps is not None else "",
        "growth_pct": "assumption:growth_pct",
        "current_price": (
            current_price["fact_id"] if current_price is not None else ""
        ),
    }
    return _inputs(values, refs, errors, "peg"), errors


def _latest_facts(packet: dict[str, Any]) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for fact in packet.get("facts", []):
        code = str(fact["metric_code"])
        current = latest.get(code)
        if current is None or _fact_freshness(fact) > _fact_freshness(current):
            latest[code] = fact
    return latest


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


def _required_return_a(
    assumptions: dict[str, dict[str, Any]],
) -> float:
    direct = assumptions.get("required_return_a")
    if direct is not None:
        return float(direct["value"])
    legacy = assumptions.get("required_return")
    if legacy is not None and 10.0 <= float(legacy["value"]) <= 13.0:
        return float(legacy["value"])
    return CONSERVATIVE_REQUIRED_RETURN_A


def _required_return_ref(market: str) -> str:
    return (
        "assumption:required_return_h"
        if market == "H"
        else "assumption:required_return_a"
    )


def _financial_fair_value(
    *,
    roe: float,
    growth: float,
    required_return: float,
    book_value_per_share: float,
) -> float:
    if required_return <= growth:
        raise ModelPlanningError(
            [
                _error(
                    "pb_roe",
                    "required_return",
                    "required return must exceed growth",
                )
            ]
        )
    fair_pb = (roe - growth) / (required_return - growth)
    return fair_pb * book_value_per_share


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
    "gordon_reverse": _build_gordon,
    "peg": _build_peg,
}
