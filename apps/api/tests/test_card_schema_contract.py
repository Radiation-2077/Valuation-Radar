from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from app.services.card_contract import CardContractError, validate_v1_2_card
from app.services.importer import CardValidationError, validate_card
from app.valuation.model_contract import (
    MODEL_CARD_MODULES,
    analysis_models_for_path,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
SCHEMA_PATH = (
    PROJECT_ROOT
    / "schemas"
    / "value-investing"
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
    card = json.loads(EXAMPLE_PATH.read_text(encoding="utf-8"))
    card["conclusion"].setdefault(
        "summary",
        "当前估值处于合理区间，等待价格与证据形成共振。",
    )
    sections = card["presentation"]["sections"]
    if not any(section["role"] == "business" for section in sections):
        quality_index = next(
            index
            for index, section in enumerate(sections)
            if section["role"] == "quality"
        )
        sections.insert(
            quality_index,
            {
                "id": "business",
                "role": "business",
                "title": "公司业务与护城河",
                "market": "common",
                "blocks": [
                    {
                        "type": "paragraph",
                        "text": "公司通过零售银行、公司金融和财富管理服务客户。",
                    },
                    {
                        "type": "grid",
                        "columns": [
                            [
                                {
                                    "type": "callout",
                                    "tone": "info",
                                    "title": "怎么赚钱",
                                    "body": "主要赚取净息差和非息收入。",
                                }
                            ],
                            [
                                {
                                    "type": "callout",
                                    "tone": "pos",
                                    "title": "护城河在哪里",
                                    "body": "客户基础、低成本存款和渠道网络构成护城河。",
                                }
                            ],
                        ],
                    },
                ],
            },
        )
    return card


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


def test_zero_recovery_range_is_accepted() -> None:
    card = _card()
    market = card["markets"][0]
    market["fair_low"] = 0.0
    market["fair_mid"] = 0.0
    market["fair_high"] = 0.0
    market["safety_margin_pct"] = -100.0

    _validator().validate(card)
    validate_card(card)


def test_card_schema_matches_selectable_models_for_each_stock_path() -> None:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    allowed_by_path: dict[str, set[str]] = {}
    for condition in schema["allOf"]:
        path = (
            condition.get("if", {})
            .get("properties", {})
            .get("path", {})
            .get("const")
        )
        if not path:
            continue
        modules = (
            condition.get("then", {})
            .get("properties", {})
            .get("model_modules", {})
            .get("items", {})
            .get("enum")
        )
        if modules:
            allowed_by_path[path] = set(modules)

    for path in ("stable", "cyclical", "financial"):
        selectable = {
            MODEL_CARD_MODULES[model_id]
            for model_id in analysis_models_for_path(path)
        }
        assert selectable == allowed_by_path[path]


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


def test_business_section_is_required() -> None:
    card = _card()
    card["presentation"]["sections"] = [
        section
        for section in card["presentation"]["sections"]
        if section["role"] != "business"
    ]

    with pytest.raises(CardContractError, match="common business"):
        validate_v1_2_card(card)
