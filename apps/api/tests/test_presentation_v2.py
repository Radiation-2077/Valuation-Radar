from __future__ import annotations

from app.valuation.presentation_v2 import _cross_market_section


def test_cross_market_section_remains_visible_when_fx_is_missing() -> None:
    section = _cross_market_section(
        {
            "markets": [
                {"market": "A", "price": 10.0, "currency": "CNY"},
                {"market": "H", "price": 12.0, "currency": "HKD"},
            ],
            "macro": {},
        }
    )

    assert section["role"] == "cross_market"
    block = section["blocks"][0]
    assert block["type"] == "cross_market_summary"
    assert block["status"] == "unavailable"
    assert "无法计算 A/H 溢价" in block["summary"]
