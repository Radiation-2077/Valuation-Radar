from __future__ import annotations

from app.valuation.contracts import (
    FormulaDefinition,
    ModelCalculation,
    ModelDefinition,
    ModelInputs,
)
from app.valuation.engine import make_node

NORMALIZED_PE_FORMULA = FormulaDefinition(
    formula_id="normalized_earnings_pe.v1",
    version="1.0.0",
    latex=r"$P_i=EPS_{normalized}\times PE_i$",
    description="正常化 EPS 乘以低中高三档合理 PE，得到情景合理价格。",
)


def _normalized_pe(inputs: ModelInputs) -> ModelCalculation:
    eps = _positive(inputs, "normalized_eps")
    prices = {
        f"fair_price_{level}": eps * _positive(inputs, f"fair_pe_{level}")
        for level in ("low", "mid", "high")
    }
    if not (
        prices["fair_price_low"]
        <= prices["fair_price_mid"]
        <= prices["fair_price_high"]
    ):
        raise ValueError("normalized PE range must be ordered")
    return ModelCalculation(
        outputs=prices,
        nodes=tuple(
            make_node(
                NORMALIZED_PE_DEFINITION,
                node_id=f"normalized_pe.fair_price_{level}",
                inputs={
                    "normalized_eps": _ref(inputs, "normalized_eps"),
                    "fair_pe": _ref(inputs, f"fair_pe_{level}"),
                },
                output=prices[f"fair_price_{level}"],
            )
            for level in ("low", "mid", "high")
        ),
    )


NORMALIZED_PE_DEFINITION = ModelDefinition(
    model_id="normalized_earnings_pe",
    version="1.0.0",
    paths=frozenset({"cyclical"}),
    required_inputs=(
        "normalized_eps",
        "fair_pe_low",
        "fair_pe_mid",
        "fair_pe_high",
    ),
    output_keys=(
        "fair_price_low",
        "fair_price_mid",
        "fair_price_high",
    ),
    formula=NORMALIZED_PE_FORMULA,
    calculator=_normalized_pe,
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
