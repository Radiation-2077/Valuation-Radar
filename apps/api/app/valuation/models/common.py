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
    "预期收益由股息、增长、汇率和估值修复贡献相加，各分项统一使用百分点。",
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
    version="1.1.0",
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


MAX_DRAWDOWN_FORMULA = _formula(
    "maximum_drawdown.v1",
    r"$MD=\frac{P_{stress}-P}{P}$",
    "最大回撤等于压力情景价格相对当前价格的跌幅。",
)


def _max_drawdown(inputs: ModelInputs) -> ModelCalculation:
    stress_value = _positive(inputs, "stress_value")
    current_price = _positive(inputs, "current_price")
    drawdown = (stress_value - current_price) / current_price * 100
    if drawdown > 0:
        raise ValueError("stress_value must not exceed current_price")
    return ModelCalculation(
        outputs={"max_drawdown_pct": drawdown},
        nodes=(
            make_node(
                MAX_DRAWDOWN_DEFINITION,
                node_id="drawdown.maximum",
                inputs={
                    "stress_value": _ref(inputs, "stress_value"),
                    "current_price": _ref(inputs, "current_price"),
                },
                output=drawdown,
            ),
        ),
    )


MAX_DRAWDOWN_DEFINITION = ModelDefinition(
    model_id="maximum_drawdown",
    version="1.0.0",
    paths=frozenset({"stable", "cyclical", "financial", "etf"}),
    required_inputs=("stress_value", "current_price"),
    output_keys=("max_drawdown_pct",),
    formula=MAX_DRAWDOWN_FORMULA,
    calculator=_max_drawdown,
)


POSITION_PRICE_LADDER_FORMULA = _formula(
    "position_price_ladder.v1",
    r"$P_1=\min(P,FV_{low}),\quad P_{i+1}=P_i(1-d_i)$",
    "首档取现价与合理下沿的较低值，后续档位按固定回撤间距生成。",
)


def _position_price_ladder(inputs: ModelInputs) -> ModelCalculation:
    first = min(
        _positive(inputs, "current_price"),
        _positive(inputs, "fair_low"),
    )
    outputs = {
        f"tranche_price_{level}": first
        * (1 - float(inputs.parameters.get(f"step_{level}", 0)))
        for level in range(1, 5)
    }
    return ModelCalculation(
        outputs=outputs,
        nodes=tuple(
            make_node(
                POSITION_PRICE_LADDER_DEFINITION,
                node_id=f"position.tranche_price_{level}",
                inputs={
                    "current_price": _ref(inputs, "current_price"),
                    "fair_low": _ref(inputs, "fair_low"),
                    "step": f"parameter:step_{level}",
                },
                output=outputs[f"tranche_price_{level}"],
            )
            for level in range(1, 5)
        ),
    )


POSITION_PRICE_LADDER_DEFINITION = ModelDefinition(
    model_id="position_price_ladder",
    version="1.0.0",
    paths=frozenset({"stable", "cyclical", "financial", "etf"}),
    required_inputs=("current_price", "fair_low"),
    output_keys=(
        "tranche_price_1",
        "tranche_price_2",
        "tranche_price_3",
        "tranche_price_4",
    ),
    formula=POSITION_PRICE_LADDER_FORMULA,
    calculator=_position_price_ladder,
    parameter_defaults={
        "step_1": 0.0,
        "step_2": 0.08,
        "step_3": 0.14,
        "step_4": 0.20,
    },
)


FAIR_RANGE_FORMULA = _formula(
    "fair_value_range.v1",
    r"$FV_{low}=FV(1-d_{low}),\quad FV_{high}=FV(1+d_{high})$",
    "当分析方法只给出单一合理价值时，按版本化场景间距生成低中高展示区间。",
)


def _fair_value_range(inputs: ModelInputs) -> ModelCalculation:
    fair_value = _positive(inputs, "fair_value")
    low_factor = float(inputs.parameters["low_factor"])
    high_factor = float(inputs.parameters["high_factor"])
    if not 0 < low_factor <= 1 <= high_factor:
        raise ValueError("fair range factors must satisfy 0 < low <= 1 <= high")
    outputs = {
        "fair_price_low": fair_value * low_factor,
        "fair_price_mid": fair_value,
        "fair_price_high": fair_value * high_factor,
    }
    return ModelCalculation(
        outputs=outputs,
        nodes=tuple(
            make_node(
                FAIR_VALUE_RANGE_DEFINITION,
                node_id=f"range.fair_price_{level}",
                inputs={
                    "fair_value": _ref(inputs, "fair_value"),
                    "factor": f"parameter:{level}_factor",
                },
                output=outputs[f"fair_price_{level}"],
            )
            for level in ("low", "mid", "high")
        ),
    )


