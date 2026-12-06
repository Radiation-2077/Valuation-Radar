from __future__ import annotations

from typing import Any

from app.domain.bank_quality import score_bank_quality

QUALITY_PROFILE_VERSION = "quality_profiles.v1"


def quality_profile_for(path: str, industry: str) -> str:
    if "保险" in industry:
        return "insurance"
    if any(keyword in industry for keyword in ("证券", "资本市场", "券商")):
        return "broker"
    if "银行" in industry:
        return "bank"
    if path == "cyclical":
        return "cyclical"
    if path == "stable":
        return "stable"
    return path


def score_quality_profile(
    packet: dict[str, Any],
    *,
    path: str,
    industry: str,
) -> dict[str, Any]:
    profile = quality_profile_for(path, industry)
    if profile == "bank":
        return score_bank_quality(packet)
    facts = _latest_facts(packet)
    if profile == "cyclical":
        return _cyclical_quality(facts)
    if profile == "stable":
        return _stable_quality(facts)
    if profile == "broker":
        return _broker_quality(facts)
    if profile == "insurance":
        return _insurance_quality(facts)
    return _stable_quality(facts)


def _stable_quality(facts: dict[str, dict[str, Any]]) -> dict[str, Any]:
    roe = _value(facts, "roe_ttm", "roe_weighted")
    profit = _value(facts, "net_profit_ttm", "net_profit_parent")
    revenue = _value(facts, "revenue")
    cash_ttm = _value(facts, "cash_flow.operating_ttm")
    cash = cash_ttm or _value(facts, "operating_cash_flow")
    cash_profit = (
        profit
        if cash_ttm is not None
        else _value(facts, "net_profit_parent")
    )
    assets = _value(facts, "total_assets")
    liabilities = _value(facts, "total_liabilities")
    dividend = _value(
        facts,
        "dividend.cash_per_share_ttm",
        "dividend.cash_per_share_pretax",
    )
    eps = _value(facts, "eps_ttm_deduct_basic", "eps_ttm_basic", "eps_basic")
    debt_ratio = _percent_ratio(liabilities, assets)
    net_margin = _percent_ratio(profit, revenue)
    cash_conversion = _ratio(cash, cash_profit)
    dimensions = [
        _dimension(
            "earnings_quality",
            "盈利质量",
            [
                _metric(
                    "经营现金流/净利润",
                    cash_conversion,
                    _higher(cash_conversion, 0.5, 1.5),
                ),
                _metric("净利率", net_margin, _higher(net_margin, 3, 20)),
            ],
        ),
        _dimension(
            "capital_return",
            "资本回报",
            [
                _metric("TTM ROE", roe, _higher(roe, 6, 18)),
                _metric("EPS", eps, _positive(eps)),
            ],
        ),
        _dimension(
            "balance_sheet",
            "资产负债表",
            [
                _metric("资产负债率", debt_ratio, _lower(debt_ratio, 30, 80)),
            ],
        ),
        _dimension(
            "competitive_advantage",
            "竞争优势",
            [
                _metric("可持续 ROE", roe, _higher(roe, 8, 22)),
                _metric("现金利润转化", cash_conversion, _higher(cash_conversion, 0.6, 1.3)),
            ],
        ),
        _dimension(
            "operating_resilience",
            "经营韧性",
            [
                _metric("净利率", net_margin, _higher(net_margin, 2, 15)),
                _metric(
                    "分红覆盖",
                    _ratio(dividend, eps),
                    _higher(_ratio(dividend, eps), 0.15, 0.65),
                ),
            ],
        ),
    ]
    return _result("stable", "稳定型", dimensions)


