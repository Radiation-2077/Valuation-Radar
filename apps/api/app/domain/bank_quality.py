from __future__ import annotations

from typing import Any

BANK_QUALITY_VERSION = "bank_quality.v1.1"

DIMENSIONS = (
    ("asset_quality", "资产质量"),
    ("capital_and_provisions", "资本与拨备"),
    ("profitability", "盈利能力"),
    ("funding_and_liquidity", "负债与流动性"),
    ("franchise", "客户基础与特许经营"),
)


def score_bank_quality(packet: dict[str, Any]) -> dict[str, Any]:
    facts = _latest_facts(packet)
    npl = _fact(facts, "npl_ratio")
    coverage = _fact(facts, "provision_coverage_ratio")
    provision_ratio = _fact(facts, "loan_provision_ratio")
    special_mention = _fact(facts, "special_mention_ratio")
    overdue_ratio = _fact(facts, "overdue_loan_ratio")
    credit_cost = _fact(facts, "credit_cost")
    capital = _fact(facts, "capital_adequacy_ratio")
    core_capital = _fact(facts, "core_tier_1_capital_ratio")
    roa = _fact(facts, "roa")
    rorwa = _fact(facts, "rorwa")
    nim = _fact(facts, "net_interest_margin")
    cost_income = _fact(facts, "cost_income_ratio")
    roe = _fact(facts, "roe_ttm") or _fact(facts, "roe_weighted")
    loan_deposit = _fact(facts, "loan_to_deposit_ratio")
    deposit_cost = _fact(facts, "deposit_cost")
    demand_deposit = _fact(facts, "demand_deposit_ratio")
    lcr = _fact(facts, "liquidity_coverage_ratio")
    nsfr = (
        _fact(facts, "net_stable_funding_ratio")
        or _fact(facts, "net_funding_ratio")
    )
    deposits = _fact(facts, "total_deposits")
    liabilities = _fact(facts, "total_liabilities")
    fee_ratio = _fact(facts, "fee_commission_income_ratio")
    non_interest_ratio = _fact(facts, "non_interest_income_ratio")
    retail_customers = _fact(facts, "retail_customer_count")
    retail_aum = _fact(facts, "retail_aum")
    esg_rating = _fact(facts, "msci_esg_rating_level")
    deposit_funding_ratio = _derived_ratio(deposits, liabilities)

    dimensions = [
        _dimension(
            "asset_quality",
            "资产质量",
            [
                _metric("不良率", npl, _score_lower_better(npl, 0.8, 5.0)),
                _metric(
                    "关注类贷款占比",
                    special_mention,
                    _score_lower_better(special_mention, 0.8, 4.0),
                ),
                _metric(
                    "逾期率",
                    overdue_ratio,
                    _score_lower_better(overdue_ratio, 0.8, 4.0),
                ),
                _metric(
                    "信用成本",
                    credit_cost,
                    _score_lower_better(credit_cost, 0.3, 2.0),
                ),
                _metric(
                    "拨备覆盖率",
                    coverage,
                    _score_higher_better(coverage, 150, 300),
                ),
                _metric(
                    "贷款拨备率",
                    provision_ratio,
                    _score_higher_better(provision_ratio, 2.0, 4.0),
                ),
            ],
        ),
        _dimension(
            "capital_and_provisions",
            "资本与拨备",
            [
                _metric(
                    "资本充足率",
                    capital,
                    _score_higher_better(capital, 10.5, 18.0),
                ),
                _metric(
                    "核心一级资本充足率",
                    core_capital,
                    _score_higher_better(core_capital, 7.5, 14.0),
                ),
                _metric(
                    "拨备覆盖率",
                    coverage,
                    _score_higher_better(coverage, 150, 300),
                ),
            ],
        ),
        _dimension(
            "profitability",
            "盈利能力",
            [
                _metric("ROA", roa, _score_higher_better(roa, 0.3, 1.2)),
                _metric(
                    "RORWA",
                    rorwa,
                    _score_higher_better(rorwa, 0.5, 2.5),
                ),
                _metric(
                    "净息差",
                    nim,
                    _score_higher_better(nim, 0.8, 2.2),
                ),
                _metric(
                    "成本收入比",
                    cost_income,
                    _score_lower_better(cost_income, 30, 70),
                ),
                _metric("ROE", roe, _score_higher_better(roe, 6, 15)),
            ],
        ),
        _dimension(
            "funding_and_liquidity",
            "负债与流动性",
            [
                _metric(
                    "贷存比",
                    loan_deposit,
                    _score_lower_better(loan_deposit, 65, 100),
                ),
                _metric(
                    "存款成本",
                    deposit_cost,
                    _score_lower_better(deposit_cost, 0.5, 2.5),
                ),
                _metric(
                    "活期存款占比",
                    demand_deposit,
                    _score_higher_better(demand_deposit, 25, 60),
                ),
                _metric(
                    "LCR",
                    lcr,
                    _score_higher_better(lcr, 100, 250),
                ),
                _metric(
                    "NSFR",
                    nsfr,
                    _score_higher_better(nsfr, 100, 160),
                ),
                _derived_metric(
                    "存款占负债",
                    deposit_funding_ratio,
                    _score_value_higher(deposit_funding_ratio, 50, 85),
                    [deposits, liabilities],
                ),
            ],
        ),
        _dimension(
            "franchise",
            "客户基础与特许经营",
            [
                _metric(
                    "手续费收入占比",
                    fee_ratio,
                    _score_higher_better(fee_ratio, 5, 25),
                ),
                _metric(
                    "非息收入占比",
                    non_interest_ratio,
                    _score_higher_better(non_interest_ratio, 10, 35),
                ),
                _metric(
                    "零售客户数",
                    retail_customers,
                    _score_higher_better(
                        retail_customers,
                        50_000_000,
                        300_000_000,
                    ),
                ),
                _metric(
                    "零售 AUM",
                    retail_aum,
                    _score_higher_better(retail_aum, 5_000_000_000_000, 20_000_000_000_000),
                ),
                _metric(
                    "MSCI ESG 评级",
                    esg_rating,
                    _score_higher_better(esg_rating, 1, 3),
                ),
            ],
        ),
    ]
    score = round(
        sum(
            float(item["score"])
            for item in dimensions
            if item["score"] is not None
        )
        / len(dimensions)
        * 10,
        1,
    )
    rating, label = _rating(score)
    missing = [
        label
        for item in dimensions
        for label in item["missing_inputs"]
    ]
    return {
        "profile": "bank",
        "profile_label": "银行",
        "status": "rated",
        "rating": rating,
        "label": label,
        "score": score,
        "dimensions": dimensions,
        "missing_inputs": missing,
        "formula_version": BANK_QUALITY_VERSION,
        "gate_pass": score >= 60,
        "gate_reason": (
            "银行五维均按已披露银行指标完成评分。"
            + (
                " 待补：" + "、".join(missing)
                if missing
                else " 核心资产质量、盈利、负债与客户指标均已纳入。"
            )
        ),
    }