FAIR_VALUE_RANGE_DEFINITION = ModelDefinition(
    model_id="fair_value_range",
    version="1.0.0",
    paths=frozenset({"stable", "cyclical", "financial", "etf"}),
    required_inputs=("fair_value",),
    output_keys=(
        "fair_price_low",
        "fair_price_mid",
        "fair_price_high",
    ),
    formula=FAIR_RANGE_FORMULA,
    calculator=_fair_value_range,
    parameter_defaults={"low_factor": 0.85, "high_factor": 1.15},
)


AFTER_TAX_DIVIDEND_FORMULA = _formula(
    "after_tax_dividend_yield.v1",
    r"$Y_{after}=Y_{pre}\times(1-t)$",
    "税前股息率乘以税后留存比例得到税后股息率。",
)


def _after_tax_dividend_yield(inputs: ModelInputs) -> ModelCalculation:
    pretax = _number(inputs, "yield_pretax")
    tax_rate = _number(inputs, "tax_rate")
    if pretax < 0:
        raise ValueError("yield_pretax cannot be negative")
    if not 0 <= tax_rate <= 1:
        raise ValueError("tax_rate must be between 0 and 1")
    after_tax = pretax * (1 - tax_rate)
    return ModelCalculation(
        outputs={"dividend_yield_after_tax": after_tax},
        nodes=(
            make_node(
                AFTER_TAX_DIVIDEND_DEFINITION,
                node_id="dividend.after_tax_yield",
                inputs={
                    "yield_pretax": _ref(inputs, "yield_pretax"),
                    "tax_rate": _ref(inputs, "tax_rate"),
                },
                output=after_tax,
            ),
        ),
    )


AFTER_TAX_DIVIDEND_DEFINITION = ModelDefinition(
    model_id="after_tax_dividend_yield",
    version="1.0.0",
    paths=frozenset({"stable", "cyclical", "financial", "etf"}),
    required_inputs=("yield_pretax", "tax_rate"),
    output_keys=("dividend_yield_after_tax",),
    formula=AFTER_TAX_DIVIDEND_FORMULA,
    calculator=_after_tax_dividend_yield,
)


MARKET_VALUATION_METRICS_FORMULA = _formula(
    "market_valuation_metrics.v1",
    r"$PE=\frac{P\cdot FX}{EPS},\quad PB=\frac{P\cdot FX}{BPS},\quad Y=\frac{DPS(1-t)}{P\cdot FX}$",
    "将本地市场股价折算为人民币后计算 PE、PB 和税后股息率。",
)


def _market_valuation_metrics(inputs: ModelInputs) -> ModelCalculation:
    price_local = _positive(inputs, "price_local")
    fx_to_cny = _positive(inputs, "fx_to_cny")
    eps = _number(inputs, "eps")
    bps = _number(inputs, "book_value_per_share")
    dps = _optional_number(inputs, "dividend_per_share")
    tax_rate = _number(inputs, "tax_rate")
    if dps < 0:
        raise ValueError("dividend_per_share cannot be negative")
    if not 0 <= tax_rate <= 1:
        raise ValueError("tax_rate must be between 0 and 1")
    price_cny = price_local * fx_to_cny
    outputs = {
        "pe": price_cny / eps if eps != 0 else 0.0,
        "pb": price_cny / bps if bps != 0 else 0.0,
        "dividend_yield_after_tax": dps * (1 - tax_rate) / price_cny * 100,
        "payout_ratio": dps / eps * 100 if eps > 0 else 0.0,
    }
    return ModelCalculation(
        outputs=outputs,
        nodes=(
            make_node(
                MARKET_VALUATION_METRICS_DEFINITION,
                node_id="market.metrics",
                inputs={
                    "price_local": _ref(inputs, "price_local"),
                    "fx_to_cny": _ref(inputs, "fx_to_cny"),
                    "eps": _ref(inputs, "eps"),
                    "book_value_per_share": _ref(inputs, "book_value_per_share"),
                    "dividend_per_share": _ref(inputs, "dividend_per_share"),
                    "tax_rate": _ref(inputs, "tax_rate"),
                },
                output=outputs["pe"],
            ),
        ),
    )