def _cyclical_quality(facts: dict[str, dict[str, Any]]) -> dict[str, Any]:
    roe = _value(facts, "roe_ttm", "roe_weighted")
    profit = _value(facts, "net_profit_ttm", "net_profit_parent")
    revenue = _value(facts, "revenue")
    assets = _value(facts, "total_assets")
    liabilities = _value(facts, "total_liabilities")
    dividend = _value(
        facts,
        "dividend.cash_per_share_ttm",
        "dividend.cash_per_share_pretax",
    )
    eps = _value(facts, "eps_ttm_deduct_basic", "eps_ttm_basic", "eps_basic")
    debt_ratio = _percent_ratio(liabilities, assets)
    asset_turnover = _ratio(revenue, assets)
    net_margin = _percent_ratio(profit, revenue)
    dimensions = [
        _dimension(
            "cost_and_resource",
            "成本与资源优势",
            [_metric("净利率", net_margin, _higher(net_margin, 2, 20))],
        ),
        _dimension(
            "through_cycle_return",
            "穿越周期资本回报",
            [
                _metric("TTM ROE", roe, _higher(roe, 4, 18)),
                _metric("资产周转率", asset_turnover, _higher(asset_turnover, 0.3, 1.2)),
            ],
        ),
        _dimension(
            "financial_safety",
            "财务安全",
            [_metric("资产负债率", debt_ratio, _lower(debt_ratio, 30, 80))],
        ),
        _dimension(
            "asset_quality_and_impairment",
            "资产质量与减值纪律",
            [
                _metric("资产效率", asset_turnover, _higher(asset_turnover, 0.2, 1.0)),
                _metric("经营盈利能力", net_margin, _positive(net_margin)),
            ],
        ),
        _dimension(
            "capital_allocation",
            "资本配置",
            [
                _metric(
                    "分红能力",
                    _ratio(dividend, eps),
                    _higher(_ratio(dividend, eps), 0.1, 0.6),
                ),
                _metric("资本回报", roe, _positive(roe)),
            ],
        ),
    ]
    return _result("cyclical", "周期型", dimensions)


def _broker_quality(facts: dict[str, dict[str, Any]]) -> dict[str, Any]:
    roe = _value(facts, "roe_ttm", "roe_weighted")
    roa = _value(facts, "roa")
    revenue = _value(facts, "revenue")
    profit = _value(facts, "net_profit_ttm", "net_profit_parent")
    assets = _value(facts, "total_assets")
    liabilities = _value(facts, "total_liabilities")
    fee_ratio = _value(facts, "fee_commission_income_ratio")
    debt_ratio = _percent_ratio(liabilities, assets)
    net_margin = _percent_ratio(profit, revenue)
    dimensions = [
        _dimension(
            "revenue_mix",
            "收入结构",
            [_metric("手续费收入占比", fee_ratio, _higher(fee_ratio, 5, 35))],
        ),
        _dimension(
            "capital_efficiency",
            "资本效率",
            [
                _metric("TTM ROE", roe, _higher(roe, 4, 16)),
                _metric("ROA", roa, _higher(roa, 0.3, 2.5)),
            ],
        ),
        _dimension(
            "risk_control",
            "风险控制",
            [_metric("资产负债率约束", debt_ratio, _lower(debt_ratio, 30, 85))],
        ),
        _dimension(
            "client_franchise",
            "客户与渠道",
            [
                _metric("净利率", net_margin, _positive(net_margin)),
                _metric("净利润", profit, _positive(profit)),
            ],
        ),
        _dimension(
            "business_resilience",
            "业务韧性",
            [
                _metric("ROE 稳定性代理", roe, _positive(roe)),
                _metric("收入规模", revenue, _positive(revenue)),
            ],
        ),
    ]
    return _result("broker", "券商", dimensions)


