from __future__ import annotations

from app.valuation.contracts import (
    FormulaDefinition,
    ModelCalculation,
    ModelDefinition,
    ModelInputs,
)
from app.valuation.engine import make_node

GROWTH_SCENARIO_FORMULA = FormulaDefinition(
    formula_id="growth_scenario.v1",
    version="1.0.0",
    latex=r"$SPS=\frac{R}{(E/BPS)},\quad P_i=SPS\times PS_i$",
    description=(
        "用总股本把收入换算为每股收入，再乘以低中高三档销售倍数，"
        "得到高成长公司的情景价格。"
    ),
)


def _growth_scenario(inputs: ModelInputs) -> ModelCalculation:
    revenue = _positive(inputs, "revenue")
    equity = _positive(inputs, "equity_parent")
    bps = _positive(inputs, "book_value_per_share")
    shares = equity / bps
    sales_per_share = revenue / shares
    outputs = {
        f"fair_price_{level}": sales_per_share
        * _positive(inputs, f"fair_ps_{level}")
        for level in ("low", "mid", "high")
    }
    if not (
        outputs["fair_price_low"]
        <= outputs["fair_price_mid"]
        <= outputs["fair_price_high"]
    ):
        raise ValueError("growth scenario multiples must be ordered")
    return ModelCalculation(
        outputs=outputs,
        nodes=tuple(
            make_node(
                GROWTH_SCENARIO_DEFINITION,
                node_id=f"growth_scenario.fair_price_{level}",
                inputs={
                    "revenue": _ref(inputs, "revenue"),
                    "equity_parent": _ref(inputs, "equity_parent"),
                    "book_value_per_share": _ref(
                        inputs,
                        "book_value_per_share",
                    ),
                    "fair_ps": _ref(inputs, f"fair_ps_{level}"),
                },
                output=outputs[f"fair_price_{level}"],
            )
            for level in ("low", "mid", "high")
        ),
    )


GROWTH_SCENARIO_DEFINITION = ModelDefinition(
    model_id="growth_scenario",
    version="1.0.0",
    paths=frozenset({"stable", "cyclical"}),
    required_inputs=(
        "revenue",
        "equity_parent",
        "book_value_per_share",
        "fair_ps_low",
        "fair_ps_mid",
        "fair_ps_high",
    ),
    output_keys=(
        "fair_price_low",
        "fair_price_mid",
        "fair_price_high",
    ),
    formula=GROWTH_SCENARIO_FORMULA,
    calculator=_growth_scenario,
)


DISTRESS_RECOVERY_FORMULA = FormulaDefinition(
    formula_id="distress_recovery.v1",
    version="1.0.0",
    latex=r"$V_i=BPS\,[p_i PB_{going}+(1-p_i)R](1-d)$",
    description=(
        "按持续经营概率和清算回收率对每股净资产进行概率加权，"
        "再应用市场折价，得到困境或退市风险回收区间。"
    ),
)


def _distress_recovery(inputs: ModelInputs) -> ModelCalculation:
    bps = _number(inputs, "book_value_per_share")
    going_concern_pb = _number(inputs, "going_concern_pb")
    liquidation_recovery = _number(inputs, "liquidation_recovery_pct")
    market_discount = _number(inputs, "market_discount")
    if going_concern_pb < 0:
        raise ValueError("going_concern_pb cannot be negative")
    if not 0 <= liquidation_recovery <= 1:
        raise ValueError("liquidation_recovery_pct must be between 0 and 1")
    if not 0 <= market_discount < 1:
        raise ValueError("market_discount must be between 0 and 1")
    if going_concern_pb < liquidation_recovery:
        raise ValueError(
            "going_concern_pb must not be below liquidation recovery"
        )
    probabilities = {
        level: _probability(inputs, f"survival_probability_{level}")
        for level in ("low", "mid", "high")
    }
    if not (
        probabilities["low"]
        <= probabilities["mid"]
        <= probabilities["high"]
    ):
        raise ValueError("survival probabilities must be ordered")
    outputs = {
        f"fair_price_{level}": max(
            0.0,
            bps
            * (
                probabilities[level] * going_concern_pb
                + (1 - probabilities[level]) * liquidation_recovery
            )
            * (1 - market_discount),
        )
        for level in ("low", "mid", "high")
    }
    return ModelCalculation(
        outputs=outputs,
        nodes=tuple(
            make_node(
                DISTRESS_RECOVERY_DEFINITION,
                node_id=f"distress_recovery.fair_price_{level}",
                inputs={
                    "book_value_per_share": _ref(
                        inputs,
                        "book_value_per_share",
                    ),
                    "going_concern_pb": _ref(inputs, "going_concern_pb"),
                    "liquidation_recovery_pct": _ref(
                        inputs,
                        "liquidation_recovery_pct",
                    ),
                    "market_discount": _ref(inputs, "market_discount"),
                    "survival_probability": _ref(
                        inputs,
                        f"survival_probability_{level}",
                    ),
                },
                output=outputs[f"fair_price_{level}"],
            )
            for level in ("low", "mid", "high")
        ),
    )


DISTRESS_RECOVERY_DEFINITION = ModelDefinition(
    model_id="distress_recovery",
    version="1.0.0",
    paths=frozenset({"stable", "cyclical", "financial"}),
    required_inputs=(
        "book_value_per_share",
        "going_concern_pb",
        "liquidation_recovery_pct",
        "market_discount",
        "survival_probability_low",
        "survival_probability_mid",
        "survival_probability_high",
    ),
    output_keys=(
        "fair_price_low",
        "fair_price_mid",
        "fair_price_high",
    ),
    formula=DISTRESS_RECOVERY_FORMULA,
    calculator=_distress_recovery,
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


def _probability(inputs: ModelInputs, key: str) -> float:
    value = _number(inputs, key)
    if not 0 <= value <= 1:
        raise ValueError(f"{key} must be between 0 and 1")
    return value


def _ref(inputs: ModelInputs, key: str) -> str:
    return inputs.refs.get(key, f"input:{key}")