def _dimension(
    key: str,
    label: str,
    metrics: list[dict[str, Any]],
) -> dict[str, Any]:
    available = [item for item in metrics if item["score"] is not None]
    missing = [
        str(item["label"])
        for item in metrics
        if item["score"] is None
    ]
    score = (
        round(
            sum(float(item["score"]) * float(item["weight"]) for item in available)
            / sum(float(item["weight"]) for item in available),
            2,
        )
        if available
        else None
    )
    references = [
        ref
        for item in available
        for ref in item["refs"]
    ]
    return {
        "key": key,
        "label": label,
        "score": score,
        "status": (
            "unrated"
            if not available
            else "partial"
            if missing
            else "rated"
        ),
        "completeness": round(
            len(available) / len(metrics) if metrics else 0,
            2,
        ),
        "assessment": "；".join(
            item["display"]
            for item in available
        ),
        "metrics": available,
        "metric_refs": references,
        "evidence_refs": references,
        "missing_inputs": missing,
        "formula_version": BANK_QUALITY_VERSION,
    }


def _metric(
    label: str,
    fact: dict[str, Any] | None,
    score: float | None,
) -> dict[str, Any]:
    if fact is None or score is None:
        return {
            "label": label,
            "value": None,
            "unit": "",
            "display": f"{label}待补",
            "score": None,
            "weight": _weight(label),
            "refs": [],
        }
    value = float(fact["value"])
    return {
        "label": label,
        "value": value,
        "unit": str(fact.get("unit") or ""),
        "display": f"{label} {_display_value(label, value, str(fact.get('unit') or ''))}",
        "score": round(score, 2),
        "weight": _weight(label),
        "refs": [str(fact["fact_id"])],
    }


