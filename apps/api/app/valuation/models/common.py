from __future__ import annotations

from app.valuation.contracts import (
    FormulaDefinition,
    ModelCalculation,
    ModelDefinition,
    ModelInputs,
)
from app.valuation.engine import make_node


def _formula(
    formula_id: str,
    latex: str,
    description: str,
) -> FormulaDefinition:
    return FormulaDefinition(
        formula_id=formula_id,
        version="1.0.0",
        latex=latex,
        description=description,
    )


SAFETY_MARGIN_FORMULA = _formula(
    "safety_margin.v1",
    r"$SM = \frac{FV - P}{FV}$",
    "安全边际等于合理价值减当前价格后除以合理价值。",
)


def _safety_margin(inputs: ModelInputs) -> ModelCalculation:
    fair_value = _positive(inputs, "fair_value")
    current_price = _number(inputs, "current_price")
    margin = (fair_value - current_price) / fair_value
    return ModelCalculation(
        outputs={"safety_margin": margin},
        nodes=(
            make_node(
                SAFETY_MARGIN_DEFINITION,
                node_id="safety_margin.value",
                inputs={
                    "fair_value": _ref(inputs, "fair_value"),
                    "current_price": _ref(inputs, "current_price"),
                },
                output=margin,
            ),
        ),
    )


SAFETY_MARGIN_DEFINITION = ModelDefinition(
    model_id="safety_margin",
    version="1.0.0",
    paths=frozenset({"stable", "cyclical", "financial", "etf"}),
    required_inputs=("fair_value", "current_price"),
    output_keys=("safety_margin",),
    formula=SAFETY_MARGIN_FORMULA,
    calculator=_safety_margin,
)


EXPECTED_RETURN_FORMULA = _formula(
    "expected_return_total.v1",
    r"$ER = d + g + fx + v$",
    "预期收益由股息、增长、汇率和估值修复贡献相加。",
)


def _expected_return(inputs: ModelInputs) -> ModelCalculation:
    components = {
        key: _number(inputs, key)
        for key in ("dividend", "growth", "fx", "valuation")
    }
    total = sum(components.values())
    return ModelCalculation(
        outputs={"expected_return_total": total, **components},
        nodes=(
            make_node(
                EXPECTED_RETURN_DEFINITION,
                node_id="expected_return.total",
                inputs={
                    key: _ref(inputs, key)
                    for key in components
                },
                output=total,
            ),
        ),
    )


EXPECTED_RETURN_DEFINITION = ModelDefinition(
    model_id="expected_return_total",
    version="1.0.0",
    paths=frozenset({"stable", "cyclical", "financial", "etf"}),
    required_inputs=("dividend", "growth", "fx", "valuation"),
    output_keys=(
        "dividend",
        "growth",
        "fx",
        "valuation",
        "expected_return_total",
    ),
    formula=EXPECTED_RETURN_FORMULA,
    calculator=_expected_return,
)


POSITION_FORMULA = _formula(
    "position_tranches.v1",
    r"$A_1 + A_2 + A_3 + A_4 = 100\%$",
    "四档计划买入比例合计为 100%。",
)


def _position_tranches(inputs: ModelInputs) -> ModelCalculation:
    keys = (
        "tranche_valuation",
        "tranche_evidence",
        "tranche_stabilization",
        "tranche_catalyst",
    )
    values = {
        key: float(inputs.parameters[key])
        for key in keys
    }
    if any(value < 0 for value in values.values()):
        raise ValueError("position tranches cannot be negative")
    total = sum(values.values())
    if abs(total - 1) > 1e-9:
        raise ValueError("position tranches must sum to 1")
    return ModelCalculation(
        outputs={**values, "allocation_total": total},
        nodes=(
            make_node(
                POSITION_TRANCHES_DEFINITION,
                node_id="position.allocation_total",
                inputs={key: f"parameter:{key}" for key in keys},
                output=total,
            ),
        ),
    )


POSITION_TRANCHES_DEFINITION = ModelDefinition(
    model_id="position_tranches",
    version="1.0.0",
    paths=frozenset({"stable", "cyclical", "financial", "etf"}),
    required_inputs=(),
    output_keys=(
        "tranche_valuation",
        "tranche_evidence",
        "tranche_stabilization",
        "tranche_catalyst",
        "allocation_total",
    ),
    formula=POSITION_FORMULA,
    calculator=_position_tranches,
    parameter_defaults={
        "tranche_valuation": 0.30,
        "tranche_evidence": 0.30,
        "tranche_stabilization": 0.25,
        "tranche_catalyst": 0.15,
    },
)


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
