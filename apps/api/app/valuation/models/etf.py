from __future__ import annotations

from typing import Any

from app.data.packet.metrics import percentile
from app.valuation.contracts import (
    FormulaDefinition,
    ModelCalculation,
    ModelDefinition,
    ModelInputs,
)
from app.valuation.engine import make_node

HARMONIC_PB_FORMULA = FormulaDefinition(
    formula_id="constituent_pb_harmonic.v1",
    version="1.0.0",
    latex="$PB_{top10}=\\frac{C}{\\sum_i \\frac{w_i}{PB_i}}$",
    description="按前十大成分覆盖率除以权重与 PB 比值之和计算加权调和 PB。",
)


def _harmonic_pb(inputs: ModelInputs) -> ModelCalculation:
    components = inputs.values.get("components")
    if not isinstance(components, list) or not components:
        raise ValueError("components must be a non-empty list")
    coverage = 0.0
    denominator = 0.0
    for index, component in enumerate(components):
        if not isinstance(component, dict):
            raise ValueError(f"component {index} must be an object")
        weight = _component_number(component, "weight_pct")
        pb = _component_number(component, "pb")
        if weight < 0 or pb <= 0:
            raise ValueError("component weight must be non-negative and PB positive")
        coverage += weight
        denominator += weight / pb
    if coverage <= 0 or denominator <= 0:
        raise ValueError("component coverage and denominator must be positive")
    harmonic = coverage / denominator
    return ModelCalculation(
        outputs={
            "representative_pb": harmonic,
            "coverage_pct": coverage,
        },
        nodes=(
            make_node(
                HARMONIC_PB_DEFINITION,
                node_id="etf.constituent_pb_harmonic",
                inputs={
                    "components": _ref(inputs, "components"),
                },
                output=harmonic,
            ),
        ),
    )


HARMONIC_PB_DEFINITION = ModelDefinition(
    model_id="constituent_pb_harmonic",
    version="1.0.0",
    paths=frozenset({"etf"}),
    required_inputs=("components",),
    output_keys=("representative_pb", "coverage_pct"),
    formula=HARMONIC_PB_FORMULA,
    calculator=_harmonic_pb,
)


NAV_PREMIUM_FORMULA = FormulaDefinition(
    formula_id="nav_premium_discount.v1",
    version="1.0.0",
    latex=r"$premium=\frac{P-NAV}{NAV}$",
    description="ETF 价格相对份额净值的折溢价率。",
)


def _nav_premium(inputs: ModelInputs) -> ModelCalculation:
    price = _positive(inputs, "price")
    nav = _positive(inputs, "nav")
    premium = (price - nav) / nav
    return ModelCalculation(
        outputs={"premium_discount_pct": premium},
        nodes=(
            make_node(
                NAV_PREMIUM_DEFINITION,
                node_id="etf.nav_premium_discount",
                inputs={
                    "price": _ref(inputs, "price"),
                    "nav": _ref(inputs, "nav"),
                },
                output=premium,
            ),
        ),
    )


NAV_PREMIUM_DEFINITION = ModelDefinition(
    model_id="nav_premium_discount",
    version="1.0.0",
    paths=frozenset({"etf"}),
    required_inputs=("price", "nav"),
    output_keys=("premium_discount_pct",),
    formula=NAV_PREMIUM_FORMULA,
    calculator=_nav_premium,
)


INDEX_PERCENTILE_FORMULA = FormulaDefinition(
    formula_id="index_percentile.v1",
    version="1.0.0",
    latex=r"$p=\frac{\#\{x_i\leq x\}}{N}$",
    description="当前估值在历史序列中的分位，采用连续插值辅助计算。",
)


def _index_percentile(inputs: ModelInputs) -> ModelCalculation:
    current = _number(inputs, "current_value")
    history = inputs.values.get("history")
    if not isinstance(history, list) or not history:
        raise ValueError("history must be a non-empty numeric list")
    values = [
        float(item)
        for item in history
        if isinstance(item, (int, float)) and not isinstance(item, bool)
    ]
    if len(values) != len(history):
        raise ValueError("history must contain only numbers")
    position = sum(value <= current for value in values) / len(values)
    p50 = percentile(values, 0.5)
    return ModelCalculation(
        outputs={
            "percentile": position,
            "history_median": p50,
        },
        nodes=(
            make_node(
                INDEX_PERCENTILE_DEFINITION,
                node_id="etf.index_percentile",
                inputs={
                    "current_value": _ref(inputs, "current_value"),
                    "history": _ref(inputs, "history"),
                },
                output=position,
            ),
        ),
    )


INDEX_PERCENTILE_DEFINITION = ModelDefinition(
    model_id="index_percentile",
    version="1.0.0",
    paths=frozenset({"etf"}),
    required_inputs=("current_value", "history"),
    output_keys=("percentile", "history_median"),
    formula=INDEX_PERCENTILE_FORMULA,
    calculator=_index_percentile,
)


def _component_number(component: dict[str, Any], key: str) -> float:
    value = component.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"component {key} must be numeric")
    return float(value)


def _number(inputs: ModelInputs, key: str) -> float:
    value = inputs.values.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{key} must be numeric")
    return float(value)


def _positive(inputs: ModelInputs, key: str) -> float:
    value = _number(inputs, key)
    if value <= 0:
        raise ValueError(f"{key} must be positive")
    return value


def _ref(inputs: ModelInputs, key: str) -> str:
    return inputs.refs.get(key, f"input:{key}")
