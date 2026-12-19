from __future__ import annotations

import re
from datetime import date
from typing import Any

from app.domain.quality_profiles import score_quality_profile
from app.valuation.presentation_guides import MODEL_GUIDES
from app.valuation.registry import MODEL_REGISTRY
from app.valuation.tax_policy import (
    INDIVIDUAL_DIVIDEND_TAX_RATE_A,
    INDIVIDUAL_DIVIDEND_TAX_RATE_H,
)

PROVIDER_LABELS = {
    "eastmoney": "东方财富",
    "tencent": "腾讯行情",
    "sina": "新浪行情",
    "frankfurter": "Frankfurter",
    "fred": "FRED",
    "chinabond": "中国债券信息网",
    "china_bond": "中国债券信息网",
    "us_treasury": "美国财政部",
}

BANK_QUALITY_DIMENSIONS = (
    ("asset_quality", "资产质量"),
    ("capital_and_provisions", "资本与拨备"),
    ("profitability", "盈利能力"),
    ("funding_and_liquidity", "负债与流动性"),
    ("franchise", "客户基础与特许经营"),
)

RISK_FLAG_TITLES = {
    "delisting_warning": "退市风险警示",
    "delisting_risk_discussed": "退市风险",
    "negative_equity": "净资产风险",
    "dividend_data_missing": "股息数据缺失",
    "normalized_roe_gap": "ROE 口径差异",
    "high_growth_unproven": "高成长不确定性",
    "high_growth": "成长与估值风险",
    "declining_industry": "行业衰退风险",
    "quality_low": "质量风险",
    "quality_below_average": "质量偏弱",
    "quality_partial": "质量数据不完整",
    "model_disagreement": "模型分歧",
    "distress_valuation": "困境回收风险",
}


def build_presentation_v2(
    *,
    card: dict[str, Any],
    packet: dict[str, Any],
    judgment: dict[str, Any],
    model_results: list[dict[str, Any]],
) -> dict[str, Any]:
    facts_by_id = {
        str(fact["fact_id"]): fact
        for fact in packet.get("facts", [])
    }
    snapshots = {
        str(item["snapshot_id"]): item
        for item in packet.get("source_snapshots", [])
    }
    markets = card["markets"]
    sections: list[dict[str, Any]] = []
    for market in markets:
        sections.append(
            _dashboard_section(
                card=card,
                market=market,
                model_results=model_results,
            )
        )
    sections.append(_business_section(judgment))
    sections.append(_quality_section(card, judgment, packet))
    sections.append(_cycle_section(card, judgment, model_results))
    if {"A", "H"}.issubset({str(item["market"]) for item in markets}):
        sections.append(
            _cross_market_section(card, judgment, model_results, packet)
        )
    for market in markets:
        sections.append(
            _valuation_section(
                card=card,
                packet=packet,
                judgment=judgment,
                market=market,
                model_results=model_results,
                facts_by_id=facts_by_id,
                snapshots=snapshots,
            )
        )
    for market in markets:
        sections.append(_position_section(market))
    for market in markets:
        sections.append(_return_section(market))
    for market in markets:
        sections.append(_risk_section(card, market, judgment))
    for market in markets:
        sections.append(
            _conclusion_section(
                card=card,
                market=market,
                judgment=judgment,
            )
        )
    return {
        "schema_version": "2.0",
        "sections": sections,
    }


def _dashboard_section(
    *,
    card: dict[str, Any],
    market: dict[str, Any],
    model_results: list[dict[str, Any]],
) -> dict[str, Any]:
    market_name = str(market["market"])
    dividend = _model_result(
        model_results,
        "dividend_attractiveness",
        market_name,
    )
    dividend_outputs = (
        dividend.get("outputs", {})
        if dividend is not None
        else {}
    )
    dividend_score = _number_or_none(dividend_outputs.get("score"))
    funding_score = _number_or_none(dividend_outputs.get("funding_score"))
    valuation = market["valuation"]
    dividend_status = (
        "unrated"
        if dividend_score is None
        else "partial"
        if (
            card["path"] == "financial"
            and funding_score is not None
            and funding_score < 100
        )
        else "rated"
    )
    score = dividend_score if dividend_score is not None else 0.0
    return {
        "id": f"dashboard-{market_name.lower()}",
        "role": "dashboard",
        "title": "仪表盘",
        "market": market_name,
        "blocks": [
            {
                "type": "gauges",
                "items": [
                    {
                        "key": "safety_margin",
                        "label": "安全边际",
                        "value": market["safety_margin_pct"],
                        "display_value": f"{market['safety_margin_pct']:.1f}%",
                        "kind": "safety_margin_pct",
                        "tone": "pos"
                        if market["safety_margin_pct"] >= 0
                        else "warn",
                    },
                    {
                        "key": "percentile",
                        "label": "估值历史分位",
                        "value": valuation["percentile"],
                        "display_value": f"{valuation['percentile']:.0f}%",
                        "kind": "percentile",
                        "tone": "info",
                    },
                    {
                        "key": "dividend",
                        "label": "股息吸引力",
                        "value": round(score, 1),
                        "display_value": (
                            f"{score:.0f}%"
                            if dividend_score is not None
                            else "待评"
                        ),
                        "kind": "score_0_100",
                        "tone": "acc" if score >= 50 else "warn",
                        "status": dividend_status,
                    },
                    {
                        "key": "certainty",
                        "label": "估值确定性",
                        "value": market["certainty"],
                        "display_value": f"{market['certainty']:.0f}%",
                        "kind": "certainty",
                        "tone": "info",
                    },
                ],
            }
        ],
    }


