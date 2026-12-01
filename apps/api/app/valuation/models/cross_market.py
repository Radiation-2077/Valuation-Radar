from __future__ import annotations

from app.valuation.contracts import (
    FormulaDefinition,
    ModelCalculation,
    ModelDefinition,
    ModelInputs,
)
from app.valuation.engine import make_node

AH_PREMIUM_FORMULA = FormulaDefinition(
    formula_id="ah_nominal_premium.v1",
    version="1.0.0",
    latex=r"$premium_A=\frac{P_A}{P_H\times FX_{HKD/CNY}}-1$",
    description="A/H 名义溢价先将 H 股价格折算为人民币，再比较 A 股价格。",
)


def _ah_premium(inputs: ModelInputs) -> ModelCalculation:
    price_a = _positive(inputs, "price_a")
    price_h = _positive(inputs, "price_h")
    fx = _positive(inputs, "hkd_cny")
    premium = price_a / (price_h * fx) - 1
    return ModelCalculation(
        outputs={"nominal_premium_pct": premium},
        nodes=(
            make_node(
                AH_PREMIUM_DEFINITION,
                node_id="cross_market.nominal_premium",
                inputs={
                    "price_a": _ref(inputs, "price_a"),
                    "price_h": _ref(inputs, "price_h"),
                    "hkd_cny": _ref(inputs, "hkd_cny"),
                },
                output=premium,
            ),
        ),
    )


AH_PREMIUM_DEFINITION = ModelDefinition(
    model_id="nominal_premium",
    version="1.0.0",
    paths=frozenset({"financial", "stable", "cyclical"}),
    required_inputs=("price_a", "price_h", "hkd_cny"),
    output_keys=("nominal_premium_pct",),
    formula=AH_PREMIUM_FORMULA,
    calculator=_ah_premium,
)


RESIDUAL_PREMIUM_FORMULA = FormulaDefinition(
    formula_id="ah_residual_premium.v1",
    version="1.0.0",
    latex=r"$residual=premium_A-tax-rate-segmentation$",
    description="名义 A/H 溢价扣除股息税、贴现率和市场分割可解释部分后得到残余溢价。",
)


def _residual_premium(inputs: ModelInputs) -> ModelCalculation:
    contributions = {
        key: _number(inputs, key)
        for key in ("tax_effect", "rate_effect", "segmentation_effect")
    }
    residual = _number(inputs, "nominal_premium_pct") - sum(contributions.values())
    return ModelCalculation(
        outputs={"residual_premium_pct": residual, **contributions},
        nodes=(
            make_node(
                RESIDUAL_PREMIUM_DEFINITION,
                node_id="cross_market.residual_premium",
                inputs={
                    "nominal_premium_pct": _ref(inputs, "nominal_premium_pct"),
                    **{
                        key: _ref(inputs, key)
                        for key in contributions
                    },
                },
                output=residual,
            ),
        ),
    )


RESIDUAL_PREMIUM_DEFINITION = ModelDefinition(
    model_id="residual_premium",
    version="1.0.0",
    paths=frozenset({"financial", "stable", "cyclical"}),
    required_inputs=(
        "nominal_premium_pct",
        "tax_effect",
        "rate_effect",
        "segmentation_effect",
    ),
    output_keys=(
        "residual_premium_pct",
        "tax_effect",
        "rate_effect",
        "segmentation_effect",
    ),
    formula=RESIDUAL_PREMIUM_FORMULA,
    calculator=_residual_premium,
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