def _insurance_quality(facts: dict[str, dict[str, Any]]) -> dict[str, Any]:
    roe = _value(
        facts,
        "normalized_roe_3y",
        "roe_weighted",
        "roe_ttm",
    )
    revenue = _value(facts, "revenue")
    profit = _value(facts, "net_profit_ttm", "net_profit_parent")
    solvency = _value(facts, "solvency_adequacy_ratio")
    total_yield = _value(facts, "total_investment_yield")
    net_yield = _value(facts, "net_investment_yield")
    surrender = _value(facts, "surrender_rate_life")
    nbv = _value(facts, "new_business_value")
    nbv_margin = _value(facts, "new_business_margin")
    earned_premium = _value(facts, "earned_premium")
    cost_income = _value(facts, "cost_income_ratio")
    net_margin = _percent_ratio(profit, revenue)
    investment_yield = net_yield if net_yield is not None else total_yield
    dimensions = [
        _dimension(
            "new_business_value",
            "新业务价值",
            [
                _metric("新业务价值", nbv, _positive(nbv)),
                _metric("新业务价值率", nbv_margin, _higher(nbv_margin, 5, 30)),
            ],
        ),
        _dimension(
            "solvency",
            "偿付能力",
            [
                _metric(
                    "综合偿付能力充足率",
                    solvency,
                    _higher(solvency, 100, 250),
                )
            ],
        ),
        _dimension(
            "investment_asset_quality",
            "投资收益与资产质量",
            [
                _metric(
                    "净投资收益率" if net_yield is not None else "总投资收益率",
                    investment_yield,
                    _higher(investment_yield, 2, 5),
                ),
                _metric("退保率", surrender, _lower(surrender, 0, 3)),
            ],
        ),
        _dimension(
            "underwriting_profitability",
            "承保盈利与利差",
            [
                _metric("新业务价值率", nbv_margin, _higher(nbv_margin, 5, 30)),
                _metric("正常化 ROE", roe, _higher(roe, 4, 16)),
                _metric("净利率", net_margin, _higher(net_margin, 1, 12)),
            ],
        ),
        _dimension(
            "distribution_franchise",
            "渠道与经营效率",
            [
                _metric("已赚保费", earned_premium, _positive(earned_premium)),
                _metric("成本收入比", cost_income, _lower(cost_income, 55, 90)),
            ],
        ),
    ]
    result = _result("insurance", "保险", dimensions)
    highlights = []
    if nbv is not None:
        highlights.append(f"新业务价值 {nbv / 100_000_000:.1f} 亿元")
    if nbv_margin is not None:
        highlights.append(f"新业务价值率 {nbv_margin:.1f}%")
    if solvency is not None:
        highlights.append(f"综合偿付能力充足率 {solvency:.1f}%")
    if net_yield is not None:
        highlights.append(f"净投资收益率 {net_yield:.2f}%")
    if surrender is not None:
        highlights.append(f"寿险退保率 {surrender:.2f}%")
    result["summary"] = (
        "；".join(highlights)
        + "。经营效率、投资收益持续性和保险资产信用质量仍需跟踪。"
        if highlights
        else "保险关键经营数据不足，暂不形成完整质量判断。"
    )
    return result


def _dimension(
    key: str,
    label: str,
    metrics: list[dict[str, Any]],
) -> dict[str, Any]:
    available = [item for item in metrics if item["score"] is not None]
    score = (
        round(
            sum(float(item["score"]) for item in available) / len(available),
            2,
        )
        if available
        else None
    )
    missing = [
        str(item["label"])
        for item in metrics
        if item["score"] is None
    ]
    assessment = (
        f"{label}得分 {score:.1f}/10。"
        if score is not None
        else f"{label}所需指标均待补充。"
    )
    if missing:
        assessment += f" 待补：{'、'.join(missing)}。"
    return {
        "key": key,
        "label": label,
        "score": score,
        "status": "rated" if score is not None else "unrated",
        "assessment": assessment,
        "metrics": metrics,
        "missing_inputs": missing,
        "metric_refs": [
            ref
            for item in available
            for ref in item["refs"]
        ],
    }


def _metric(
    label: str,
    value: float | None,
    score: float | None,
) -> dict[str, Any]:
    unit = _metric_unit(label)
    return {
        "label": label,
        "value": value,
        "unit": unit,
        "display": _metric_display(label, value, unit),
        "score": score,
        "refs": [],
    }


def _metric_unit(label: str) -> str:
    percentage_labels = {
        "净利率",
        "TTM ROE",
        "可持续 ROE",
        "资产负债率",
        "资产负债率约束",
        "ROE",
        "ROE 稳定性代理",
        "ROA",
        "综合偿付能力充足率",
        "总投资收益率",
        "净投资收益率",
        "退保率",
        "新业务价值率",
        "正常化 ROE",
        "成本收入比",
        "RORWA",
        "净息差",
        "权益占资产",
        "手续费收入占比",
        "非息收入占比",
        "经营盈利能力",
        "资本回报",
    }
    ratio_labels = {
        "经营现金流/净利润",
        "现金利润转化",
        "资产周转率",
        "分红覆盖",
        "分红能力",
        "资产效率",
    }
    if label in percentage_labels:
        return "%"
    if label in ratio_labels:
        return "x"
    if label == "EPS":
        return "CNY/股"
    if label in {"净利润", "净利润规模", "收入规模", "新业务价值", "已赚保费"}:
        return "CNY"
    return ""


