from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from app.services.card_contract import CardContractError, validate_v1_2_card
from app.services.importer import CardValidationError, validate_card

PROJECT_ROOT = Path(__file__).resolve().parents[3]
SCHEMA_PATH = (
    PROJECT_ROOT
    / ".codex"
    / "skills"
    / "value-investing"
    / "references"
    / "card-v1.2.schema.json"
)
EXAMPLE_PATH = (
    PROJECT_ROOT
    / "schemas"
    / "value-investing"
    / "examples"
    / "card-v1.2.example.json"
)


def _card() -> dict:
    return json.loads(EXAMPLE_PATH.read_text(encoding="utf-8"))


def _validator() -> Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return Draft202012Validator(schema)


def test_current_example_satisfies_schema_and_contract() -> None:
    card = _card()

    _validator().validate(card)
    validate_card(card)
    validate_v1_2_card(card)
    assert card["schema_version"] == "1.2"
    assert card["presentation"]["schema_version"] == "2.0"


def test_old_presentation_is_rejected() -> None:
    card = _card()
    card["presentation"]["schema_version"] = "1.2"

    assert list(_validator().iter_errors(card))
    with pytest.raises(CardValidationError, match="2.0"):
        validate_card(card)


def test_formula_delimiters_are_rejected_in_v2_cards() -> None:
    card = _card()
    formula = next(
        block
        for section in card["presentation"]["sections"]
        for block in section["blocks"]
        if block["type"] == "valuation_walkthrough"
    )
    formula["primary_model"]["formula"]["latex"] = "$x=y$"

    with pytest.raises(CardContractError, match="不得包含"):
        validate_v1_2_card(card)


def test_quality_radar_is_required() -> None:
    card = _card()
    quality_section = next(
        section
        for section in card["presentation"]["sections"]
        if section["role"] == "quality"
    )
    quality_section["blocks"] = [{"type": "paragraph", "text": "缺少质量雷达"}]

    with pytest.raises(CardContractError, match="quality_radar"):
        validate_v1_2_card(copy.deepcopy(card))
