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


def _build_pb_roe(
    *,
    packet: dict[str, Any],
    facts: dict[str, dict[str, Any]],
    assumptions: dict[str, dict[str, Any]],
    current_price: dict[str, Any] | None,
) -> tuple[ModelInputs, list[dict[str, str]]]:
    del packet, current_price
    errors: list[dict[str, str]] = []
    roe = _first_fact(facts, ("roe_weighted_ytd", "roe_weighted"))
    bps = _first_fact(facts, ("book_value_per_share",))
    growth = _assumption(assumptions, "long_term_growth", errors, "pb_roe")
    required = _assumption(
        assumptions,
        "required_return",
        errors,
        "pb_roe",
    )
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
        "required_return": "assumption:required_return",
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
    eps = _first_fact(
        facts,
        ("normalized_eps", "eps_deduct_basic", "eps_basic"),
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
    required = _assumption(
        assumptions,
        "required_return",
        errors,
        "gordon_reverse",
    )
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
        "required_return": "assumption:required_return",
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
    eps = _first_fact(facts, ("eps_deduct_basic", "eps_basic"))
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
    for code in codes:
        for fact in facts.values():
            if str(fact["metric_code"]).startswith(code) and isinstance(
                fact.get("value"),
                (int, float),
            ):
                return fact
    return None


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