MARKET_VALUATION_METRICS_DEFINITION = ModelDefinition(
    model_id="market_valuation_metrics",
    version="1.1.0",
    paths=frozenset({"stable", "cyclical", "financial", "etf"}),
    required_inputs=(
        "price_local",
        "fx_to_cny",
        "eps",
        "book_value_per_share",
        "tax_rate",
    ),
    output_keys=("pe", "pb", "dividend_yield_after_tax", "payout_ratio"),
    formula=MARKET_VALUATION_METRICS_FORMULA,
    calculator=_market_valuation_metrics,
)


DIVIDEND_ATTRACTIVENESS_FORMULA = _formula(
    "dividend_attractiveness.v1",
    r"$S=0.35S_y+0.20S_{rf}+0.25S_p+0.20S_f$",
    "股息吸引力综合股息收益、利率优势、利润分红比例和分红资金来源。",
)


def _dividend_attractiveness(inputs: ModelInputs) -> ModelCalculation:
    dividend_yield = _number(inputs, "dividend_yield")
    risk_free_rate = _number(inputs, "risk_free_rate")
    payout_ratio = _number(inputs, "payout_ratio")
    funding_score = _number(inputs, "funding_score")
    yield_score = min(max(dividend_yield / 6.0, 0.0), 1.0) * 100
    spread_score = (
        min(max((dividend_yield - risk_free_rate) / 4.0, 0.0), 1.0) * 100
    )
    if payout_ratio <= 30:
        payout_score = 100.0
    elif payout_ratio <= 50:
        payout_score = 100.0 - (payout_ratio - 30.0) / 20.0 * 30.0
    elif payout_ratio <= 70:
        payout_score = 70.0 - (payout_ratio - 50.0) / 20.0 * 30.0
    elif payout_ratio <= 100:
        payout_score = 40.0 - (payout_ratio - 70.0) / 30.0 * 40.0
    else:
        payout_score = 0.0
    funding_capped = min(max(funding_score, 0.0), 100.0)
    score = (
        0.35 * yield_score
        + 0.20 * spread_score
        + 0.25 * payout_score
        + 0.20 * funding_capped
    )
    return ModelCalculation(
        outputs={
            "score": score,
            "yield_score": yield_score,
            "spread_score": spread_score,
            "payout_score": payout_score,
            "funding_score": funding_capped,
        },
        nodes=(
            make_node(
                DIVIDEND_ATTRACTIVENESS_DEFINITION,
                node_id="dividend.attractiveness",
                inputs={
                    "dividend_yield": _ref(inputs, "dividend_yield"),
                    "risk_free_rate": _ref(inputs, "risk_free_rate"),
                    "payout_ratio": _ref(inputs, "payout_ratio"),
                    "funding_score": _ref(inputs, "funding_score"),
                },
                output=score,
            ),
        ),
    )


DIVIDEND_ATTRACTIVENESS_DEFINITION = ModelDefinition(
    model_id="dividend_attractiveness",
    version="1.0.0",
    paths=frozenset({"stable", "cyclical", "financial", "etf"}),
    required_inputs=(
        "dividend_yield",
        "risk_free_rate",
        "payout_ratio",
        "funding_score",
    ),
    output_keys=(
        "score",
        "yield_score",
        "spread_score",
        "payout_score",
        "funding_score",
    ),
    formula=DIVIDEND_ATTRACTIVENESS_FORMULA,
    calculator=_dividend_attractiveness,
)


CURRENCY_CONVERT_FORMULA = _formula(
    "currency_convert.v1",
    r"$V_{local}=\frac{V_{CNY}}{CNY/local}$",
    "将人民币价值按当地货币兑人民币汇率转换为当地货币价值。",
)


