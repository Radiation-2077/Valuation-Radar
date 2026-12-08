from __future__ import annotations

from app.valuation.contracts import (
    FormulaDefinition,
    ModelCalculation,
    ModelDefinition,
    ModelInputs,
)
from app.valuation.engine import make_node

PB_ROE_FORMULA = FormulaDefinition(
    formula_id="pb_roe.v1",
    version="1.0.0",
    latex=r"$PB_{fair}=\frac{ROE-g}{r-g},\quad V=PB_{fair}\times BPS$",
    description="PB-ROE 以可持续 ROE、永续增长和必要回报计算合理 PB，再乘以每股净资产。",
)


def _pb_roe(inputs: ModelInputs) -> ModelCalculation:
    roe = _number(inputs, "roe")
    growth = _number(inputs, "growth")
    required_return = _number(inputs, "required_return")
    bps = _positive(inputs, "book_value_per_share")
    if required_return <= growth:
        raise ValueError("required_return must exceed growth")
    fair_pb = (roe - growth) / (required_return - growth)
    if fair_pb <= 0:
        raise ValueError("PB-ROE produced a non-positive fair PB")
    fair_price = fair_pb * bps
    return ModelCalculation(
        outputs={
            "fair_pb": fair_pb,
            "fair_price": fair_price,
        },
        nodes=(
            make_node(
                PB_ROE_DEFINITION,
                node_id="pb_roe.fair_pb",
                inputs={
                    "roe": _ref(inputs, "roe"),
                    "growth": _ref(inputs, "growth"),
                    "required_return": _ref(inputs, "required_return"),
                },
                output=fair_pb,
            ),
            make_node(
                PB_ROE_DEFINITION,
                node_id="pb_roe.fair_price",
                inputs={
                    "fair_pb": "node:pb_roe.fair_pb",
                    "book_value_per_share": _ref(inputs, "book_value_per_share"),
                },
                output=fair_price,
            ),
        ),
    )


PB_ROE_DEFINITION = ModelDefinition(
    model_id="pb_roe",
    version="1.0.0",
    paths=frozenset({"financial", "cyclical", "stable"}),
    required_inputs=(
        "roe",
        "growth",
        "required_return",
        "book_value_per_share",
    ),
    output_keys=("fair_pb", "fair_price"),
    formula=PB_ROE_FORMULA,
    calculator=_pb_roe,
)


PEV_FORMULA = FormulaDefinition(
    formula_id="pev_valuation.v1",
    version="1.0.0",
    latex=r"$V_i=EVPS\times P/EV_i$",
    description="每股内含价值乘以低中高三档 P/EV 倍数，得到保险股情景合理价格。",
)


def _pev(inputs: ModelInputs) -> ModelCalculation:
    evps = _positive(inputs, "ev_per_share")
    outputs = {
        f"fair_price_{level}": evps * _positive(inputs, f"pev_{level}")
        for level in ("low", "mid", "high")
    }
    if not (
        outputs["fair_price_low"]
        <= outputs["fair_price_mid"]
        <= outputs["fair_price_high"]
    ):
        raise ValueError("P/EV range must be ordered")
    return ModelCalculation(
        outputs=outputs,
        nodes=tuple(
            make_node(
                PEV_DEFINITION,
                node_id=f"pev.fair_price_{level}",
                inputs={
                    "ev_per_share": _ref(inputs, "ev_per_share"),
                    "pev": _ref(inputs, f"pev_{level}"),
                },
                output=outputs[f"fair_price_{level}"],
            )
            for level in ("low", "mid", "high")
        ),
    )


PEV_DEFINITION = ModelDefinition(
    model_id="pev_sensitivity",
    version="1.0.0",
    paths=frozenset({"financial"}),
    required_inputs=("ev_per_share", "pev_low", "pev_mid", "pev_high"),
    output_keys=(
        "fair_price_low",
        "fair_price_mid",
        "fair_price_high",
    ),
    formula=PEV_FORMULA,
    calculator=_pev,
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
