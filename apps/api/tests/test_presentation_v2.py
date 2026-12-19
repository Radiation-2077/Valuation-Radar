from __future__ import annotations

import pytest

from app.valuation.card_builder import (
    _apply_risk_to_market_verdicts,
    _assessment_risk,
    _reconcile_conclusion,
    _zone_aware_market_verdict,
)
from app.valuation.presentation_guides import MODEL_GUIDES
from app.valuation.presentation_v2 import (
    _business_section,
    _cross_market_section,
    _cycle_section,
    _next_action,
    _price_chart_bounds,
    _risk_section,
)


def test_business_section_explains_business_profit_and_moat() -> None:
    section = _business_section(
        {
            "business_analysis": {
                "business": "公司生产汽车玻璃。",
                "profit_logic": "通过整车配套和售后市场销售赚取制造利润。",
                "moat": "规模、成本和客户认证构成护城河。",
                "business_lines": [
                    {
                        "name": "汽车玻璃",
                        "description": "面向整车厂和售后市场销售。",
                    }
                ],
                "profit_drivers": ["销量", "单位成本"],
                "moat_factors": [
                    {
                        "name": "客户认证",
                        "assessment": "整车厂认证周期长。",
                        "durability": "强",
                    }
                ],
                "moat_constraints": ["新进入者仍可能以低价竞争。"],
                "evidence_refs": ["fact:revenue"],
            }
        }
    )

    assert section["role"] == "business"
    assert section["blocks"][0]["text"] == "公司生产汽车玻璃。"
    callouts = [
        block for block in section["blocks"] if block["type"] == "callout"
    ]
    assert [item["title"] for item in callouts] == [
        "利润逻辑",
        "护城河概述",
        "护城河边界与风险",
    ]
    assert [
        block["text"]
        for block in section["blocks"]
        if block["type"] == "heading"
    ] == ["主要业务", "怎么赚钱", "护城河在哪里"]
    assert len(
        [block for block in section["blocks"] if block["type"] == "table"]
    ) == 2


def test_formula_legends_use_math_symbols_instead_of_field_names() -> None:
    normalized_pe = MODEL_GUIDES["normalized_earnings_pe"]
    assert normalized_pe.formula_legend == {
        "P_i": "第 i 档每股合理价格",
        "EPS_{normalized}": "正常化每股收益",
        "PE_i": "第 i 档合理市盈率",
    }
    assert all(
        "fair_price_" not in symbol
        and "normalized_eps" not in symbol
        for guide in MODEL_GUIDES.values()
        for symbol in guide.formula_legend
    )


def test_business_section_removes_internal_evidence_references() -> None:
    section = _business_section(
        {
            "business_analysis": {
                "business": (
                    "银行经营存贷款业务。证据：fact:1、fact:2。"
                    "零售客户基础稳定（fact:3、fact:4）。"
                ),
                "profit_logic": "利润主要来自净息差。证据：fact:3。",
                "moat": "低成本存款构成护城河。依据：fact:4、macro:1。",
                "business_lines": [
                    {
                        "name": "零售银行",
                        "description": "服务个人客户。证据：fact:5。",
                    }
                ],
                "profit_drivers": ["净息差影响利润。证据：fact:6。"],
                "moat_factors": [
                    {
                        "name": "存款成本",
                        "assessment": "存款成本较低。证据：fact:7。",
                        "durability": "强",
                    }
                ],
                "moat_constraints": ["存款竞争加剧。证据：fact:8。"],
                "evidence_refs": ["fact:1"],
            }
        }
    )

    rendered = str(section)
    assert "fact:" not in rendered
    assert "macro:" not in rendered
    assert "证据：" not in rendered
    assert "依据：" not in rendered


def test_cross_market_section_remains_visible_when_fx_is_missing() -> None:
    section = _cross_market_section(
        {
            "markets": [
                {"market": "A", "price": 10.0, "currency": "CNY"},
                {"market": "H", "price": 12.0, "currency": "HKD"},
            ],
            "macro": {},
        },
        {},
        [],
        {"facts": []},
    )

    assert section["role"] == "cross_market"
    block = section["blocks"][0]
    assert block["type"] == "cross_market_summary"
    assert block["status"] == "unavailable"
    assert "缺少 A/H 结构性溢价数据" in block["summary"]


def test_zone_aware_decision_does_not_wait_for_lower_price_below_range() -> None:
    verdict = _zone_aware_market_verdict(
        price=24.05,
        fair_low=26.88,
        fair_high=43.01,
        verdict={"code": "watch", "label": "谨慎观望"},
    )
    assert verdict == {
        "code": "accumulate",
        "label": "低于合理区间，分批评估",
    }
    conclusion = _reconcile_conclusion(
        {
            "verdict": {"code": "watch", "label": "谨慎观望"},
            "summary": "等待价格回落",
            "thesis": "等待景气与估值同步回落。",
            "confidence": {"code": "medium", "label": "中"},
        },
        [
            {
                "price": 24.05,
                "fair_low": 26.88,
                "fair_high": 43.01,
                "verdict": verdict,
            }
        ],
    )
    assert conclusion["verdict"] == {
        "code": "accumulate",
        "label": "低于合理区间，分批评估",
    }
    next_action = _next_action(
        card={"path": "cyclical", "industry": "黄金"},
        market={
            "price": 24.05,
            "fair_low": 26.88,
            "fair_high": 43.01,
        },
    )
    assert "不再等待更低价格" in next_action
    assert "商品价格、产量、单位成本和经营现金流" in next_action