def _currency_convert(inputs: ModelInputs) -> ModelCalculation:
    value_cny = _positive(inputs, "value_cny")
    fx_to_cny = _positive(inputs, "fx_to_cny")
    value_local = value_cny / fx_to_cny
    return ModelCalculation(
        outputs={"value_local": value_local},
        nodes=(
            make_node(
                CURRENCY_CONVERT_DEFINITION,
                node_id="fx.value_local",
                inputs={
                    "value_cny": _ref(inputs, "value_cny"),
                    "fx_to_cny": _ref(inputs, "fx_to_cny"),
                },
                output=value_local,
            ),
        ),
    )


CURRENCY_CONVERT_DEFINITION = ModelDefinition(
    model_id="currency_convert",
    version="1.0.0",
    paths=frozenset({"stable", "cyclical", "financial", "etf"}),
    required_inputs=("value_cny", "fx_to_cny"),
    output_keys=("value_local",),
    formula=CURRENCY_CONVERT_FORMULA,
    calculator=_currency_convert,
)


LOCAL_TO_CNY_FORMULA = _formula(
    "local_currency_to_cny.v1",
    r"$V_{CNY}=V_{local}\times CNY/local$",
    "将当地货币价格按当地货币兑人民币汇率换算为人民币价格。",
)


def _local_to_cny(inputs: ModelInputs) -> ModelCalculation:
    value_local = _positive(inputs, "value_local")
    fx_to_cny = _positive(inputs, "fx_to_cny")
    value_cny = value_local * fx_to_cny
    return ModelCalculation(
        outputs={"value_cny": value_cny},
        nodes=(
            make_node(
                LOCAL_TO_CNY_DEFINITION,
                node_id="fx.value_cny",
                inputs={
                    "value_local": _ref(inputs, "value_local"),
                    "fx_to_cny": _ref(inputs, "fx_to_cny"),
                },
                output=value_cny,
            ),
        ),
    )


LOCAL_TO_CNY_DEFINITION = ModelDefinition(
    model_id="local_currency_to_cny",
    version="1.0.0",
    paths=frozenset({"stable", "cyclical", "financial", "etf"}),
    required_inputs=("value_local", "fx_to_cny"),
    output_keys=("value_cny",),
    formula=LOCAL_TO_CNY_FORMULA,
    calculator=_local_to_cny,
)


CURRENCY_CONVERT_RANGE_FORMULA = _formula(
    "currency_convert_range.v1",
    r"$V_{i,local}=\frac{V_{i,CNY}}{CNY/local}$",
    "将人民币低中高价值区间按当地货币兑人民币汇率转换为当地货币区间。",
)


def _currency_convert_range(inputs: ModelInputs) -> ModelCalculation:
    fx_to_cny = _positive(inputs, "fx_to_cny")
    outputs = {
        f"fair_price_{level}": _positive(inputs, level) / fx_to_cny
        for level in ("low", "mid", "high")
    }
    if not (
        outputs["fair_price_low"]
        <= outputs["fair_price_mid"]
        <= outputs["fair_price_high"]
    ):
        raise ValueError("converted fair value range must be ordered")
    return ModelCalculation(
        outputs=outputs,
        nodes=tuple(
            make_node(
                CURRENCY_CONVERT_RANGE_DEFINITION,
                node_id=f"fx.range.{level}",
                inputs={
                    level: _ref(inputs, level),
                    "fx_to_cny": _ref(inputs, "fx_to_cny"),
                },
                output=outputs[f"fair_price_{level}"],
            )
            for level in ("low", "mid", "high")
        ),
    )


CURRENCY_CONVERT_RANGE_DEFINITION = ModelDefinition(
    model_id="currency_convert_range",
    version="1.0.0",
    paths=frozenset({"stable", "cyclical", "financial", "etf"}),
    required_inputs=("low", "mid", "high", "fx_to_cny"),
    output_keys=(
        "fair_price_low",
        "fair_price_mid",
        "fair_price_high",
    ),
    formula=CURRENCY_CONVERT_RANGE_FORMULA,
    calculator=_currency_convert_range,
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


def _optional_number(inputs: ModelInputs, key: str) -> float:
    value = inputs.values.get(key, 0.0)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{key} must be numeric")
    return float(value)


def _ref(inputs: ModelInputs, key: str) -> str:
    return inputs.refs.get(key, f"input:{key}")