def _business_section(judgment: dict[str, Any]) -> dict[str, Any]:
    analysis = judgment.get("business_analysis") or {}
    if not analysis:
        raise ValueError("business_analysis is required for the business section")
    business = _clean_narrative(
        str(
            analysis.get("business")
            or judgment.get("conclusion", {}).get("thesis")
            or ""
        )
    )
    profit_logic = _clean_narrative(
        str(
            analysis.get("profit_logic")
            or judgment.get("path_decision", {}).get("reason")
            or ""
        )
    )
    moat = _clean_narrative(
        str(
            analysis.get("moat")
            or judgment.get("quality_judgment", {}).get("moat")
            or ""
        )
    )
    if not business or not profit_logic or not moat:
        raise ValueError(
            "business_analysis must provide business, profit logic and moat"
        )
    business_lines = [
        {
            "name": _clean_narrative(str(item.get("name") or "")),
            "description": _clean_narrative(
                str(item.get("description") or "")
            ),
        }
        for item in analysis.get("business_lines", [])
        if isinstance(item, dict)
    ] or [{"name": "核心业务", "description": business}]
    profit_drivers = [
        _clean_narrative(str(item))
        for item in analysis.get("profit_drivers", [])
        if str(item).strip()
    ] or [profit_logic]
    moat_factors = [
        {
            "name": _clean_narrative(str(item.get("name") or "")),
            "assessment": _clean_narrative(
                str(item.get("assessment") or "")
            ),
            "durability": str(item.get("durability") or "待验证"),
        }
        for item in analysis.get("moat_factors", [])
        if isinstance(item, dict)
    ] or [
        {
            "name": "护城河",
            "assessment": moat,
            "durability": "待验证",
        }
    ]
    moat_constraints = [
        _clean_narrative(str(item))
        for item in analysis.get("moat_constraints", [])
        if str(item).strip()
    ] or ["护城河强度仍需后续经营证据验证。"]
    return {
        "id": "business",
        "role": "business",
        "title": "公司业务与护城河",
        "market": "common",
        "blocks": [
            {"type": "paragraph", "text": business},
            {"type": "heading", "level": 3, "text": "主要业务"},
            {
                "type": "table",
                "variant": "comparison",
                "columns": [
                    {"key": "name", "label": "业务", "role": "label"},
                    {
                        "key": "description",
                        "label": "业务内容",
                        "role": "note",
                    },
                ],
                "rows": business_lines,
            },
            {"type": "heading", "level": 3, "text": "怎么赚钱"},
            {
                "type": "callout",
                "tone": "info",
                "title": "利润逻辑",
                "body": profit_logic,
            },
            {"type": "bullets", "items": profit_drivers},
            {"type": "heading", "level": 3, "text": "护城河在哪里"},
            {
                "type": "callout",
                "tone": "pos",
                "title": "护城河概述",
                "body": moat,
            },
            {
                "type": "table",
                "variant": "comparison",
                "columns": [
                    {
                        "key": "name",
                        "label": "来源",
                        "role": "label",
                    },
                    {
                        "key": "assessment",
                        "label": "判断",
                        "role": "assessment",
                    },
                    {
                        "key": "durability",
                        "label": "耐久性",
                        "role": "status",
                    },
                ],
                "rows": moat_factors,
            },
            {
                "type": "callout",
                "tone": "warn",
                "title": "护城河边界与风险",
                "body": "\n".join(f"• {item}" for item in moat_constraints),
            },
        ],
    }


def _quality_section(
    card: dict[str, Any],
    judgment: dict[str, Any],
    packet: dict[str, Any],
) -> dict[str, Any]:
    del judgment
    scored = score_quality_profile(
        packet,
        path=str(card["path"]),
        industry=str(card.get("industry") or ""),
    )
    return {
        "id": "quality",
        "role": "quality",
        "title": "标的质地",
        "market": "common",
        "blocks": [
            {
                "type": "quality_radar",
                "profile": scored["profile_label"],
                "status": scored["status"],
                "score": scored["score"],
                "summary": scored.get("summary") or "质量评分待补",
                "dimensions": scored["dimensions"],
                "rating": scored["rating"],
                "label": scored["label"],
                "missing_inputs": scored["missing_inputs"],
                "formula_version": scored["formula_version"],
            }
        ],
    }


def _cycle_section(
    card: dict[str, Any],
    judgment: dict[str, Any],
    model_results: list[dict[str, Any]],
) -> dict[str, Any]:
    industry = str(card.get("industry") or "")
    stage = str(card.get("cycle_stage") or "")
    path = str(card.get("path") or "")
    position = _number_or_none(card.get("cycle_position"))
    path_text, valuation_boundary = {
        "financial": (
            "金融行业已经进入成熟期，增长更多来自存量客户经营、资本效率、"
            "资产质量和负债成本，而不是行业总量扩张。",
            "这个阶段不适合套用高增长模型。净资产和持续 ROE 更能稳定反映价值创造，"
            "因此本次使用 PB-ROE，并重点检查 ROE 假设、必要回报率和账面净资产。",
        ),
        "cyclical": (
            "周期行业处在不同供需阶段时，利润可能大幅偏离常态水平。",
            "本次需要先判断周期位置，再使用正常化盈利和合理倍数，"
            "避免用周期高点的利润直接推出过高价值。",
        ),
        "stable": (
            "成熟稳定行业的增长通常接近长期经济增速，竞争格局和现金流更稳定。",
            "本次更关注稳定盈利、分红能力和可持续增长，"
            "估值结果对长期增长和必要回报率假设较敏感。",
        ),
        "etf": (
            "ETF 的价值来自底层指数和成分资产，而不是单一公司的经营。",
            "本次重点判断指数估值、成分质量、跟踪误差和流动性，"
            "避免把短期价格波动误认为组合基本面变化。",
        ),
    }.get(
        path,
        (
            "行业阶段会影响增长、利润率和合理估值倍数。",
            "本次根据资产特征选择估值方法，并持续检查行业阶段是否改变核心假设。",
        ),
    )
    reason = (
        _clean_narrative(str(judgment.get("path_decision", {}).get("reason") or ""))
    )
    primary_model_id = _fallback_model_id(model_results, "A")
    primary_model = MODEL_GUIDES.get(primary_model_id)
    primary_model_label = (
        primary_model.display_name
        if primary_model is not None
        else primary_model_id.replace("_", " ").title()
    )
    blocks: list[dict[str, Any]] = [
        {"type": "industry_lifecycle", "stage": stage},
        {
            "type": "paragraph",
            "text": (
                f"{industry}处于{stage}。"
                f"{_stage_description(stage)}"
            ),
        },
    ]
    if path == "cyclical" and position is not None:
        phase, direction, phase_label = _cycle_phase(position)
        blocks.extend(
            [
                {
                    "type": "metric_cards",
                    "items": [
                        {
                            "label": "行业生命周期",
                            "value": stage,
                            "detail": "用于约束长期增长和估值路径。",
                        },
                        {
                            "label": "景气周期位置",
                            "value": f"{position:.0f}/100",
                            "detail": "0→25 上行，25→75 回落，50 为高位回落半程。",
                        },
                        {
                            "label": "当前阶段",
                            "value": phase_label,
                            "detail": f"周期方向为{'上行' if direction == 'up' else '下行'}。",
                        },
                        {
                            "label": "估值路径",
                            "value": primary_model_label,
                            "detail": "周期利润不直接按高点年化外推。",
                        },
                    ],
                },
                {
                    "type": "industry_cycle",
                    "position": position,
                    "phase": phase,
                    "direction": direction,
                },
                {
                    "type": "bullets",
                    "items": [
                        (
                            f"景气位置 {position:.0f}/100 是分析判断输入，"
                            f"映射为{phase_label}、方向{'上行' if direction == 'up' else '下行'}；"
                            "不是行情走势或库存数据的事后拟合。"
                        ),
                        (
                            "周期分析先看利润是否偏离常态，再看资产负债安全垫；"
                            f"本次估值路径为 {primary_model_label}。"
                        ),
                    ],
                },
            ]
        )
    blocks.extend(
        [
            {"type": "paragraph", "text": path_text},
            {
                "type": "paragraph",
                "text": (
                    f"{valuation_boundary}"
                    + (f" 本次选择该路径的判断依据是：{reason}" if reason else "")
                ),
            },
        ]
    )
    return {
        "id": "cycle",
        "role": "cycle",
        "title": "产业周期与市场结构",
        "market": "common",
        "blocks": blocks,
    }