def _metric_display(label: str, value: float | None, unit: str) -> str:
    if value is None:
        return f"{label}待补"
    if unit == "%":
        return f"{label} {value:.2f}%"
    if unit == "x":
        return f"{label} {value:.2f}x"
    if unit == "CNY/股":
        return f"{label} {value:.2f} 元/股"
    if unit == "CNY":
        absolute = abs(value)
        if absolute >= 100_000_000:
            return f"{label} {value / 100_000_000:.2f} 亿元"
        if absolute >= 10_000:
            return f"{label} {value / 10_000:.2f} 万元"
        return f"{label} {value:.2f} 元"
    return f"{label} {value:.2f}"


def _result(
    profile: str,
    profile_label: str,
    dimensions: list[dict[str, Any]],
) -> dict[str, Any]:
    available = [
        float(item["score"])
        for item in dimensions
        if item["score"] is not None
    ]
    missing = [
        label
        for item in dimensions
        for label in item["missing_inputs"]
    ]
    score = round(sum(available) / len(dimensions) * 10, 1) if available else None
    status = "rated" if len(available) == len(dimensions) else "partial"
    gate_pass = status == "rated" and score is not None and score >= 60
    weakest = sorted(
        (
            item
            for item in dimensions
            if item.get("score") is not None
        ),
        key=lambda item: float(item["score"]),
    )[:2]
    weak_text = "、".join(
        f"{item['label']} {float(item['score']):.1f}/10"
        for item in weakest
    )
    if status != "rated":
        gate_reason = f"{profile_label}质量数据不完整，当前不进入质量门控。"
    elif gate_pass:
        gate_reason = (
            f"{profile_label}五维评分 {score:.1f}，达到 60 分质量门槛。"
        )
    else:
        gate_reason = (
            f"{profile_label}五维评分 {score:.1f}，低于 60 分质量门槛；"
            f"主要拖累：{weak_text}。"
        )
    return {
        "profile": profile,
        "profile_label": profile_label,
        "status": status,
        "score": score,
        "rating": _rating(score),
        "label": _rating_label(score),
        "dimensions": dimensions,
        "missing_inputs": missing,
        "formula_version": QUALITY_PROFILE_VERSION,
        "gate_pass": gate_pass,
        "gate_reason": gate_reason,
    }


def _latest_facts(packet: dict[str, Any]) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for fact in packet.get("facts", []):
        code = str(fact["metric_code"])
        current = latest.get(code)
        if current is None or str(fact.get("period_end") or "") > str(
            current.get("period_end") or ""
        ):
            latest[code] = fact
    return latest


def _value(facts: dict[str, dict[str, Any]], *codes: str) -> float | None:
    for code in codes:
        fact = facts.get(code)
        value = fact.get("value") if fact is not None else None
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    return None


def _ratio(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or denominator is None or denominator == 0:
        return None
    return numerator / denominator


def _percent_ratio(
    numerator: float | None,
    denominator: float | None,
) -> float | None:
    ratio = _ratio(numerator, denominator)
    return ratio * 100 if ratio is not None else None


def _difference(left: float | None, right: float | None) -> float | None:
    if left is None or right is None:
        return None
    return left - right


def _positive(value: float | None) -> float | None:
    if value is None:
        return None
    return 10.0 if value > 0 else 0.0


def _higher(value: float | None, low: float, high: float) -> float | None:
    if value is None:
        return None
    if high <= low:
        return 0.0
    return min(max((value - low) / (high - low), 0.0), 1.0) * 10


def _lower(value: float | None, low: float, high: float) -> float | None:
    if value is None:
        return None
    if high <= low:
        return 0.0
    return min(max((high - value) / (high - low), 0.0), 1.0) * 10


def _rating(score: float | None) -> int:
    if score is None:
        return 0
    if score >= 80:
        return 3
    if score >= 60:
        return 2
    if score >= 40:
        return 1
    return 0


def _rating_label(score: float | None) -> str:
    if score is None:
        return "待评级"
    if score >= 80:
        return "优秀"
    if score >= 60:
        return "可接受"
    if score >= 40:
        return "有瑕疵"
    return "较差"
