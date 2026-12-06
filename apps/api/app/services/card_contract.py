from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import best_match

PROJECT_ROOT = Path(__file__).resolve().parents[4]
SCHEMA_PATH = (
    PROJECT_ROOT
    / ".codex"
    / "skills"
    / "value-investing"
    / "references"
    / "card-v1.2.schema.json"
)
SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
VALIDATOR = Draft202012Validator(SCHEMA, format_checker=FormatChecker())

QUALITY_LABELS = [
    "利润现金含量",
    "资产负债表",
    "ROE 水平",
    "护城河强度",
    "生存能力",
]
QUALITY_TABLE_COLUMNS = [
    ("value", "结果", "value"),
    ("assessment", "评价", "assessment"),
]
DASHBOARD_GAUGE_KEYS = [
    "safety_margin",
    "percentile",
    "dividend",
    "certainty",
]
DASHBOARD_GAUGE_KINDS = {
    "safety_margin": "safety_margin_pct",
    "percentile": "percentile",
    "dividend": "score_0_100",
    "certainty": "certainty",
}
ROLE_ORDER = {
    "dashboard": 0,
    "business": 1,
    "quality": 2,
    "cycle": 3,
    "model_analysis": 4,
    "cross_market": 5,
    "valuation": 6,
    "position": 7,
    "expected_return": 8,
    "risks": 9,
    "conclusion": 10,
    "sources": 11,
    "disclaimer": 12,
}
PER_MARKET_ROLES = {
    "dashboard",
    "valuation",
    "position",
    "expected_return",
    "risks",
    "conclusion",
}
COMMON_ROLES = {"business", "quality", "cycle", "sources", "disclaimer"}
FORMULA_REQUIRED_ROLES = {
    "model_analysis",
    "valuation",
}
FORMULA_ALLOWED_ROLES = {
    "model_analysis",
    "cross_market",
    "valuation",
}
FORBIDDEN_CROSS_MARKET_BLOCKS = {
    "valuation_scenarios",
    "range_position",
    "position_tiers",
    "return_stack",
}
TRIGGER_ORDER = ["valuation", "evidence", "stabilization"]


class CardContractError(ValueError):
    pass


def validate_v1_2_card(card: dict[str, Any]) -> None:
    error = best_match(VALIDATOR.iter_errors(card))
    if error is not None:
        path = ".".join(str(item) for item in error.absolute_path)
        location = f"{path}: " if path else ""
        raise CardContractError(f"{location}{error.message}")
    if card["presentation"].get("schema_version") != "2.0":
        raise CardContractError("presentation.schema_version 必须为 2.0")
    _validate_v2_card(card)


def _validate_v2_card(card: dict[str, Any]) -> None:
    issues: list[str] = []
    sections = card["presentation"]["sections"]
    market_names = {str(item["market"]) for item in card["markets"]}
    roles_by_market: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for section in sections:
        roles_by_market.setdefault(
            (str(section["role"]), str(section["market"])),
            [],
        ).append(section)
        for block in _walk_blocks(section["blocks"]):
            if any(
                "$" in str(item.get("latex") or "")
                for item in _walk_dicts(block)
            ):
                issues.append(f"{section['id']} formula latex 不得包含 $")
            if (
                block["type"] == "callout"
                and block.get("summary") is True
            ):
                issues.append(f"{section['id']} 不得生成自动 summary callout")

    if roles_by_market.get(("quality", "common"), []) == []:
        issues.append("v2 卡片必须包含 common quality")
    if len(roles_by_market.get(("business", "common"), [])) != 1:
        issues.append("v2 卡片必须恰好包含一个 common business")
    if roles_by_market.get(("cycle", "common"), []) == []:
        issues.append("v2 卡片必须包含 common cycle")
    if roles_by_market.get(("sources", "common"), []):
        issues.append("v2 卡片不得包含 sources")
    if roles_by_market.get(("disclaimer", "common"), []):
        issues.append("v2 卡片不得包含 disclaimer")
    if roles_by_market.get(("model_analysis", "common"), []):
        issues.append("v2 卡片不得单独拆分 model_analysis")
    for market in market_names:
        for role in (
            "dashboard",
            "valuation",
            "position",
            "expected_return",
            "risks",
            "conclusion",
        ):
            if len(roles_by_market.get((role, market), [])) != 1:
                issues.append(f"{market} 必须恰好包含一个 {role}")

    cross = roles_by_market.get(("cross_market", "common"), [])
    if {"A", "H"}.issubset(market_names):
        if len(cross) != 1:
            issues.append("A/H v2 卡片必须恰好包含一个 cross_market")
        elif cross:
            issues.extend(_validate_v2_cross_market(cross[0]))
    elif cross:
        issues.append("单市场 v2 卡片不得包含 cross_market")

    quality_blocks = [
        block
        for section in roles_by_market.get(("quality", "common"), [])
        for block in _walk_blocks(section["blocks"])
    ]
    if len([block for block in quality_blocks if block["type"] == "quality_radar"]) != 1:
        issues.append("v2 quality 必须恰好包含一个 quality_radar")

    position_blocks = [
        block
        for section in sections
        if section["role"] == "position"
        for block in _walk_blocks(section["blocks"])
        if block["type"] == "position_plan"
    ]
    if len(position_blocks) != len(market_names):
        issues.append("每个市场必须包含一个 position_plan")

    return_blocks = [
        block
        for section in sections
        if section["role"] == "expected_return"
        for block in _walk_blocks(section["blocks"])
        if block["type"] == "return_breakdown"
    ]
    if len(return_blocks) != len(market_names):
        issues.append("每个市场必须包含一个 return_breakdown")

    final_blocks = [
        block
        for section in sections
        if section["role"] == "conclusion"
        for block in _walk_blocks(section["blocks"])
        if block["type"] == "final_assessment"
    ]
    if len(final_blocks) != len(market_names):
        issues.append("每个市场必须包含一个 final_assessment")

    if issues:
        raise CardContractError("；".join(dict.fromkeys(issues)))


def _validate_v2_cross_market(section: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    donuts = [
        block
        for block in _walk_blocks(section["blocks"])
        if block["type"] == "premium_donut"
    ]
    for donut in donuts:
        if len(donut.get("items", [])) < 2:
            issues.append("v2 A/H 圆环至少需要两个可解释分项")
            continue
        shares = sum(float(item["share_pct"]) for item in donut["items"])
        contributions = sum(
            float(item["contribution_pct"])
            for item in donut["items"]
        )
        if abs(shares - 100) > 0.2:
            issues.append("v2 A/H 圆环 share_pct 必须合计 100")
        if abs(contributions - float(donut["total_premium_pct"])) > 0.3:
            issues.append("v2 A/H 圆环贡献必须闭合")
    return issues



def _walk_blocks(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for block in blocks:
        output.append(block)
        if block["type"] == "grid":
            for column in block["columns"]:
                output.extend(_walk_blocks(column))
    return output


def _walk_dicts(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, dict):
        return [
            value,
            *[
                item
                for child in value.values()
                for item in _walk_dicts(child)
            ],
        ]
    if isinstance(value, list):
        return [
            item
            for child in value
            for item in _walk_dicts(child)
        ]
    return []