def _derived_metric(
    label: str,
    value: float | None,
    score: float | None,
    refs: list[dict[str, Any] | None],
) -> dict[str, Any]:
    if value is None or score is None:
        return {
            "label": label,
            "value": None,
            "unit": "%",
            "display": f"{label}待补",
            "score": None,
            "weight": _weight(label),
            "refs": [],
        }
    return {
        "label": label,
        "value": value,
        "unit": "%",
        "display": f"{label} {value:.2f}%",
        "score": round(score, 2),
        "weight": _weight(label),
        "refs": [
            str(item["fact_id"])
            for item in refs
            if item is not None
        ],
    }


def _weight(label: str) -> float:
    return {
        "不良率": 2.0,
        "关注类贷款占比": 1.5,
        "逾期率": 1.5,
        "信用成本": 1.5,
        "拨备覆盖率": 1.5,
        "资本充足率": 1.5,
        "核心一级资本充足率": 1.5,
        "ROA": 1.2,
        "RORWA": 1.3,
        "净息差": 1.5,
        "成本收入比": 1.2,
        "贷存比": 1.2,
        "存款成本": 1.5,
        "活期存款占比": 1.2,
        "LCR": 1.2,
        "NSFR": 1.2,
        "存款占负债": 1.0,
        "零售客户数": 1.0,
        "零售 AUM": 1.3,
        "MSCI ESG 评级": 0.8,
    }.get(label, 1.0)


def _display_value(label: str, value: float, unit: str) -> str:
    if label == "零售客户数":
        return f"{value / 100_000_000:.2f} 亿户"
    if label == "零售 AUM":
        return f"{value / 1_000_000_000_000:.2f} 万亿元"
    if label == "MSCI ESG 评级":
        return {3.0: "AAA", 2.0: "AA", 1.0: "A"}.get(value, "-")
    return f"{value:.2f}{unit}"


def _latest_facts(packet: dict[str, Any]) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for fact in packet.get("facts", []):
        code = str(fact["metric_code"])
        current = latest.get(code)
        if current is None or (
            str(fact.get("period_end") or ""),
            str(fact.get("available_at") or ""),
        ) > (
            str(current.get("period_end") or ""),
            str(current.get("available_at") or ""),
        ):
            latest[code] = fact
    return latest


def _fact(
    facts: dict[str, dict[str, Any]],
    code: str,
) -> dict[str, Any] | None:
    fact = facts.get(code)
    return (
        fact
        if fact is not None and isinstance(fact.get("value"), (int, float))
        else None
    )


def _derived_ratio(
    numerator: dict[str, Any] | None,
    denominator: dict[str, Any] | None,
) -> float | None:
    if numerator is None or denominator is None:
        return None
    bottom = float(denominator["value"])
    return float(numerator["value"]) / bottom * 100 if bottom else None


def _score_higher_better(
    fact: dict[str, Any] | None,
    low: float,
    high: float,
) -> float | None:
    if fact is None:
        return None
    value = float(fact["value"])
    return _score_value_higher(value, low, high)


def _score_lower_better(
    fact: dict[str, Any] | None,
    low: float,
    high: float,
) -> float | None:
    if fact is None:
        return None
    value = float(fact["value"])
    return _clamp((high - value) / (high - low) * 10)


def _score_value_higher(
    value: float | None,
    low: float,
    high: float,
) -> float | None:
    if value is None:
        return None
    return _clamp((value - low) / (high - low) * 10)


def _clamp(value: float) -> float:
    return min(max(value, 0.0), 10.0)


def _rating(score: float) -> tuple[int, str]:
    if score >= 85:
        return 3, "优秀"
    if score >= 70:
        return 2, "有瑕疵但可接受"
    if score >= 55:
        return 1, "一般"
    return 0, "不通过"
