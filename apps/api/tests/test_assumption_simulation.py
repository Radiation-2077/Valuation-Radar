from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from app.services.assumption_simulation import (
    _apply_overrides,
    simulation_controls,
)

FIXTURES = Path(__file__).parent / "fixtures" / "valuation"


def _judgment() -> dict:
    return json.loads((FIXTURES / "llm_judgment.json").read_text(encoding="utf-8"))


def test_simulation_controls_expose_editable_model_assumptions() -> None:
    controls = simulation_controls(_judgment())
    by_key = {item["key"]: item for item in controls}

    assert by_key["long_term_growth"]["value"] == pytest.approx(3.0)
    assert by_key["required_return_a"]["maximum"] == pytest.approx(30.0)
    assert by_key["pev_mid"]["step"] == pytest.approx(0.05)


def test_override_derives_h_required_return() -> None:
    judgment = copy.deepcopy(_judgment())
    _apply_overrides(
        judgment,
        {
            "required_return_a": 9.5,
            "h_share_premium": 1.5,
        },
    )
    values = {
        item["key"]: item["value"]
        for item in judgment["assumptions"]
    }

    assert values["required_return_h"] == pytest.approx(11.0)
