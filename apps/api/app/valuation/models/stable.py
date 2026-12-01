from __future__ import annotations

from app.valuation.contracts import (
    FormulaDefinition,
    ModelCalculation,
    ModelDefinition,
    ModelInputs,
)
from app.valuation.engine import make_node

GORDON_FORMULA = FormulaDefinition(
    formula_id="gordon_reverse.v1",
    version="1.0.0",
    latex=r"$V=\frac{D_1}{r-g},\quad g_{implied}=r-\frac{D_1}{P}$",
    description="Gordon 模型由下一期股息、必要回报率和永续增长计算合理价值，并反推市场隐含增长。",
)


def _gordon(inputs: ModelInputs) -> ModelCalculation:
    dividend = _positive(inputs, "dividend_next")
    required_return = _positive(inputs, "required_return")
    growth = _number(inputs, "growth")
    current_price = _positive(inputs, "current_price")
    if required_return <= growth:
        raise ValueError("required_return must exceed growth")
    fair_value = dividend / (required_return - growth)
    implied_growth = required_return - dividend / current_price
    return ModelCalculation(
        outputs={
            "fair_value": fair_value,
            "implied_growth": implied_growth,
        },
        nodes=(
            make_node(
                GORDON_DEFINITION,
                node_id="gordon.fair_value",
                inputs={
                    "dividend_next": _ref(inputs, "dividend_next"),
                    "required_return": _ref(inputs, "required_return"),
                    "growth": _ref(inputs, "growth"),
                },
                output=fair_value,
            ),
            make_node(
                GORDON_DEFINITION,
                node_id="gordon.implied_growth",
                inputs={
                    "dividend_next": _ref(inputs, "dividend_next"),
                    "required_return": _ref(inputs, "required_return"),
                    "current_price": _ref(inputs, "current_price"),
                },
                output=implied_growth,
            ),
        ),
    )


GORDON_DEFINITION = ModelDefinition(
    model_id="gordon_reverse",
    version="1.0.0",
    paths=frozenset({"stable"}),
    required_inputs=(
        "dividend_next",
        "required_return",
        "growth",
        "current_price",
    ),
    output_keys=("fair_value", "implied_growth"),
    formula=GORDON_FORMULA,
    calculator=_gordon,
)


PEG_FORMULA = FormulaDefinition(
    formula_id="peg_valuation.v1",
    version="1.0.0",
    latex=r"$PE_{fair}=PEG_{target}\times g,\quad V=EPS\times PE_{fair}$",
    description="目标 PEG 乘以盈利增速得到合理 PE，再乘以 EPS 得到合理价格。",
)


def _peg(inputs: ModelInputs) -> ModelCalculation:
    eps = _positive(inputs, "eps")
    growth_pct = _positive(inputs, "growth_pct")
    target_peg = _positive_parameter(inputs, "target_peg")
    current_peg = _positive(inputs, "current_price") / (eps * growth_pct)
    fair_pe = target_peg * growth_pct
    fair_price = eps * fair_pe
    return ModelCalculation(
        outputs={
            "current_peg": current_peg,
            "fair_pe": fair_pe,
            "fair_price": fair_price,
        },
        nodes=(
            make_node(
                PEG_DEFINITION,
                node_id="peg.fair_price",
                inputs={
                    "eps": _ref(inputs, "eps"),
                    "growth_pct": _ref(inputs, "growth_pct"),
                    "target_peg": "parameter:target_peg",
                },
                output=fair_price,
            ),
            make_node(
                PEG_DEFINITION,
                node_id="peg.current_peg",
                inputs={
                    "current_price": _ref(inputs, "current_price"),
                    "eps": _ref(inputs, "eps"),
                    "growth_pct": _ref(inputs, "growth_pct"),
                },
                output=current_peg,
            ),
        ),
    )


PEG_DEFINITION = ModelDefinition(
    model_id="peg",
    version="1.0.0",
    paths=frozenset({"stable"}),
    required_inputs=("eps", "growth_pct", "current_price"),
    output_keys=("current_peg", "fair_pe", "fair_price"),
    formula=PEG_FORMULA,
    calculator=_peg,
    parameter_defaults={"target_peg": 1.0},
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


def _positive_parameter(inputs: ModelInputs, key: str) -> float:
    value = inputs.parameters.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ValueError(f"{key} parameter must be positive")
    return float(value)


def _ref(inputs: ModelInputs, key: str) -> str:
    return inputs.refs.get(key, f"input:{key}")
