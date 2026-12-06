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
    cash = _value(facts, "cash_flow.operating_ttm", "operating_cash_flow")
    assets = _value(facts, "total_assets")
    liabilities = _value(facts, "total_liabilities")
    dividend = _value(
        facts,
        "dividend.cash_per_share_ttm",
        "dividend.cash_per_share_pretax",
    )
    eps = _value(facts, "eps_ttm_deduct_basic", "eps_ttm_basic", "eps_basic")
    debt_ratio = _ratio(liabilities, assets)
    net_margin = _ratio(profit, revenue)
    cash_conversion = _ratio(cash, profit)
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
                _metric("每股收益为正", eps, _positive(eps)),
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
                _metric("盈利能力", net_margin, _higher(net_margin, 2, 15)),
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
    debt_ratio = _ratio(liabilities, assets)
    asset_turnover = _ratio(revenue, assets)
    net_margin = _ratio(profit, revenue)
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
    debt_ratio = _ratio(liabilities, assets)
    net_margin = _ratio(profit, revenue)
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
                _metric("盈利能力", profit, _positive(profit)),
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
    roe = _value(facts, "roe_ttm", "roe_weighted")
    roa = _value(facts, "roa")
    revenue = _value(facts, "revenue")
    profit = _value(facts, "net_profit_ttm", "net_profit_parent")
    assets = _value(facts, "total_assets")
    liabilities = _value(facts, "total_liabilities")
    net_margin = _ratio(profit, revenue)
    dimensions = [
        _dimension(
            "new_business_value",
            "新业务价值",
            [
                _metric("净利润规模", profit, _positive(profit)),
                _metric("净利率", net_margin, _positive(net_margin)),
            ],
        ),
        _dimension(
            "solvency",
            "偿付能力",
            [
                _metric(
                    "权益占资产",
                    _ratio(_difference(assets, liabilities), assets),
                    _higher(
                        _ratio(_difference(assets, liabilities), assets),
                        5,
                        20,
                    ),
                )
            ],
        ),
        _dimension(
            "investment_asset_quality",
            "投资资产质量",
            [_metric("ROA", roa, _higher(roa, 0.2, 2.0))],
        ),
        _dimension(
            "underwriting_profitability",
            "承保盈利与利差",
            [
                _metric("净利率", net_margin, _higher(net_margin, 1, 12)),
                _metric("ROE", roe, _higher(roe, 4, 16)),
            ],
        ),
        _dimension(
            "distribution_franchise",
            "渠道与品牌",
            [
                _metric("资本回报", roe, _positive(roe)),
                _metric("收入规模", revenue, _positive(revenue)),
            ],
        ),
    ]
    return _result("insurance", "保险", dimensions)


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
    return {
        "key": key,
        "label": label,
        "score": score,
        "status": "rated" if score is not None else "unrated",
        "assessment": (
            f"{label}按 {len(available)} 项公开指标评分。"
            + (f" 待补：{'、'.join(missing)}。" if missing else "")
        ),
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
    return {
        "label": label,
        "value": value,
        "score": score,
        "refs": [],
    }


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
        "gate_pass": status == "rated" and score is not None and score >= 60,
        "gate_reason": (
            f"{profile_label}五维评分已完成。"
            if status == "rated"
            else f"{profile_label}质量数据不完整，当前不进入质量门控。"
        ),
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