def test_high_price_cannot_keep_a_buy_verdict() -> None:
    verdict = _zone_aware_market_verdict(
        price=54.7,
        fair_low=31.17,
        fair_high=42.17,
        verdict={"code": "accumulate", "label": "分批买入"},
    )
    assert verdict == {
        "code": "watch",
        "label": "高于合理区间，暂不追高",
    }


def test_high_growth_and_delisting_risks_lower_confidence() -> None:
    low_quality = _assessment_risk(
        packet={
            "instrument": {"name": "低质量公司"},
            "facts": [],
        },
        judgment={
            "instrument_profile": {"cycle_stage": "成熟期"},
            "conclusion": {"confidence": {"code": "high"}},
            "risks": [],
            "model_selection": [{"model_id": "pb_roe"}],
        },
        quality={"score": 20.0, "status": "rated"},
        model_results=[],
    )
    assert low_quality["confidence"]["code"] == "high"
    assert low_quality["assessment_status"] == "valued"
    assert "quality_low" in {
        item["code"] for item in low_quality["flags"]
    }

    growth = _assessment_risk(
        packet={
            "instrument": {"name": "高成长公司"},
            "facts": [],
        },
        judgment={
            "instrument_profile": {"cycle_stage": "导入/爆发期"},
            "conclusion": {"confidence": {"code": "high"}},
            "risks": [],
            "model_selection": [{"model_id": "peg"}],
        },
        quality={"score": 80.0, "status": "rated"},
        model_results=[],
    )
    assert growth["confidence"]["code"] == "low"
    assert growth["assessment_status"] == "low_confidence"
    assert "high_growth_unproven" in {
        item["code"] for item in growth["flags"]
    }

    delisting = _assessment_risk(
        packet={
            "instrument": {"name": "*ST示例"},
            "facts": [],
        },
        judgment={
            "instrument_profile": {"cycle_stage": "衰退期"},
            "conclusion": {"confidence": {"code": "high"}},
            "risks": [],
            "model_selection": [{"model_id": "pb_roe"}],
        },
        quality={"score": 20.0, "status": "rated"},
        model_results=[],
    )
    assert delisting["confidence"]["code"] == "low"
    assert delisting["level"] == "critical"
    assert "delisting_warning" in {
        item["code"] for item in delisting["flags"]
    }
    market = {
        "verdict": {
            "code": "accumulate",
            "label": "低于合理区间，分批评估",
        }
    }
    _apply_risk_to_market_verdicts([market], delisting)
    assert market["verdict"]["code"] == "avoid"


def test_normalized_roe_gap_is_reported_and_capped() -> None:
    risk = _assessment_risk(
        packet={
            "instrument": {
                "name": "招商银行",
                "industry": "银行",
                "path": "financial",
            },
            "facts": [
                {
                    "metric_code": "normalized_roe_3y",
                    "value": 14.72,
                    "period_end": "2025-12-31",
                },
                {
                    "metric_code": "roe_ttm",
                    "value": 11.47,
                    "period_end": "2026-09-30",
                },
            ],
        },
        judgment={
            "instrument_profile": {"cycle_stage": "成熟期"},
            "conclusion": {"confidence": {"code": "high"}},
            "risks": [],
            "model_selection": [{"model_id": "pb_roe"}],
        },
        quality={"score": 83.5, "status": "rated"},
        model_results=[],
    )

    flag = next(
        item for item in risk["flags"] if item["code"] == "normalized_roe_gap"
    )
    assert "估值已采用较低 TTM ROE" in flag["label"]
    assert risk["confidence"]["code"] == "medium"


def test_cyclical_section_includes_position_chart_and_metric_cards() -> None:
    section = _cycle_section(
        {
            "industry": "有色金属-贵金属-黄金",
            "path": "cyclical",
            "cycle_stage": "成熟期",
            "cycle_position": 62.0,
        },
        {
            "path_decision": {
                "reason": (
                    "周期利润处于高位，不能直接外推。"
                    "evidence_refs: fact:1, fact:2"
                )
            }
        },
        [
            {
                "model_id": "normalized_earnings_pe",
                "market": "A",
                "outputs": {},
            }
        ],
    )

    blocks = section["blocks"]
    cycle = next(block for block in blocks if block["type"] == "industry_cycle")
    cards = next(block for block in blocks if block["type"] == "metric_cards")
    assert cycle == {
        "type": "industry_cycle",
        "position": 62.0,
        "phase": "pullback",
        "direction": "down",
    }
    assert [item["label"] for item in cards["items"]] == [
        "行业生命周期",
        "景气周期位置",
        "当前阶段",
        "估值路径",
    ]
    assert cards["items"][1]["value"] == "62/100"
    assert "evidence_refs" not in section["blocks"][-1]["text"]


