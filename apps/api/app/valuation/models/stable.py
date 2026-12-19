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
    version="1.2.0",
    latex=(
        r"$V_i=\frac{D_0(1-t)(1+g)}{r_i-g},\quad "
        r"r_i=r\pm\delta_r,\quad "
        r"g_{implied}=\frac{Pr-D_0(1-t)}{P+D_0(1-t)}$"
    ),
    description=(
        "Gordon 模型以当期股息、股息税率、永续增长和必要回报率"
        "计算合理价值，并反推市场隐含增长。"
    ),
)


def _gordon(inputs: ModelInputs) -> ModelCalculation:
    dividend = _positive(inputs, "dividend_current")
    dividend_tax_rate = _number(inputs, "dividend_tax_rate")
    required_return = _positive(inputs, "required_return")
    growth = _number(inputs, "growth")
    current_price = _positive(inputs, "current_price")
    if not 0 <= dividend_tax_rate < 1:
        raise ValueError("dividend_tax_rate must be between 0 and 1")
    after_tax_dividend = dividend * (1 - dividend_tax_rate)
    sensitivity = _positive_parameter(
        inputs,
        "required_return_sensitivity",
    )
    scenarios = gordon_scenarios(
        dividend_current=after_tax_dividend,
        required_return=required_return,
        growth=growth,
        sensitivity=sensitivity,
    )
    implied_growth = (
        current_price * required_return - after_tax_dividend
    ) / (current_price + after_tax_dividend)
    return ModelCalculation(
        outputs={
            "fair_value": scenarios["fair_value_mid"],
            "fair_value_low": scenarios["fair_value_low"],
            "fair_value_mid": scenarios["fair_value_mid"],
            "fair_value_high": scenarios["fair_value_high"],
            "implied_growth": implied_growth,
        },
        nodes=(
            *(
                make_node(
                    GORDON_DEFINITION,
                    node_id=f"gordon.fair_value_{level}",
                    inputs={
                        "dividend_current": _ref(
                            inputs,
                            "dividend_current",
                        ),
                        "dividend_tax_rate": _ref(
                            inputs,
                            "dividend_tax_rate",
                        ),
                        "required_return": _ref(
                            inputs,
                            "required_return",
                        ),
                        "growth": _ref(inputs, "growth"),
                        "required_return_sensitivity": (
                            f"parameter:required_return_sensitivity@{level}"
                        ),
                    },
                    output=scenarios[f"fair_value_{level}"],
                )
                for level in ("low", "mid", "high")
            ),
            make_node(
                GORDON_DEFINITION,
                node_id="gordon.implied_growth",
                inputs={
                    "dividend_current": _ref(inputs, "dividend_current"),
                    "dividend_tax_rate": _ref(inputs, "dividend_tax_rate"),
                    "required_return": _ref(inputs, "required_return"),
                    "current_price": _ref(inputs, "current_price"),
                },
                output=implied_growth,
            ),
        ),
    )


GORDON_DEFINITION = ModelDefinition(
    model_id="gordon_reverse",
    version="1.2.0",
    paths=frozenset({"stable"}),
    required_inputs=(
        "dividend_current",
        "dividend_tax_rate",
        "required_return",
        "growth",
        "current_price",
    ),
    output_keys=(
        "fair_value",
        "fair_value_low",
        "fair_value_mid",
        "fair_value_high",
        "implied_growth",
    ),
    formula=GORDON_FORMULA,
    calculator=_gordon,
    parameter_defaults={"required_return_sensitivity": 0.005},
)


def gordon_scenarios(
    *,
    dividend_current: float,
    required_return: float,
    growth: float,
    sensitivity: float = 0.005,
) -> dict[str, float]:
    if required_return <= growth:
        raise ValueError("required_return must exceed growth")
    if sensitivity <= 0:
        raise ValueError("required_return_sensitivity must be positive")
    required_returns = {
        "low": required_return + sensitivity,
        "mid": required_return,
        "high": max(growth + 1e-6, required_return - sensitivity),
    }
    return {
        f"fair_value_{level}": (
            dividend_current * (1 + growth)
            / (value - growth)
        )
        for level, value in required_returns.items()
    }


PEG_FORMULA = FormulaDefinition(
    formula_id="peg_valuation.v1",
    version="1.1.0",
    latex=r"$PE_i=PEG_i\times g,\quad PEG_i=PEG_{target}(1\pm\delta),\quad V_i=EPS\times PE_i$",
    description=(
        "目标 PEG 的情景变化乘以盈利增速得到合理 PE 区间，"
        "再乘以前瞻 EPS。"
    ),
)


def _peg(inputs: ModelInputs) -> ModelCalculation:
    eps = _positive(inputs, "eps")
    growth_pct = _positive(inputs, "growth_pct")
    target_peg = _positive(inputs, "target_peg")
    sensitivity = _positive_parameter(
        inputs,
        "target_peg_sensitivity",
    )
    if sensitivity >= 1:
        raise ValueError("target_peg_sensitivity must be below 1")
    current_peg = _positive(inputs, "current_price") / (eps * growth_pct)
    target_by_level = {
        "low": target_peg * (1 - sensitivity),
        "mid": target_peg,
        "high": target_peg * (1 + sensitivity),
    }
    fair_pe_by_level = {
        level: value * growth_pct
        for level, value in target_by_level.items()
    }
    return ModelCalculation(
        outputs={
            "current_peg": current_peg,
            "fair_pe": fair_pe_by_level["mid"],
            "fair_pe_low": fair_pe_by_level["low"],
            "fair_pe_high": fair_pe_by_level["high"],
            "fair_price": eps * fair_pe_by_level["mid"],
            "fair_price_low": eps * fair_pe_by_level["low"],
            "fair_price_mid": eps * fair_pe_by_level["mid"],
            "fair_price_high": eps * fair_pe_by_level["high"],
        },
        nodes=(
            *(
                make_node(
                    PEG_DEFINITION,
                    node_id=f"peg.fair_price_{level}",
                    inputs={
                        "eps": _ref(inputs, "eps"),
                        "growth_pct": _ref(inputs, "growth_pct"),
                        "target_peg": _ref(inputs, "target_peg"),
                        "target_peg_sensitivity": (
                            f"parameter:target_peg_sensitivity@{level}"
                        ),
                    },
                    output=eps * fair_pe_by_level[level],
                )
                for level in ("low", "mid", "high")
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
    version="1.2.0",
    paths=frozenset({"stable"}),
    required_inputs=("eps", "growth_pct", "target_peg", "current_price"),
    output_keys=(
        "current_peg",
        "fair_pe",
        "fair_pe_low",
        "fair_pe_high",
        "fair_price",
        "fair_price_low",
        "fair_price_mid",
        "fair_price_high",
    ),
    formula=PEG_FORMULA,
    calculator=_peg,
    parameter_defaults={"target_peg_sensitivity": 0.2},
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


def _positive_parameter(inputs: ModelInputs, key: str) -> float:
    value = inputs.parameters.get(key)
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or value <= 0
    ):
        raise ValueError(f"{key} parameter must be positive")
    return float(value)
