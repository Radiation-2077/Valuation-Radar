from __future__ import annotations

from datetime import date

from app.domain.scoring import context_from_card, score_context


def test_low_quality_is_weighted_but_never_excluded() -> None:
    context = context_from_card(
        {
            "name": "低质量公司",
            "asset_type": "stock",
            "path": "stable",
            "industry": "制造业",
            "quality": {
                "rating": 0,
                "score": 20.0,
                "summary": "质量较弱",
            },
            "conclusion": {
                "verdict": {"code": "watch", "label": "观察"},
                "thesis": "测试",
                "confidence": {"code": "medium", "label": "中"},
            },
            "macro": {"rf_cny": 2.0},
            "risks": [],
            "missing": [],
        },
        {
            "market": "A",
            "code": "600001.SH",
            "currency": "CNY",
            "price": 50.0,
            "fair_mid": 60.0,
            "safety_margin_pct": 16.7,
            "certainty": 70.0,
            "expected_return": {"total": 8.0},
            "downside": {"max_drawdown_pct": -20.0},
            "verdict": {"code": "watch", "label": "观察"},
        },
        date(2026, 12, 19),
    )

    scored = score_context(context)

    assert scored.excluded_reasons == []
    assert scored.score_stability < 50


def test_zero_recovery_is_scored_instead_of_excluded() -> None:
    context = context_from_card(
        {
            "name": "负净资产公司",
            "asset_type": "stock",
            "path": "cyclical",
            "industry": "房地产",
            "quality": {"rating": 0, "score": 20.0, "summary": "弱"},
            "conclusion": {
                "verdict": {"code": "avoid", "label": "回避"},
                "thesis": "资不抵债",
                "confidence": {"code": "low", "label": "低"},
            },
            "macro": {"rf_cny": 2.0},
            "risks": ["退市风险"],
            "missing": [],
        },
        {
            "market": "A",
            "code": "600001.SH",
            "currency": "CNY",
            "price": 1.16,
            "fair_mid": 0.0,
            "safety_margin_pct": -100.0,
            "certainty": 12.0,
            "expected_return": {"total": 0.0},
            "downside": {"max_drawdown_pct": -65.0},
            "verdict": {"code": "avoid", "label": "回避"},
        },
        date(2026, 12, 19),
    )

    scored = score_context(context, current_price=1.16)

    assert scored.effective_safety_margin_pct == -100.0
    assert scored.excluded_reasons == []
    assert scored.scores["balanced"] is not None
    assert scored.band == "D"
