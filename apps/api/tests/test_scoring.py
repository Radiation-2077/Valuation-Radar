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
