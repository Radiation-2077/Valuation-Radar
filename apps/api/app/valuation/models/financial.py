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
    version="1.2.0",
    latex=(
        r"$ROE_s=\min(ROE_{3y},ROE_{TTM}),\quad "
        r"PB_i=\frac{ROE_s-g}{r_i-g},\quad V_i=PB_i\times BPS$"
    ),
    description=(
        "非周期公司使用三年平均 ROE 与正数 TTM ROE 的较低值，"
        "再结合必要回报率情景生成合理区间。"
    ),
)


def _pb_roe(inputs: ModelInputs) -> ModelCalculation:
    normalized_roe = _number(inputs, "roe")
    roe_ttm = _optional_number(inputs, "roe_ttm", normalized_roe)
    use_ttm_cap = _binary_parameter(inputs, "use_ttm_cap")
    effective_roe = (
        min(normalized_roe, roe_ttm)
        if use_ttm_cap and roe_ttm > 0
        else normalized_roe
    )
    growth = _number(inputs, "growth")
    required_return = _number(inputs, "required_return")
    bps = _positive(inputs, "book_value_per_share")
    sensitivity = _positive_parameter(
        inputs,
        "required_return_sensitivity",
    )
    scenarios = pb_roe_scenarios(
        roe=effective_roe,
        growth=growth,
        required_return=required_return,
        book_value_per_share=bps,
        sensitivity=sensitivity,
    )
    return ModelCalculation(
        outputs={
            "effective_roe": effective_roe,
            "fair_pb": scenarios["fair_pb_mid"],
            "fair_pb_low": scenarios["fair_pb_low"],
            "fair_pb_high": scenarios["fair_pb_high"],
            "fair_price": scenarios["fair_price_mid"],
            "fair_price_low": scenarios["fair_price_low"],
            "fair_price_mid": scenarios["fair_price_mid"],
            "fair_price_high": scenarios["fair_price_high"],
        },
        nodes=(
            *(
                make_node(
                    PB_ROE_DEFINITION,
                    node_id=f"pb_roe.fair_pb_{level}",
                    inputs={
                        "roe": _ref(inputs, "roe"),
                        "roe_ttm": (
                            _ref(inputs, "roe_ttm")
                            if "roe_ttm" in inputs.values
                            else _ref(inputs, "roe")
                        ),
                        "use_ttm_cap": "parameter:use_ttm_cap",
                        "growth": _ref(inputs, "growth"),
                        "required_return": _ref(inputs, "required_return"),
                        "required_return_sensitivity": (
                            f"parameter:required_return_sensitivity@{level}"
                        ),
                    },
                    output=scenarios[f"fair_pb_{level}"],
                )
                for level in ("low", "mid", "high")
            ),
            *(
                make_node(
                    PB_ROE_DEFINITION,
                    node_id=f"pb_roe.fair_price_{level}",
                    inputs={
                        "fair_pb": f"node:pb_roe.fair_pb_{level}",
                        "book_value_per_share": _ref(
                            inputs,
                            "book_value_per_share",
                        ),
                    },
                    output=scenarios[f"fair_price_{level}"],
                )
                for level in ("low", "mid", "high")
            ),
        ),
    )


PB_ROE_DEFINITION = ModelDefinition(
    model_id="pb_roe",
    version="1.2.0",
    paths=frozenset({"financial", "cyclical", "stable"}),
    required_inputs=(
        "roe",
        "growth",
        "required_return",
        "book_value_per_share",
    ),
    output_keys=(
        "effective_roe",
        "fair_pb",
        "fair_pb_low",
        "fair_pb_high",
        "fair_price",
        "fair_price_low",
        "fair_price_mid",
        "fair_price_high",
    ),
    formula=PB_ROE_FORMULA,
    calculator=_pb_roe,
    parameter_defaults={
        "required_return_sensitivity": 0.5,
        "use_ttm_cap": 0.0,
    },
)


def pb_roe_scenarios(
    *,
    roe: float,
    growth: float,
    required_return: float,
    book_value_per_share: float,
    sensitivity: float = 0.5,
) -> dict[str, float]:
    if required_return <= growth:
        raise ValueError("required_return must exceed growth")
    if sensitivity <= 0:
        raise ValueError("required_return_sensitivity must be positive")
    conservative_return = required_return + sensitivity
    optimistic_return = max(growth + 1e-6, required_return - sensitivity)
    required_pb = {
        "low": (roe - growth) / (conservative_return - growth),
        "mid": (roe - growth) / (required_return - growth),
        "high": (roe - growth) / (optimistic_return - growth),
    }
    if any(value <= 0 for value in required_pb.values()):
        raise ValueError("PB-ROE produced a non-positive fair PB")
    return {
        **{
            f"fair_pb_{level}": value
            for level, value in required_pb.items()
        },
        **{
            f"fair_price_{level}": value * book_value_per_share
            for level, value in required_pb.items()
        },
    }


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


def _optional_number(
    inputs: ModelInputs,
    key: str,
    default: float,
) -> float:
    value = inputs.values.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{key} must be numeric")
    return float(value)


def _binary_parameter(inputs: ModelInputs, key: str) -> bool:
    value = inputs.parameters.get(key, 0.0)
    if value not in {0, 1}:
        raise ValueError(f"{key} must be 0 or 1")
    return bool(value)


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