def test_cyclical_section_supports_distress_recovery_primary_model() -> None:
    section = _cycle_section(
        {
            "industry": "房地产-房地产开发",
            "path": "cyclical",
            "cycle_stage": "衰退期",
            "cycle_position": 20.0,
        },
        {"path_decision": {"reason": "负净资产，使用困境回收模型。"}},
        [
            {
                "model_id": "distress_recovery",
                "market": None,
                "outputs": {},
            }
        ],
    )

    cards = next(
        block for block in section["blocks"] if block["type"] == "metric_cards"
    )
    valuation_path = next(
        item for item in cards["items"] if item["label"] == "估值路径"
    )
    assert valuation_path["value"] == "困境回收估值"


def test_price_chart_bounds_always_include_current_and_fair_range() -> None:
    for current, low, mid, high in (
        (42.78, 43.77, 46.69, 50.02),
        (55.0, 43.77, 46.69, 50.02),
        (47.0, 47.0, 47.0, 47.0),
    ):
        chart_min, chart_max = _price_chart_bounds(
            current=current,
            low=low,
            mid=mid,
            high=high,
        )

        assert chart_min <= min(current, low)
        assert chart_max >= max(current, high)
        assert chart_min < chart_max


def test_structured_risk_cards_use_distinct_title_and_body() -> None:
    section = _risk_section(
        {
            "risk_assessment": {
                "flags": [
                    {
                        "code": "high_growth",
                        "label": "平台增长期，增长兑现和估值压缩风险较高",
                        "severity": "medium",
                    },
                    {
                        "code": "model_disagreement",
                        "label": "主模型与交叉模型的合理中枢差异超过 30%",
                        "severity": "high",
                    },
                ]
            }
        },
        {"market": "A"},
        {"risks": []},
    )

    items = section["blocks"][0]["items"]
    assert [item["title"] for item in items] == [
        "成长与估值风险",
        "模型分歧",
    ]
    assert [item["body"] for item in items] == [
        "平台增长期，增长兑现和估值压缩风险较高",
        "主模型与交叉模型的合理中枢差异超过 30%",
    ]


def test_cross_market_section_follows_skill_factor_decomposition() -> None:
    section = _cross_market_section(
        {
            "markets": [
                {
                    "market": "A",
                    "price": 12.0,
                    "fair_mid": 11.0,
                    "currency": "CNY",
                },
                {
                    "market": "H",
                    "price": 10.0,
                    "fair_mid": 10.0,
                    "currency": "HKD",
                },
            ],
            "macro": {"hkd_cny": 1.0},
        },
        {
            "assumptions": [
                {"key": "dividend_tax_rate", "value": 20.0},
            ]
        },
        [],
        {
            "facts": [
                {"metric_code": "macro.hkd_cny", "value": 1.0},
                {"metric_code": "macro.rf_cny", "value": 2.0},
                {"metric_code": "macro.rf_usd", "value": 5.0},
                {"metric_code": "ah.premium_median_pct", "value": 30.0},
                {"metric_code": "ah.premium_p25_pct", "value": 20.0},
                {"metric_code": "ah.premium_p75_pct", "value": 40.0},
                {"metric_code": "ah.premium_percentile", "value": 50.0},
                {"metric_code": "ah.premium_index", "value": 140.0},
                {"metric_code": "ah.premium_sample_size", "value": 60.0},
            ]
        },
    )

    blocks = {block["type"]: block for block in section["blocks"]}
    assert "formula" not in blocks
    assert blocks["cross_market_summary"]["premium_pct"] == pytest.approx(20.0)
    assert blocks["premium_donut"]["total_premium_pct"] == pytest.approx(20.0)
    contributions = [
        item["contribution_pct"]
        for item in blocks["premium_donut"]["items"]
    ]
    assert contributions == pytest.approx([25.0, 22.5, -17.5, -10.0])
    assert sum(contributions) == pytest.approx(20.0)
    assert sum(
        item["share_pct"]
        for item in blocks["premium_donut"]["items"]
    ) == pytest.approx(100.0)
    labels = [
        item["label"]
        for item in blocks["premium_donut"]["items"]
    ]
    assert labels == [
        "股息税差",
        "贴现率差",
        "市场分割与筹码",
        "残余（真实相对贵贱）",
    ]
    tax_table = next(
        block
        for block in section["blocks"]
        if block["type"] == "table"
        and block["columns"][0]["key"] == "investor"
    )
    assert tax_table["rows"] == [
        {
            "investor": "个人长期持有（本产品口径）",
            "tax": "0% / 20%",
            "premium": "+25.00%",
        }
    ]