def _valuation_section(
    *,
    card: dict[str, Any],
    packet: dict[str, Any],
    judgment: dict[str, Any],
    market: dict[str, Any],
    model_results: list[dict[str, Any]],
    facts_by_id: dict[str, dict[str, Any]],
    snapshots: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    market_name = str(market["market"])
    selection = judgment.get("model_selection") or []
    model_id = (
        str(selection[0]["model_id"])
        if selection
        else _fallback_model_id(model_results, market_name)
    )
    result = _model_result(model_results, model_id, market_name)
    guide = MODEL_GUIDES.get(model_id)
    definition = MODEL_REGISTRY.get(model_id)
    if result is None or guide is None or definition is None:
        raise ValueError(f"cannot build valuation walkthrough for {model_id}@{market_name}")
    inputs = []
    assumptions = {
        str(item["key"]): item
        for item in judgment.get("assumptions", [])
    }
    input_values = result.get("input_values", {})
    ordered_keys = [
        key for key in guide.input_labels if key in input_values
    ] + sorted(key for key in input_values if key not in guide.input_labels)
    for key in ordered_keys:
        value = input_values[key]
        ref = str(result.get("input_refs", {}).get(key) or "")
        evidence = _evidence(
            ref,
            facts_by_id,
            snapshots,
            fallback_label=str(guide.input_labels.get(key, key)),
            assumptions=assumptions,
        )
        if (
            evidence.get("kind") == "fact"
            and guide.input_explanations.get(key)
        ):
            evidence["basis"] = guide.input_explanations[key]
        inputs.append(
            {
                "key": key,
                "label": guide.input_labels.get(key, _humanize(key)),
                "display_value": _display_value(value, key),
                "kind": _input_kind(ref),
                "evidence": evidence,
            }
        )
    steps = []
    for key, label in guide.result_labels.items():
        value = result.get("outputs", {}).get(key)
        if isinstance(value, (int, float)):
            steps.append(
                {
                    "label": f"计算{label}",
                    "expression": _output_expression(
                        model_id,
                        key,
                        input_values,
                        result.get("outputs", {}),
                    ),
                    "result": _display_output(model_id, key, value),
                }
            )
    current = float(market["price"])
    low = float(market["fair_low"])
    mid = float(market["fair_mid"])
    high = float(market["fair_high"])
    zone = _price_zone(current, low, high)
    chart_min, chart_max = _price_chart_bounds(
        current=current,
        low=low,
        mid=mid,
        high=high,
    )
    currency = str(market["currency"])
    return {
        "id": f"valuation-{market_name.lower()}",
        "role": "valuation",
        "title": "估值逻辑",
        "market": market_name,
        "blocks": [
            {
                "type": "valuation_walkthrough",
                "primary_model": {
                    "guide_id": model_id,
                    "display_name": guide.display_name,
                    "intro": (
                        f"{card['name']}属于{card.get('industry') or '该类资产'}，"
                        f"{guide.approach}"
                    ),
                    "guide": guide.explanation,
                    "inputs": inputs,
                    "formula": {
                        "latex": definition.formula.latex.strip("$"),
                        "legend": guide.formula_legend or guide.input_labels,
                        "explanation": (
                            guide.formula_explanation or guide.explanation
                        ),
                    },
                    "steps": steps,
                },
                "range": {
                    "currency": currency,
                    "current_price": current,
                    "fair_low": low,
                    "fair_mid": mid,
                    "fair_high": high,
                    "zone": zone,
                    "conclusion": (
                        f"合理区间为 {currency} {low:.2f}–{high:.2f}，"
                        f"当前价 {current:.2f}，{zone}。"
                    ),
                },
            },
            {
                "type": "range_position",
                "market": market_name,
                "currency": currency,
                "min": chart_min,
                "fair_low": low,
                "fair_mid": mid,
                "fair_high": high,
                "max": chart_max,
                "current_price": current,
                "scenarios": [
                    {"key": "conservative", "label": "保守", "price": low},
                    {"key": "base", "label": "中性", "price": mid},
                    {"key": "optimistic", "label": "乐观", "price": high},
                ],
            },
        ],
    }


def _price_chart_bounds(
    *,
    current: float,
    low: float,
    mid: float,
    high: float,
) -> tuple[float, float]:
    domain_low = min(current, low)
    domain_high = max(current, high)
    domain_span = domain_high - domain_low
    if domain_span <= 0:
        domain_span = max(abs(mid), abs(current), 1.0) * 0.10
    padding = domain_span * 0.10
    return (
        max(0.0, domain_low - padding),
        domain_high + padding,
    )


def _cross_market_section(
    card: dict[str, Any],
    judgment: dict[str, Any],
    model_results: list[dict[str, Any]],
    packet: dict[str, Any],
) -> dict[str, Any]:
    del judgment, model_results
    market_a = next(item for item in card["markets"] if item["market"] == "A")
    market_h = next(item for item in card["markets"] if item["market"] == "H")
    facts = {
        str(item["metric_code"]): item
        for item in packet.get("facts", [])
    }
    fx = _fact_value(facts, "macro.hkd_cny")
    required_facts = {
        "A/H 历史溢价中位数": _fact_value(
            facts,
            "ah.premium_median_pct",
        ),
        "A/H 历史溢价下四分位": _fact_value(
            facts,
            "ah.premium_p25_pct",
        ),
        "A/H 历史溢价上四分位": _fact_value(
            facts,
            "ah.premium_p75_pct",
        ),
        "A/H 历史分位": _fact_value(facts, "ah.premium_percentile"),
        "恒生 AH 溢价指数": _fact_value(facts, "ah.premium_index"),
        "中国 10 年期利率": _fact_value(facts, "macro.rf_cny"),
        "美国 10 年期利率": _fact_value(facts, "macro.rf_usd"),
        "HKD/CNY": fx,
    }
    missing = [label for label, value in required_facts.items() if value is None]
    if missing:
        return _cross_market_unavailable(
            "缺少 A/H 结构性溢价数据："
            + "、".join(missing)
            + "。当前只保留名义比价，不计算结构性合理溢价。"
        )

    tax_a = INDIVIDUAL_DIVIDEND_TAX_RATE_A
    tax_h = INDIVIDUAL_DIVIDEND_TAX_RATE_H

    price_a = float(market_a["price"])
    price_h = float(market_h["price"])
    assert fx is not None
    h_in_cny = price_h * fx
    nominal_premium = (price_a / h_in_cny - 1) * 100
    direction = "溢价" if nominal_premium >= 0 else "折价"
    tax_effect = (
        (1 - tax_a / 100) / (1 - tax_h / 100) - 1
    ) * 100
    rf_cny = _fact_value(facts, "macro.rf_cny")
    rf_usd = _fact_value(facts, "macro.rf_usd")
    assert rf_cny is not None and rf_usd is not None
    rate_spread = rf_usd - rf_cny
    discount_low = rate_spread * 5
    discount_mid = rate_spread * 7.5
    discount_high = rate_spread * 10
    structural_premium = _fact_value(
        facts,
        "ah.premium_median_pct",
    )
    structural_low = _fact_value(facts, "ah.premium_p25_pct")
    structural_high = _fact_value(facts, "ah.premium_p75_pct")
    assert (
        structural_premium is not None
        and structural_low is not None
        and structural_high is not None
    )
    market_structure = structural_premium - tax_effect - discount_mid
    residual = nominal_premium - structural_premium
    contributions = [
        round(tax_effect, 2),
        round(discount_mid, 2),
        round(market_structure, 2),
        round(residual, 2),
    ]
    contributions[-1] = round(
        nominal_premium - sum(contributions[:-1]),
        2,
    )
    shares = _premium_shares(*contributions)
    percentile = _fact_value(facts, "ah.premium_percentile")
    index_value = _fact_value(facts, "ah.premium_index")
    sample_size = _fact_value(facts, "ah.premium_sample_size")
    free_float_a = _fact_value(facts, "ah.free_float_ratio_a")
    h_share_ratio = _fact_value(facts, "ah.h_share_ratio")
    assert percentile is not None and index_value is not None

    return {
        "id": "cross-market",
        "role": "cross_market",
        "title": "跨市场与溢价",
        "market": "common",
        "blocks": [
            {
                "type": "metric_cards",
                "items": [
                    {
                        "label": "A/H 名义溢价",
                        "value": f"{nominal_premium:+.1f}%",
                        "detail": f"A 股相对 H 股{direction}。",
                    },
                    {
                        "label": "历史结构性区间",
                        "value": (
                            f"{structural_low:+.1f}% ~ "
                            f"{structural_high:+.1f}%"
                        ),
                        "detail": (
                            f"中位 {structural_premium:+.1f}%；"
                            + (
                                f"{sample_size:.0f} 个月样本"
                                if sample_size is not None
                                else "历史样本"
                            )
                            if sample_size is not None
                            else f"中位 {structural_premium:+.1f}%。"
                        ),
                    },
                    {
                        "label": "当前历史分位",
                        "value": f"{percentile:.1f}%",
                        "detail": "当前名义溢价在历史样本中的位置。",
                    },
                    {
                        "label": "恒生 AH 指数",
                        "value": f"{index_value:.2f}",
                        "detail": "市场整体溢价环境，不是个股残余。",
                    },
                ],
            },
            {
                "type": "cross_market_summary",
                "market_pair": ["A", "H"],
                "price_a": price_a,
                "price_h": price_h,
                "currency_a": market_a["currency"],
                "currency_h": market_h["currency"],
                "fx_hkd_cny": fx,
                "h_in_cny": h_in_cny,
                "premium_pct": nominal_premium,
                "status": "available",
                "summary": (
                    f"A 股 {price_a:.2f} 元，H 股 {price_h:.2f} 港元，"
                    f"全部转换为人民币后，A/H 名义{direction} "
                    f"{abs(nominal_premium):.1f}%。历史结构性溢价区间为 "
                    f"{structural_low:+.1f}% 至 {structural_high:+.1f}%，"
                    f"对应残余相对贵贱区间 "
                    f"{nominal_premium - structural_high:+.1f}% 至 "
                    f"{nominal_premium - structural_low:+.1f}%。"
                ),
            },
            {
                "type": "table",
                "variant": "comparison",
                "columns": [
                    {"key": "market", "label": "市场", "role": "label"},
                    {"key": "price", "label": "现价", "role": "value"},
                    {"key": "fair", "label": "合理中枢", "role": "value"},
                    {"key": "pb", "label": "PB", "role": "metric"},
                    {"key": "dividend", "label": "税后股息率", "role": "metric"},
                    {"key": "percentile", "label": "历史分位", "role": "metric"},
                ],
                "rows": [
                    _cross_market_market_row(market_a, "A 股"),
                    _cross_market_market_row(market_h, "H 股"),
                ],
            },
            {
                "type": "table",
                "variant": "comparison",
                "columns": [
                    {"key": "investor", "label": "投资者类型", "role": "label"},
                    {"key": "tax", "label": "A/H 税率", "role": "metric"},
                    {"key": "premium", "label": "税负等价比价", "role": "value"},
                ],
                "rows": [
                    {
                        "investor": "个人长期持有（本产品口径）",
                        "tax": f"{tax_a:.0f}% / {tax_h:.0f}%",
                        "premium": "+25.00%",
                    },
                ],
            },
            {
                "type": "table",
                "variant": "comparison",
                "columns": [
                    {"key": "metric", "label": "结构指标", "role": "metric"},
                    {"key": "value", "label": "当前取值", "role": "value"},
                    {"key": "basis", "label": "口径", "role": "note"},
                ],
                "rows": [
                    {
                        "metric": "股息税率",
                        "value": f"A {tax_a:.0f}% / H {tax_h:.0f}%",
                        "basis": (
                            "产品面向内地个人投资者：A 股长期持有 0%，"
                            "H 股按 20% 统一计算。"
                        ),
                    },
                    {
                        "metric": "中美 10 年期利差",
                        "value": f"{rate_spread:+.2f} 个百分点",
                        "basis": (
                            f"美国 {rf_usd:.2f}%，中国 {rf_cny:.2f}%。"
                        ),
                    },
                    {
                        "metric": "历史溢价样本",
                        "value": (
                            f"{sample_size:.0f} 个月"
                            if sample_size is not None
                            else "待补"
                        ),
                        "basis": "A/H 月收盘价按对应月份 HKD/CNY 换算后计算。",
                    },
                    {
                        "metric": "H 股价格折人民币",
                        "value": f"CNY {h_in_cny:.2f}",
                        "basis": f"HKD/CNY {fx:.4f}。",
                    },
                    *(
                        [
                            {
                                "metric": "A 股自由流通比例",
                                "value": f"{free_float_a:.2f}%",
                                "basis": "A 股可交易筹码占比。",
                            }
                        ]
                        if free_float_a is not None
                        else []
                    ),
                    *(
                        [
                            {
                                "metric": "H 股占总股本",
                                "value": f"{h_share_ratio:.2f}%",
                                "basis": "H 股可交易股份占比。",
                            }
                        ]
                        if h_share_ratio is not None
                        else []
                    ),
                ],
            },
            {
                "type": "table",
                "variant": "comparison",
                "columns": [
                    {"key": "factor", "label": "溢价因子", "role": "label"},
                    {"key": "share", "label": "占溢价 %", "role": "metric"},
                    {"key": "contribution", "label": "对应百分点", "role": "value"},
                    {"key": "basis", "label": "计算口径", "role": "note"},
                ],
                "rows": [
                    {
                        "factor": "股息税差",
                        "share": f"{shares[0]:.2f}%",
                        "contribution": f"{contributions[0]:+.2f}",
                        "basis": "(1 - A 股税率) / (1 - H 股税率) - 1。",
                    },
                    {
                        "factor": "贴现率差",
                        "share": f"{shares[1]:.2f}%",
                        "contribution": f"{contributions[1]:+.2f}",
                        "basis": (
                            f"中美 10 年期利差 × 7.5 年久期；"
                            f"5–10 年久期对应 {discount_low:+.1f}% 至 "
                            f"{discount_high:+.1f}%。"
                        ),
                    },
                    {
                        "factor": "市场分割与筹码",
                        "share": f"{shares[2]:.2f}%",
                        "contribution": f"{contributions[2]:+.2f}",
                        "basis": (
                            "历史结构性溢价中位扣除股息税差和贴现率差后的部分。"
                        ),
                    },
                    {
                        "factor": "残余（真实相对贵贱，区间）",
                        "share": f"{shares[3]:.2f}%",
                        "contribution": f"{contributions[3]:+.2f}",
                        "basis": (
                            "名义溢价减历史结构性区间："
                            f"{nominal_premium - structural_high:+.1f}% ~ "
                            f"{nominal_premium - structural_low:+.1f}%。"
                        ),
                    },
                ],
            },
            {
                "type": "premium_donut",
                "market_pair": ["A", "H"],
                "total_premium_pct": round(nominal_premium, 2),
                "items": [
                    {
                        "label": "股息税差",
                        "contribution_pct": contributions[0],
                        "share_pct": shares[0],
                        "tone": "blue",
                    },
                    {
                        "label": "贴现率差",
                        "contribution_pct": contributions[1],
                        "share_pct": shares[1],
                        "tone": "green",
                    },
                    {
                        "label": "市场分割与筹码",
                        "contribution_pct": contributions[2],
                        "share_pct": shares[2],
                        "tone": "gold",
                    },
                    {
                        "label": "残余（真实相对贵贱）",
                        "contribution_pct": contributions[3],
                        "share_pct": shares[3],
                        "tone": "red",
                    },
                ],
            },
            {
                "type": "callout",
                "tone": "info",
                "title": "跨市场校正结论",
                "body": (
                    f"结构性合理溢价采用历史中位 {structural_premium:+.1f}%，"
                    f"区间 {structural_low:+.1f}% 至 {structural_high:+.1f}%；"
                    f"其中股息税差 {contributions[0]:+.1f}、贴现率差 "
                    f"{contributions[1]:+.1f}、市场分割与筹码 "
                    f"{contributions[2]:+.1f}。只有残余 "
                    f"{nominal_premium - structural_high:+.1f}% 至 "
                    f"{nominal_premium - structural_low:+.1f}% 计入 "
                    "A 股相对贵或 H 股相对便宜，"
                    "不能把结构性折价重复计成安全边际。"
                ),
            },
        ],
    }


def _cross_market_unavailable(message: str) -> dict[str, Any]:
    return {
        "id": "cross-market",
        "role": "cross_market",
        "title": "跨市场与溢价",
        "market": "common",
        "blocks": [
            {
                "type": "cross_market_summary",
                "market_pair": ["A", "H"],
                "status": "unavailable",
                "summary": message,
            }
        ],
    }


def _fact_value(
    facts: dict[str, dict[str, Any]],
    metric_code: str,
) -> float | None:
    fact = facts.get(metric_code)
    value = fact.get("value") if fact is not None else None
    return float(value) if isinstance(value, (int, float)) else None


def _position_section(market: dict[str, Any]) -> dict[str, Any]:
    market_name = str(market["market"])
    current = float(market["price"])
    items = []
    weighted = 0.0
    for tier in market["position"]["tranches"]:
        allocation = float(tier["allocation_pct"])
        price = float(tier["price"])
        weighted += price * allocation / 100
        items.append(
            {
                **tier,
                "distance_pct": _percent_change(price, current),
                "allocation_pct": allocation,
            }
        )
    active = next((item for item in items if item["active"]), None)
    return {
        "id": f"position-{market_name.lower()}",
        "role": "position",
        "title": "仓位管理",
        "market": market_name,
        "blocks": [
            {
                "type": "position_tiers",
                "market": market_name,
                "items": market["position"]["tranches"],
            },
            {
                "type": "position_plan",
                "market": market_name,
                "currency": market["currency"],
                "current_price": current,
                "weighted_average_price": weighted,
                "items": items,
                "current_action": (
                    "当前价已触发第一档，可按计划开始分批买入。"
                    if active
                    else (
                        f"当前价 {current:.2f} 高于第一档 "
                        f"{items[0]['price']:.2f}，仓位计划尚未启动。"
                    )
                ),
            },
        ],
    }


def _return_section(market: dict[str, Any]) -> dict[str, Any]:
    expected = market["expected_return"]
    labels = {
        "dividend": "股息",
        "growth": "增长",
        "valuation": "估值修复",
        "fx": "汇率",
    }
    items = [
        {
            "source": key,
            "label": label,
            "value_pct": expected[key],
        }
        for key, label in labels.items()
    ]
    market_name = str(market["market"])
    return {
        "id": f"expected-return-{market_name.lower()}",
        "role": "expected_return",
        "title": "预期收益",
        "market": market_name,
        "blocks": [
            {
                "type": "return_stack",
                "market": market_name,
                "items": items,
                "total_pct": expected["total"],
            },
            {
                "type": "return_breakdown",
                "items": items,
                "total_pct": expected["total"],
            },
        ],
    }


def _risk_section(
    card: dict[str, Any],
    market: dict[str, Any],
    judgment: dict[str, Any],
) -> dict[str, Any]:
    assessment_flags = [
        {
            "scope": "common",
            "market": None,
            "title": RISK_FLAG_TITLES.get(
                str(flag.get("code") or ""),
                "补充风险",
            ),
            "severity": (
                "high"
                if flag["severity"] == "critical"
                else str(flag["severity"])
            ),
            "body": str(flag["label"]),
        }
        for flag in (card.get("risk_assessment") or {}).get("flags", [])
    ]
    narrative_items = [
        {
            "scope": "common",
            "market": None,
            "title": f"风险 {index}",
            "severity": "medium",
            "body": _clean_narrative(str(risk)),
        }
        for index, risk in enumerate(judgment["risks"], start=1)
    ]
    return {
        "id": f"risks-{str(market['market']).lower()}",
        "role": "risks",
        "title": "风险提示",
        "market": market["market"],
        "blocks": [
            {
                "type": "risk_cards",
                "items": [*assessment_flags, *narrative_items],
            }
        ],
    }


def _conclusion_section(
    *,
    card: dict[str, Any],
    market: dict[str, Any],
    judgment: dict[str, Any],
) -> dict[str, Any]:
    current = float(market["price"])
    fair_low = float(market["fair_low"])
    fair_high = float(market["fair_high"])
    mid = float(market["fair_mid"])
    first_tier = float(market["position"]["tranches"][0]["price"])
    discount = float(market["safety_margin_pct"])
    reasons = [
        f"合理中枢 {market['currency']} {mid:.2f}，当前价 {current:.2f}，"
        f"{'低于' if discount >= 0 else '高于'}中枢 {abs(discount):.1f}%。",
        (
            f"第一档触发价 {first_tier:.2f}，当前"
            f"{'已触发' if current <= first_tier else '尚未触发'}。"
        ),
        (
            "现价低于合理区间下沿。"
            if current < fair_low
            else "现价高于合理区间上沿。"
            if current > fair_high
            else "现价处于合理区间内。"
        ),
        (
            "质量分仅作为独立风险信息展示，不阻断本次估值。"
        ),
    ]
    risk = card.get("risk_assessment") or {}
    if risk.get("flags"):
        reasons.append(
            "当前置信度"
            + str((card.get("conclusion") or {}).get("confidence", {}).get("label") or "中")
            + "；"
            + "、".join(str(item["label"]) for item in risk["flags"][:2])
        )
    return {
        "id": f"conclusion-{str(market['market']).lower()}",
        "role": "conclusion",
        "title": "当前评价",
        "market": market["market"],
        "blocks": [
            {
                "type": "final_assessment",
                "verdict": str(market["verdict"]["label"]),
                "reasons": reasons,
                "next_action": _next_action(
                    card=card,
                    market=market,
                ),
            }
        ],
    }


def _next_action(
    *,
    card: dict[str, Any],
    market: dict[str, Any],
) -> str:
    risk = card.get("risk_assessment") or {}
    risk_codes = {
        str(item.get("code") or "")
        for item in risk.get("flags", [])
    }
    if risk_codes.intersection(
        {"delisting_warning", "negative_equity", "distress_valuation"}
    ):
        return (
            "存在退市、负净资产或持续经营重大风险，仅按困境回收情景评估；"
            "不执行普通分批买入计划。"
        )
    if "high_growth_unproven" in risk_codes:
        return (
            "处于高成长导入期且置信度低，先验证收入增长、利润路径、现金消耗和稀释，"
            "不以当前估值单独触发买入。"
        )
    current = float(market["price"])
    fair_low = float(market["fair_low"])
    fair_high = float(market["fair_high"])
    evidence = _confirmation_evidence(card)
    if current < fair_low:
        return (
            "现价已低于合理区间下沿，不再等待更低价格；"
            f"等待{evidence}确认未恶化后执行第一档。"
        )
    if current > fair_high:
        return (
            f"现价高于合理区间上沿，等待价格回到 {fair_low:.2f} 附近，"
            f"或{evidence}明显改善并上修合理区间。"
        )
    return (
        f"现价处于合理区间内，观察是否回落至 {fair_low:.2f} 附近；"
        f"若同时获得{evidence}确认，再执行第一档。"
    )


def _confirmation_evidence(card: dict[str, Any]) -> str:
    path = str(card.get("path") or "")
    industry = str(card.get("industry") or "")
    if path == "financial" and "银行" in industry:
        return "资产质量、净息差和资本充足率"
    if path == "financial" and "保险" in industry:
        return "新业务价值、投资收益和偿付能力"
    if path == "financial":
        return "成交活跃度、投行业务和资本回报"
    if path == "cyclical":
        return "商品价格、产量、单位成本和经营现金流"
    if path == "etf":
        return "指数估值、跟踪误差和流动性"
    return "收入、毛利率和经营现金流"


def _clean_narrative(value: str) -> str:
    cleaned = re.sub(
        r"[（(][^（）()]*(?:公开业务事实|业务事实|公司公开)[^）)]*[）)]",
        "",
        value.replace("packet", "本次数据").replace("financial", "金融"),
    )
    cleaned = re.sub(
        r"[。；]?\s*(?:证据|依据)\s*[:：]\s*"
        r"(?:(?:fact|macro|quote|attempt|snap|model|assumption|parameter):"
        r"[A-Za-z0-9_.@:/-]+(?:\s*[、,，]\s*)?)+[。；]?",
        "。",
        cleaned,
    )
    cleaned = re.sub(
        r"[（(]\s*(?:(?:fact|macro|quote|attempt|snap|model|assumption|parameter):"
        r"[A-Za-z0-9_.@:/-]+(?:\s*[、,，]\s*)?)+[）)]",
        "",
        cleaned,
    )
    cleaned = re.sub(r"。{2,}", "。", cleaned)
    cleaned = re.sub(r"[（(]\s*[。；，,;]*\s*[）)]", "", cleaned)
    cleaned = re.sub(
        r"[（(]\s*证据[:：][^）)]*[）)]",
        "",
        cleaned,
    )
    cleaned = re.sub(
        r"\s*evidence_refs\s*[:：]\s*[^。\n]+",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = (
        cleaned.replace("内联证据显示", "现有数据显示")
        .replace("证据显示", "数据显示")
        .replace("现有证据", "现有数据")
    )
    return cleaned.strip()


def _model_result(
    model_results: list[dict[str, Any]],
    model_id: str,
    market: str,
) -> dict[str, Any] | None:
    exact = next(
        (
            result
            for result in model_results
            if result.get("model_id") == model_id
            and result.get("market") == market
        ),
        None,
    )
    if exact is not None:
        return exact
    return next(
        (
            result
            for result in model_results
            if result.get("model_id") == model_id
            and result.get("market") is None
        ),
        None,
    )


def _fallback_model_id(model_results: list[dict[str, Any]], market: str) -> str:
    preferred = (
        "distress_recovery",
        "growth_scenario",
        "pb_roe",
        "pev_sensitivity",
        "normalized_earnings_pe",
        "gordon_reverse",
        "peg",
        "constituent_pb_harmonic",
        "nav_premium_discount",
        "index_percentile",
    )
    for model_id in preferred:
        if _model_result(model_results, model_id, market) is not None:
            return model_id
    raise ValueError("no primary valuation model result")


def _evidence(
    ref: str,
    facts_by_id: dict[str, dict[str, Any]],
    snapshots: dict[str, dict[str, Any]],
    *,
    fallback_label: str,
    assumptions: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if ref.startswith("assumption:") and assumptions:
        assumption = assumptions.get(ref.split(":", 1)[1])
        if assumption is not None:
            return {
                "kind": "assumption",
                "source_label": "分析假设",
                "provider_label": "",
                "basis": str(
                    assumption.get("reason")
                    or fallback_label
                ),
                "refs": [
                    ref,
                    *[
                        str(item)
                        for item in assumption.get("evidence_refs", [])
                    ],
                ],
            }
    fact = facts_by_id.get(ref)
    if fact is None:
        return {
            "kind": "assumption" if ref.startswith("assumption:") else "derived",
            "source_label": "分析假设" if ref.startswith("assumption:") else "模型输入",
            "provider_label": "",
            "basis": fallback_label,
            "refs": [ref] if ref else [],
        }
    snapshot = snapshots.get(str(fact.get("source_snapshot_id") or ""), {})
    provider = str(snapshot.get("provider") or "")
    as_of = str(fact.get("period_end") or fact.get("observed_at") or "")
    return {
        "kind": "fact",
        "source_label": _source_period(as_of),
        "provider_label": PROVIDER_LABELS.get(provider, provider),
        "basis": fallback_label,
        "refs": [ref],
    }


def _input_kind(ref: str) -> str:
    if ref.startswith(("fact:", "quote:", "macro:")):
        return "fact"
    if ref.startswith("assumption:"):
        return "assumption"
    return "derived"


def _display_value(value: Any, key: str) -> str:
    if not isinstance(value, (int, float)):
        return str(value)
    if key in {
        "liquidation_recovery_pct",
        "market_discount",
        "survival_probability_low",
        "survival_probability_mid",
        "survival_probability_high",
    }:
        return f"{float(value) * 100:.1f}%"
    if any(item in key for item in ("roe", "growth", "required", "pct", "yield")):
        return f"{float(value):.2f}%"
    if "share" in key or "price" in key or "dividend" in key or key in {"eps", "nav"}:
        return f"{float(value):.2f}"
    return f"{float(value):.2f}"


def _display_output(model_id: str, key: str, value: float) -> str:
    if key == "fair_pb":
        return f"{value:.3f}x"
    if "price" in key or key in {"fair_value", "fair_price"}:
        return f"{value:.2f}"
    if "pb" in key or "pe" in key or key in {"current_peg"}:
        return f"{value:.2f}x"
    if "pct" in key or "growth" in key or "coverage" in key or "percentile" in key:
        return f"{value:.1f}%"
    return f"{value:.2f}"


def _output_expression(
    model_id: str,
    key: str,
    inputs: dict[str, Any],
    outputs: dict[str, Any],
) -> str:
    roe = _pct(inputs.get("roe"))
    growth = _pct(inputs.get("growth"))
    required = _pct(inputs.get("required_return"))
    bps = _plain(inputs.get("book_value_per_share"))
    fair_pb = _multiple(outputs.get("fair_pb"))
    if model_id == "pb_roe":
        if key == "fair_pb":
            return f"({roe} - {growth}) / ({required} - {growth})"
        if key == "fair_price":
            return f"{fair_pb} × {bps}"
    expressions = {
        ("pev_sensitivity", "fair_price_low"): "每股内含价值 × 保守 P/EV",
        ("pev_sensitivity", "fair_price_mid"): "每股内含价值 × 中性 P/EV",
        ("pev_sensitivity", "fair_price_high"): "每股内含价值 × 乐观 P/EV",
        ("normalized_earnings_pe", "fair_price_mid"): "正常化 EPS × 中性合理 PE",
        (
            "gordon_reverse",
            "fair_value",
        ): "当期股息 × (1 - 股息税率) × (1 + 长期增长) / (必要回报率 - 长期增长)",
        (
            "gordon_reverse",
            "implied_growth",
        ): "(当前股价 × 必要回报率 - 税后当期股息) / (当前股价 + 税后当期股息)",
        ("peg", "fair_price"): "EPS × 目标 PEG × 盈利增速",
        ("growth_scenario", "fair_price_mid"): (
            "近四季收入 / (归母净资产 / 每股净资产) × 中性销售倍数"
        ),
        ("distress_recovery", "fair_price_mid"): (
            "每股净资产 × [存活概率 × 持续经营 PB + (1 - 存活概率) × 清算回收率]"
            " × (1 - 市场折价)"
        ),
        ("nav_premium_discount", "premium_discount_pct"): "(市价 - NAV) / NAV",
        ("index_percentile", "percentile"): "低于等于当前值的历史样本占比",
    }
    return expressions.get((model_id, key), _humanize(key))


def _pct(value: Any) -> str:
    return f"{float(value):.2f}%" if isinstance(value, (int, float)) else "—"


def _plain(value: Any) -> str:
    return f"{float(value):.2f}" if isinstance(value, (int, float)) else "—"


def _multiple(value: Any) -> str:
    return f"{float(value):.3f}x" if isinstance(value, (int, float)) else "—"


def _price_zone(current: float, low: float, high: float) -> str:
    if current < low:
        return "低于合理区间"
    if current > high:
        return "高于合理区间"
    return "处于合理区间"


def _cycle_phase(position: float) -> tuple[str, str, str]:
    if position < 25:
        return "recovery", "up", "低谷回暖"
    if position < 50:
        return "upswing", "up", "景气上行"
    if position < 75:
        return "pullback", "down", "高位回落"
    return "downswing", "down", "下行探底"


def _premium_shares(*contributions: float) -> list[float]:
    weights = [abs(value) for value in contributions]
    total = sum(weights)
    if total <= 1e-9:
        equal = round(100.0 / len(weights), 2)
        return [equal] * (len(weights) - 1) + [
            round(100.0 - equal * (len(weights) - 1), 2)
        ]
    shares = [round(weight / total * 100, 2) for weight in weights]
    shares[-1] = round(100.0 - sum(shares[:-1]), 2)
    return shares


def _optional_percent(value: float | None) -> str:
    return f"{value:.2f}%" if value is not None else "待补"


def _cross_market_market_row(
    market: dict[str, Any],
    label: str,
) -> dict[str, str]:
    valuation = market.get("valuation", {})
    currency = str(market.get("currency") or "")
    percentile = _number_or_none(valuation.get("percentile"))
    return {
        "market": label,
        "price": f"{currency} {float(market['price']):.2f}",
        "fair": f"{currency} {float(market['fair_mid']):.2f}",
        "pb": _optional_multiple(valuation.get("pb")),
        "dividend": _optional_percent(
            _number_or_none(valuation.get("dividend_yield_after_tax"))
        ),
        "percentile": _optional_percent(percentile) if percentile is not None else "待补",
    }


def _optional_multiple(value: Any) -> str:
    number = _number_or_none(value)
    return f"{number:.2f}x" if number is not None else "待补"


def _stage_description(stage: str) -> str:
    return {
        "导入/爆发期": "行业增长速度快，竞争格局和长期利润率仍在形成。",
        "平台增长期": "行业需求仍在扩张，龙头企业的规模和渠道优势开始显现。",
        "成熟期": "行业增长趋于稳定，竞争更多集中在效率、成本和客户结构。",
        "衰退期": "行业需求收缩，估值需要更保守地处理盈利和资产。",
    }.get(stage, "行业阶段会影响增长假设和合理估值倍数。")


def _certainty_label(value: float) -> str:
    if value >= 70:
        return "较高"
    if value >= 45:
        return "中等"
    return "较低"


def _quality_label(key: str) -> str:
    return {
        "profit_cash_quality": "利润现金含量",
        "balance_sheet": "资产负债表",
        "roe": "ROE 水平",
        "moat": "护城河强度",
        "survival": "生存能力",
    }.get(key, key)


def _source_period(value: str) -> str:
    try:
        parsed = date.fromisoformat(value[:10])
    except ValueError:
        return value or "公开数据"
    return f"{parsed.year} 年 {parsed.month} 月数据"


def _humanize(value: str) -> str:
    return (
        value.replace("_", " ")
        .replace("pct", "%")
        .strip()
        .capitalize()
    )


def _number_or_none(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) else None


def _percent_change(value: float, base: float) -> float:
    return (value / base - 1) * 100 if base else 0.0
