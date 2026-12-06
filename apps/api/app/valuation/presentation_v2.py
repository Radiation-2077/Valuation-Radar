from __future__ import annotations

import re
from datetime import date
from typing import Any

from app.domain.bank_quality import score_bank_quality
from app.valuation.presentation_guides import MODEL_GUIDES
from app.valuation.registry import MODEL_REGISTRY

PROVIDER_LABELS = {
    "eastmoney": "东方财富",
    "tencent": "腾讯行情",
    "sina": "新浪行情",
    "frankfurter": "Frankfurter",
    "fred": "FRED",
    "chinabond": "中国债券信息网",
}

BANK_QUALITY_DIMENSIONS = (
    ("asset_quality", "资产质量"),
    ("capital_and_provisions", "资本与拨备"),
    ("profitability", "盈利能力"),
    ("funding_and_liquidity", "负债与流动性"),
    ("franchise", "客户基础与特许经营"),
)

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
    sections.append(_quality_section(card, judgment, packet))
    sections.append(_cycle_section(card, judgment))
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
    if {"A", "H"}.issubset({str(item["market"]) for item in markets}):
        sections.append(_cross_market_section(card))
    for market in markets:
        sections.append(_position_section(market))
    for market in markets:
        sections.append(_return_section(market))
    for market in markets:
        sections.append(_risk_section(market, judgment))
    for market in markets:
        sections.append(
            _conclusion_section(
                card=card,
                market=market,
                judgment=judgment,
                quality_status=_quality_status(card, packet),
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
                        "display_value": f"{score:.0f}%",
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


def _quality_section(
    card: dict[str, Any],
    judgment: dict[str, Any],
    packet: dict[str, Any],
) -> dict[str, Any]:
    quality = judgment["quality_judgment"]
    bank = card["path"] == "financial" and "银行" in str(card.get("industry") or "")
    if bank:
        scored = score_bank_quality(packet)
        dimensions = scored["dimensions"]
        status = scored["status"]
        score = scored["score"]
        profile_label = scored["profile_label"]
        summary = scored["gate_reason"]
    else:
        dimensions = []
        for item in quality["dimensions"]:
            dimensions.append(
                {
                    "key": str(item["key"]),
                    "label": _quality_label(str(item["key"])),
                    "score": float(item["score"]),
                    "status": "rated",
                    "assessment": str(item["assessment"]),
                    "missing_inputs": [],
                }
            )
        status = "rated"
        score = float(quality["score"])
        profile_label = "综合"
        summary = "质量评分来自当前证据和固定评分模板。"
    return {
        "id": "quality",
        "role": "quality",
        "title": "标的质地",
        "market": "common",
        "blocks": [
            {
                "type": "quality_radar",
                "profile": profile_label,
                "status": status,
                "score": score,
                "summary": summary,
                "dimensions": dimensions,
                **(
                    {
                        "rating": scored["rating"],
                        "label": scored["label"],
                        "gate_pass": scored["gate_pass"],
                        "gate_reason": scored["gate_reason"],
                        "missing_inputs": scored["missing_inputs"],
                        "formula_version": scored["formula_version"],
                    }
                    if bank
                    else {}
                ),
            }
        ],
    }


def _cycle_section(
    card: dict[str, Any],
    judgment: dict[str, Any],
) -> dict[str, Any]:
    industry = str(card.get("industry") or "")
    stage = str(card.get("cycle_stage") or "")
    path = str(card.get("path") or "")
    path_text, valuation_boundary = {
        "financial": (
            "银行已经进入成熟期，收入增长更多来自存量客户经营、净息差、"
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
        str(judgment.get("path_decision", {}).get("reason") or "")
        .replace("packet", "本次数据")
        .replace("financial", "金融")
    )
    return {
        "id": "cycle",
        "role": "cycle",
        "title": "产业周期与市场结构",
        "market": "common",
        "blocks": [
            {"type": "industry_lifecycle", "stage": stage},
            {
                "type": "paragraph",
                "text": (
                    f"{industry}处于{stage}。"
                    f"{_stage_description(stage)}"
                ),
            },
            {
                "type": "paragraph",
                "text": path_text,
            },
            {
                "type": "paragraph",
                "text": (
                    f"{valuation_boundary}"
                    + (f" 本次选择该路径的判断依据是：{reason}" if reason else "")
                ),
            },
        ],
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
    span = high - low
    chart_min = low - span * 0.10
    chart_max = high + span * 0.10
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


def _cross_market_section(card: dict[str, Any]) -> dict[str, Any]:
    market_a = next(item for item in card["markets"] if item["market"] == "A")
    market_h = next(item for item in card["markets"] if item["market"] == "H")
    fx = card.get("macro", {}).get("hkd_cny")
    if not isinstance(fx, (int, float)):
        return {
            "id": "cross-market",
            "role": "cross_market",
            "title": "跨市场",
            "market": "common",
            "blocks": [
                {
                    "type": "cross_market_summary",
                    "status": "unavailable",
                    "market_pair": ["A", "H"],
                    "summary": (
                        "当前缺少同一时点的港元兑人民币汇率，"
                        "暂时无法计算 A/H 溢价。A、H 两地的估值仍分别展示。"
                    ),
                }
            ],
        }
    price_a = float(market_a["price"])
    price_h = float(market_h["price"])
    h_in_cny = price_h * float(fx)
    premium = (price_a / h_in_cny - 1) * 100
    direction = "溢价" if premium >= 0 else "折价"
    return {
        "id": "cross-market",
        "role": "cross_market",
        "title": "跨市场",
        "market": "common",
        "blocks": [
            {
                "type": "cross_market_summary",
                "market_pair": ["A", "H"],
                "price_a": price_a,
                "price_h": price_h,
                "currency_a": market_a["currency"],
                "currency_h": market_h["currency"],
                "fx_hkd_cny": float(fx),
                "h_in_cny": h_in_cny,
                "premium_pct": premium,
                "status": "available",
                "summary": (
                    f"A 股 {price_a:.2f} 元，H 股 {price_h:.2f} 港元，"
                    f"折算人民币约 {h_in_cny:.2f} 元；"
                    f"A 股相对 H 股名义{direction} {abs(premium):.1f}%。"
                ),
            }
        ],
    }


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


def _risk_section(market: dict[str, Any], judgment: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": f"risks-{str(market['market']).lower()}",
        "role": "risks",
        "title": "风险提示",
        "market": market["market"],
        "blocks": [
            {
                "type": "risk_cards",
                "items": [
                    {
                        "scope": "common",
                        "market": None,
                        "title": f"风险 {index}",
                        "severity": "medium",
                        "body": _clean_narrative(str(risk)),
                    }
                    for index, risk in enumerate(judgment["risks"], start=1)
                ],
            }
        ],
    }


def _conclusion_section(
    *,
    card: dict[str, Any],
    market: dict[str, Any],
    judgment: dict[str, Any],
    quality_status: str,
) -> dict[str, Any]:
    current = float(market["price"])
    mid = float(market["fair_mid"])
    first_tier = float(market["position"]["tranches"][0]["price"])
    discount = (mid - current) / mid * 100
    reasons = [
        f"合理中枢 {market['currency']} {mid:.2f}，当前价 {current:.2f}，"
        f"{'低于' if discount >= 0 else '高于'}中枢 {abs(discount):.1f}%。",
        (
            f"第一档触发价 {first_tier:.2f}，当前"
            f"{'已触发' if current <= first_tier else '尚未触发'}。"
        ),
        (
            "银行质量评分待补，当前不支持提高评价。"
            if quality_status == "unrated"
            else "质量评分已形成，可结合估值位置判断。"
        ),
    ]
    return {
        "id": f"conclusion-{str(market['market']).lower()}",
        "role": "conclusion",
        "title": "当前评价",
        "market": market["market"],
        "blocks": [
            {
                "type": "final_assessment",
                "verdict": str(judgment["conclusion"]["verdict"]["label"]),
                "reasons": reasons,
                "next_action": (
                    f"观察价格是否进入 {first_tier:.2f} 以下。"
                    if quality_status == "unrated"
                    else (
                        f"观察价格是否进入 {first_tier:.2f} 以下；"
                        "若进入且最新财报确认资产质量、净息差和"
                        "资本充足率未恶化，再执行第一档。"
                    )
                ),
            }
        ],
    }


def _quality_status(card: dict[str, Any], packet: dict[str, Any]) -> str:
    if card["path"] != "financial" or "银行" not in str(card.get("industry") or ""):
        return "rated"
    return str(score_bank_quality(packet)["status"])


def _clean_narrative(value: str) -> str:
    return re.sub(
        r"[（(]\s*证据[:：][^）)]*[）)]",
        "",
        value.replace("packet", "本次数据").replace("financial", "金融"),
    ).strip()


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
        ("gordon_reverse", "fair_value"): "下一期股息 / (必要回报率 - 长期增长)",
        ("gordon_reverse", "implied_growth"): "必要回报率 - 下一期股息 / 当前股价",
        ("peg", "fair_price"): "EPS × 目标 PEG × 盈利增速",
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
