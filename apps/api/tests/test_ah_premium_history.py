from __future__ import annotations

from datetime import date

import pytest

from app.data.ah_premium_history import (
    _derive_premium_history,
    _quantile,
)


def test_monthly_ah_history_uses_same_month_fx_conversion() -> None:
    a_prices = {
        "2026-10": (date(2026, 10, 30), 20.0),
        "2026-11": (date(2026, 11, 28), 22.0),
    }
    h_prices = {
        "2026-10": (date(2026, 10, 31), 10.0),
        "2026-11": (date(2026, 11, 30), 12.0),
    }
    fx = {
        date(2026, 10, 29): 0.8,
        date(2026, 11, 27): 0.85,
    }

    history = _derive_premium_history(a_prices, h_prices, fx)

    assert history[0].premium_pct == pytest.approx(150.0)
    assert history[1].premium_pct == pytest.approx(
        (22.0 / (12.0 * 0.85) - 1) * 100
    )
    assert history[0].hkd_cny == 0.8


def test_quantile_interpolates_history_values() -> None:
    assert _quantile([10.0, 0.0, 20.0, 30.0, 40.0], 0.25) == 10.0
    assert _quantile([0.0, 10.0], 0.5) == 5.0
