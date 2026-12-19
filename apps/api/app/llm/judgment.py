from __future__ import annotations

import copy
import re
from dataclasses import dataclass
from typing import Any

from app.data.packet.contracts import validate_contract
from app.domain.asset_classification import classify_asset_profile
from app.valuation.analysis_models import ANALYSIS_MODEL_ASSUMPTIONS
from app.valuation.engine import sha256_json
from app.valuation.model_contract import (
    analysis_models_for_path,
    model_card_module,
)
from app.valuation.tax_policy import (
    INDIVIDUAL_DIVIDEND_TAX_RATE_A,
    INDIVIDUAL_DIVIDEND_TAX_RATE_H,
)
from app.valuation.type_defaults import (
    H_SHARE_PREMIUM_DEFAULT,
    H_SHARE_PREMIUM_MAX,
    H_SHARE_PREMIUM_MIN,
    apply_type_default_bounds,
    asset_type_defaults,
)

ALLOWED_TOP_LEVEL = {
    "path_decision",
    "business_analysis",
    "quality_judgment",
    "instrument_profile",
    "market_assessments",
    "conclusion",
    "risks",
    "assumptions",
    "model_selection",
    "warnings",
}
QUALITY_DIMENSION_KEYS = {
    "profit_cash_quality",
    "balance_sheet",
    "roe",
    "moat",
    "survival",
}
BUSINESS_EVIDENCE_CODES = {
    "company.profile",
    "company.business_scope",
    "business.main_business",
    "business.segment_mix",
    "business.industry_background",
    "business.competitive_advantage",
}
BUSINESS_UNCERTAINTY_MARKERS = (
    "信息不足",
    "无法判断",
    "未能判断",
    "无法确认",
    "不能确认",
    "无法验证",
    "不能验证",
    "未提供",
    "缺少",
    "未内联",
    "不推断",
    "不虚构",
    "暂无法",
    "待补充",
)
PERCENT_ASSUMPTION_UNITS = {
    "h_share_premium": "%/年",
    "long_term_growth": "%/年",
    "expected_growth": "%/年",
    "expected_fx": "%/年",
    "expected_valuation": "%/年",
    "expected_valuation_h": "%/年",
    "growth_pct": "%/年",
    "distress_discount_h": "%",
    "required_return_a": "%/年",
    "required_return_h": "%/年",
    "normalized_roe": "%",
    "sustainable_roe": "%",
    "normalized_margin": "%",
}
DEFAULT_ASSUMPTION_RANGES = {
    "long_term_growth": (-5.0, 20.0),
    "required_return_a": (0.0, 30.0),
    "required_return_h": (0.0, 30.0),
    "normalized_roe": (0.0, 100.0),
    "sustainable_roe": (0.0, 100.0),
    "normalized_margin": (-50.0, 80.0),
    "current_price_a": (0.0, 10_000_000.0),
    "current_price_h": (0.0, 10_000_000.0),
    "h_share_premium": (
        H_SHARE_PREMIUM_MIN,
        H_SHARE_PREMIUM_MAX,
    ),
    "pev_low": (0.0, 5.0),
    "pev_mid": (0.0, 5.0),
    "pev_high": (0.0, 5.0),
    "fair_pe_low": (0.0, 100.0),
    "fair_pe_mid": (0.0, 100.0),
    "fair_pe_high": (0.0, 100.0),
    "fair_pe_h_low": (0.0, 100.0),
    "fair_pe_h_mid": (0.0, 100.0),
    "fair_pe_h_high": (0.0, 100.0),
    "pev_h_low": (0.0, 5.0),
    "pev_h_mid": (0.0, 5.0),
    "pev_h_high": (0.0, 5.0),
    "growth_pct": (-100.0, 500.0),
    "target_peg": (0.2, 3.0),
    "target_peg_h": (0.2, 3.0),
    "fair_ps_low": (0.0, 50.0),
    "fair_ps_mid": (0.0, 50.0),
    "fair_ps_high": (0.0, 50.0),
    "fair_ps_h_low": (0.0, 50.0),
    "fair_ps_h_mid": (0.0, 50.0),
    "fair_ps_h_high": (0.0, 50.0),
    "survival_probability_low": (0.0, 1.0),
    "survival_probability_mid": (0.0, 1.0),
    "survival_probability_high": (0.0, 1.0),
    "going_concern_pb": (0.0, 10.0),
    "liquidation_recovery_pct": (0.0, 1.0),
    "distress_discount_h": (0.0, 50.0),
    "stress_value": (0.0, 10_000_000.0),
    "stress_price": (0.0, 10_000_000.0),
    "stress_price_h": (0.0, 10_000_000.0),
    "expected_dividend": (-20.0, 30.0),
    "expected_growth": (-20.0, 30.0),
    "expected_fx": (-30.0, 30.0),
    "expected_valuation": (-80.0, 80.0),
    "expected_valuation_h": (-80.0, 80.0),
    "dividend_tax_rate_a": (0.0, 50.0),
    "dividend_tax_rate_h": (0.0, 50.0),
    "dividend_tax_rate": (0.0, 50.0),
}

CONSERVATIVE_H_SHARE_PREMIUM = H_SHARE_PREMIUM_DEFAULT


class PatchBaseMismatch(ValueError):
    pass


class InvalidPatch(ValueError):
    pass


class JudgmentValidationError(ValueError):
    pass


class JudgmentCarryForwardError(ValueError):
    pass


@dataclass(frozen=True)
class JudgmentValidation:
    warnings: list[str]


def validate_judgment(
    judgment: dict[str, Any],
    *,
    packet_summary: dict[str, Any],
    allowed_model_registry: dict[str, Any],
    assumption_ranges: dict[str, tuple[float, float]] | None = None,
    required_assumptions: tuple[str, ...] = ("long_term_growth",),
) -> JudgmentValidation:
    validate_contract("llm_judgment_v1", judgment)
    if judgment["packet_sha256"] != packet_summary["packet_sha256"]:
        raise JudgmentValidationError("judgment packet hash does not match summary")

    allowed_paths = {
        candidate["path"]
        for candidate in packet_summary.get("path_candidates", [])
    }
    selected_path = judgment["path_decision"]["path"]
    if selected_path not in allowed_paths:
        raise JudgmentValidationError(
            f"path {selected_path} is not a packet candidate"
        )

    packet_markets = set(packet_summary["instrument"]["codes"])
    assessment_markets = [
        assessment["market"]
        for assessment in judgment["market_assessments"]
    ]
    if len(assessment_markets) != len(set(assessment_markets)):
        raise JudgmentValidationError("market assessment markets must be unique")
    if set(assessment_markets) != packet_markets:
        raise JudgmentValidationError(
            "market assessments must cover exactly the packet markets"
        )

    allowed_refs = _allowed_refs(packet_summary)
    _validate_refs(
        judgment["path_decision"]["evidence_refs"],
        allowed_refs,
        "path_decision",
    )
    _validate_refs(
        judgment["business_analysis"]["evidence_refs"],
        allowed_refs,
        "business_analysis",
    )
    _validate_business_analysis(
        judgment["business_analysis"],
        packet_summary=packet_summary,
    )
    for dimension in judgment["quality_judgment"]["dimensions"]:
        _validate_refs(
            dimension["evidence_refs"],
            allowed_refs,
            f"quality_judgment.{dimension['key']}",
        )
    dimension_keys = [
        dimension["key"]
        for dimension in judgment["quality_judgment"]["dimensions"]
    ]
    if len(dimension_keys) != len(set(dimension_keys)):
        raise JudgmentValidationError("quality dimension keys must be unique")
    if set(dimension_keys) != QUALITY_DIMENSION_KEYS:
        raise JudgmentValidationError(
            "quality judgment must cover all five standard dimensions"
        )

    ranges = DEFAULT_ASSUMPTION_RANGES if assumption_ranges is None else assumption_ranges
    assumption_keys: list[str] = []
    assumption_values: dict[str, float] = {}
    for assumption in judgment["assumptions"]:
        key = assumption["key"]
        assumption_keys.append(key)
        assumption_values[key] = float(assumption["value"])
        low, high = ranges.get(
            key,
            (-1_000_000_000_000.0, 1_000_000_000_000.0),
        )
        if not low <= float(assumption["value"]) <= high:
            raise JudgmentValidationError(
                f"assumption {key} is outside [{low}, {high}]"
            )
        _validate_refs(
            assumption["evidence_refs"],
            allowed_refs,
            f"assumption.{key}",
        )
    if len(assumption_keys) != len(set(assumption_keys)):
        raise JudgmentValidationError("assumption keys must be unique")
    missing_assumptions = set(required_assumptions) - set(assumption_keys)
    if missing_assumptions:
        raise JudgmentValidationError(
            "missing required assumptions: "
            + ", ".join(sorted(missing_assumptions))
        )
    if {
        "required_return_a",
        "required_return_h",
        "h_share_premium",
    }.issubset(assumption_values):
        implied_h = (
            assumption_values["required_return_a"]
            + assumption_values["h_share_premium"]
        )
        if abs(assumption_values["required_return_h"] - implied_h) > 0.05:
            raise JudgmentValidationError(
                "required_return_h must equal required_return_a + h_share_premium"
            )

    model_ids = validate_analysis_model_selection(judgment)
    validate_assessment_model_fit(
        judgment,
        packet_summary=packet_summary,
    )
    for model_id in model_ids:
        if model_card_module(model_id) is None:
            raise JudgmentValidationError(
                f"model {model_id} has no card presentation module"
            )
        if model_id not in analysis_models_for_path(selected_path):
            raise JudgmentValidationError(
                f"model {model_id} is not supported by {selected_path} card contract"
            )
        definition = allowed_model_registry.get(model_id)
        if definition is None:
            raise JudgmentValidationError(
                f"model is not allowed for this packet: {model_id}"
            )
        if selected_path not in definition["paths"]:
            raise JudgmentValidationError(
                f"model {model_id} does not support path {selected_path}"
            )
    return JudgmentValidation(
        warnings=[str(item) for item in judgment.get("warnings", [])],
    )


def validate_assessment_model_fit(
    judgment: dict[str, Any],
    *,
    packet_summary: dict[str, Any],
) -> None:
    selected_path = str(
        judgment.get("path_decision", {}).get("path") or ""
    )
    packet_instrument = packet_summary.get("instrument") or {}
    profile = str(
        packet_instrument.get("profile") or ""
    ) or classify_asset_profile(
        path=selected_path,
        industry=str(packet_instrument.get("industry") or ""),
        name=str(packet_instrument.get("name") or ""),
    )
    cycle_stage = str(
        judgment.get("instrument_profile", {}).get("cycle_stage") or ""
    )
    packet_markets = set(packet_instrument.get("codes", {}))
    assumption_values = {
        str(item["key"]): float(item["value"])
        for item in judgment.get("assumptions", [])
        if isinstance(item.get("value"), (int, float))
        and not isinstance(item.get("value"), bool)
    }
    for selection in judgment.get("model_selection", []):
        model_id = str(selection.get("model_id") or "")
        _validate_model_profile_fit(
            model_id=model_id,
            profile=profile,
            cycle_stage=cycle_stage,
        )
        if "H" in packet_markets:
            _validate_h_market_assumptions(
                model_id=model_id,
                assumptions=assumption_values,
            )


def _validate_model_profile_fit(
    *,
    model_id: str,
    profile: str,
    cycle_stage: str,
) -> None:
    if model_id == "pev_sensitivity" and profile != "insurance":
        raise JudgmentValidationError(
            "pev_sensitivity is only valid for insurance companies"
        )
    if model_id == "normalized_earnings_pe" and profile != "cyclical":
        raise JudgmentValidationError(
            "normalized_earnings_pe is only valid for cyclical companies"
        )
    if model_id == "gordon_reverse" and cycle_stage != "成熟期":
        raise JudgmentValidationError(
            "gordon_reverse requires a mature lifecycle stage"
        )
    if model_id == "peg" and cycle_stage == "衰退期":
        raise JudgmentValidationError(
            "peg cannot be used for a declining lifecycle stage"
        )


def _validate_h_market_assumptions(
    *,
    model_id: str,
    assumptions: dict[str, float],
) -> None:
    if model_id == "pev_sensitivity":
        keys = ("pev_h_low", "pev_h_mid", "pev_h_high")
    elif model_id == "normalized_earnings_pe":
        keys = ("fair_pe_h_low", "fair_pe_h_mid", "fair_pe_h_high")
    elif model_id == "peg":
        if "target_peg_h" not in assumptions:
            raise JudgmentValidationError(
                "H market assumptions are missing: target_peg_h"
            )
        return
    elif model_id == "growth_scenario":
        keys = ("fair_ps_h_low", "fair_ps_h_mid", "fair_ps_h_high")
    elif model_id == "distress_recovery":
        if "distress_discount_h" not in assumptions:
            raise JudgmentValidationError(
                "H market assumptions are missing: distress_discount_h"
            )
        return
    else:
        return
    missing = [key for key in keys if key not in assumptions]
    if missing:
        raise JudgmentValidationError(
            "H market assumptions are missing: " + ", ".join(missing)
        )
    low, mid, high = (assumptions[key] for key in keys)
    if not (0 < low <= mid <= high):
        raise JudgmentValidationError(
            f"H market multiples must satisfy 0 < {keys[0]} <= {keys[1]} <= {keys[2]}"
        )


def validate_analysis_model_selection(
    judgment: dict[str, Any],
) -> list[str]:
    model_ids = [
        str(selection["model_id"])
        for selection in judgment.get("model_selection", [])
    ]
    if len(model_ids) != len(set(model_ids)):
        raise JudgmentValidationError("selected model IDs must be unique")
    assumption_keys = {
        str(item["key"])
        for item in judgment.get("assumptions", [])
    }
    assumption_values = {
        str(item["key"]): float(item["value"])
        for item in judgment.get("assumptions", [])
        if isinstance(item.get("value"), (int, float))
        and not isinstance(item.get("value"), bool)
    }
    for model_id in model_ids:
        if model_id not in ANALYSIS_MODEL_ASSUMPTIONS:
            raise JudgmentValidationError(
                f"{model_id} is not allowed as an analysis model"
            )
        missing = set(ANALYSIS_MODEL_ASSUMPTIONS[model_id]) - assumption_keys
        if missing:
            raise JudgmentValidationError(
                f"model {model_id} is missing assumptions: "
                + ", ".join(sorted(missing))
            )
        _validate_model_assumption_values(
            model_id,
            assumption_values,
        )
    return model_ids


def _validate_model_assumption_values(
    model_id: str,
    assumptions: dict[str, float],
) -> None:
    if model_id == "peg":
        growth = assumptions.get("growth_pct")
        if growth is None or growth <= 0:
            raise JudgmentValidationError(
                "peg requires growth_pct to be greater than zero"
            )
        target_peg = assumptions.get("target_peg")
        if target_peg is None or target_peg <= 0:
            raise JudgmentValidationError(
                "peg requires a positive target_peg assumption"
            )
    elif model_id == "pev_sensitivity":
        _validate_ordered_assumptions(
            assumptions,
            ("pev_low", "pev_mid", "pev_high"),
            model_id=model_id,
        )
    elif model_id == "normalized_earnings_pe":
        _validate_ordered_assumptions(
            assumptions,
            ("fair_pe_low", "fair_pe_mid", "fair_pe_high"),
            model_id=model_id,
        )
    elif model_id == "growth_scenario":
        _validate_ordered_assumptions(
            assumptions,
            ("fair_ps_low", "fair_ps_mid", "fair_ps_high"),
            model_id=model_id,
        )
    elif model_id == "distress_recovery":
        low, mid, high = (
            assumptions.get(f"survival_probability_{level}")
            for level in ("low", "mid", "high")
        )
        if (
            low is None
            or mid is None
            or high is None
            or not 0 <= low <= mid <= high <= 1
        ):
            raise JudgmentValidationError(
                "distress_recovery requires ordered survival probabilities in [0, 1]"
            )
        recovery = assumptions.get("liquidation_recovery_pct")
        going = assumptions.get("going_concern_pb")
        if recovery is None or not 0 <= recovery <= 1:
            raise JudgmentValidationError(
                "distress_recovery requires liquidation_recovery_pct in [0, 1]"
            )
        if going is None or not 0 <= going <= 10:
            raise JudgmentValidationError(
                "distress_recovery requires going_concern_pb in [0, 10]"
            )
    if model_id in {"pb_roe", "gordon_reverse"}:
        growth = assumptions.get("long_term_growth")
        if growth is not None:
            for key in ("required_return_a", "required_return_h"):
                required_return = assumptions.get(key)
                if required_return is not None and required_return <= growth:
                    raise JudgmentValidationError(
                        f"{model_id} requires {key} to exceed long_term_growth"
                    )


def _validate_ordered_assumptions(
    assumptions: dict[str, float],
    keys: tuple[str, str, str],
    *,
    model_id: str,
) -> None:
    low, mid, high = (assumptions.get(key) for key in keys)
    if low is None or mid is None or high is None:
        return
    if not (0 < low <= mid <= high):
        raise JudgmentValidationError(
            f"{model_id} requires 0 < {keys[0]} <= {keys[1]} <= {keys[2]}"
        )


def _validate_business_analysis(
    analysis: dict[str, Any],
    *,
    packet_summary: dict[str, Any],
) -> None:
    for key in ("business", "profit_logic", "moat"):
        text = str(analysis.get(key) or "").strip()
        if len(text) < 20:
            raise JudgmentValidationError(
                f"business_analysis.{key} must contain a substantive conclusion"
            )
        marker = next(
            (item for item in BUSINESS_UNCERTAINTY_MARKERS if item in text),
            None,
        )
        if marker is not None:
            raise JudgmentValidationError(
                "business_analysis."
                f"{key} cannot present '{marker}' as the business conclusion"
            )
    if len(analysis.get("business_lines") or []) < 2:
        raise JudgmentValidationError(
            "business_analysis.business_lines must describe at least two businesses"
        )
    if len(analysis.get("profit_drivers") or []) < 2:
        raise JudgmentValidationError(
            "business_analysis.profit_drivers must contain at least two drivers"
        )
    if len(analysis.get("moat_factors") or []) < 2:
        raise JudgmentValidationError(
            "business_analysis.moat_factors must contain at least two factors"
        )
    if len(analysis.get("moat_constraints") or []) < 2:
        raise JudgmentValidationError(
            "business_analysis.moat_constraints must contain at least two constraints"
        )
    for index, line in enumerate(analysis.get("business_lines") or []):
        if len(str(line.get("description") or "").strip()) < 12:
            raise JudgmentValidationError(
                "business_analysis.business_lines"
                f"[{index}].description is too short"
            )
    business_refs = {
        str(item["ref"])
        for item in packet_summary.get("evidence_index", [])
        if isinstance(item, dict)
        and str(item.get("label") or "") in BUSINESS_EVIDENCE_CODES
    }
    if business_refs and not business_refs.intersection(
        str(ref) for ref in analysis.get("evidence_refs", [])
    ):
        raise JudgmentValidationError(
            "business_analysis must cite company or business evidence"
        )


def normalize_required_return_assumptions(
    judgment: dict[str, Any],
    *,
    packet_summary: dict[str, Any],
) -> dict[str, Any]:
    updated = copy.deepcopy(judgment)
    assumptions = list(updated.get("assumptions", []))
    by_key = {
        str(assumption["key"]): assumption
        for assumption in assumptions
    }
    allowed_refs = {
        str(item["ref"])
        for item in packet_summary.get("evidence_index", [])
        if isinstance(item, dict) and item.get("ref")
    }
    source = by_key.get("required_return_a")
    evidence_refs = (
        list(source.get("evidence_refs", []))
        if source is not None
        else [
            str(item["ref"])
            for item in packet_summary.get("evidence_index", [])[:1]
        ]
    )
    evidence_refs = [
        ref
        for ref in evidence_refs
        if not allowed_refs or ref in allowed_refs
    ]
    if not evidence_refs:
        evidence_refs = [
            str(item["ref"])
            for item in packet_summary.get("evidence_index", [])
            if isinstance(item, dict) and item.get("ref")
        ][:1]
    if not evidence_refs:
        raise JudgmentValidationError(
            "required-return normalization has no evidence reference"
        )
    if "required_return_a" not in by_key:
        required_return_floor = _required_return_floor_a(packet_summary)
        assumptions.append(
            _baseline_assumption(
                "required_return_a",
                required_return_floor,
                "%",
                "系统的 A 股股权必要回报率基线，按无风险利率、"
                "中国股票风险溢价和资产类型风险缓冲设置。",
                evidence_refs,
            )
        )
    _normalize_percentage_assumptions(assumptions)
    apply_type_default_bounds(
        assumptions,
        packet_summary=packet_summary,
        evidence_refs=evidence_refs,
    )
    by_key = {
        str(assumption["key"]): assumption
        for assumption in assumptions
    }
    return_a = float(
        next(
            assumption["value"]
            for assumption in assumptions
            if assumption["key"] == "required_return_a"
        )
    )
    required_a = next(
        assumption
        for assumption in assumptions
        if assumption["key"] == "required_return_a"
    )
    required_return_floor = _required_return_floor_a(packet_summary)
    if return_a < required_return_floor:
        return_a = required_return_floor
        required_a["value"] = return_a
        required_a["reason"] = (
            str(required_a.get("reason") or "")
            + f"；系统基线要求该资产类型的 A 股必要回报率不低于 "
            f"{required_return_floor:.1f}%"
        ).strip("；")
    if "h_share_premium" not in by_key:
        assumptions.append(
            _baseline_assumption(
                "h_share_premium",
                CONSERVATIVE_H_SHARE_PREMIUM,
                "%",
                "H 股相对 A 股的流动性、投资者结构和税负不确定性溢价。",
                evidence_refs,
            )
        )
    by_key = {
        str(assumption["key"]): assumption
        for assumption in assumptions
    }
    premium_item = by_key["h_share_premium"]
    bounded_premium = min(
        max(float(premium_item["value"]), H_SHARE_PREMIUM_MIN),
        H_SHARE_PREMIUM_MAX,
    )
    if bounded_premium != float(premium_item["value"]):
        premium_item["value"] = bounded_premium
        premium_item["reason"] = (
            str(premium_item.get("reason") or "")
            + "；H 股风险溢价已按 1.0%–2.0% 口径约束"
        ).strip("；")
    premium = float(by_key["h_share_premium"]["value"])
    if "required_return_h" not in by_key:
        assumptions.append(
            _baseline_assumption(
                "required_return_h",
                return_a + premium,
                "%",
                "由 A 股必要回报率加 H 股市场溢价得到的 H 股必要回报率。",
                evidence_refs,
            )
        )
    else:
        required_h = by_key["required_return_h"]
        expected_h = return_a + premium
        if abs(float(required_h["value"]) - expected_h) > 0.05:
            required_h["value"] = expected_h
            required_h["reason"] = (
                str(required_h.get("reason") or "")
                + "；已按 A 股必要回报率加 H 股市场溢价重算"
            ).strip("；")
    for key, value, reason in (
        (
            "dividend_tax_rate_a",
            INDIVIDUAL_DIVIDEND_TAX_RATE_A,
            "产品面向内地个人投资者，A 股长期持有股息税按 0% 计算。",
        ),
        (
            "dividend_tax_rate_h",
            INDIVIDUAL_DIVIDEND_TAX_RATE_H,
            "产品面向内地个人投资者，H 股股息税按 20% 统一计算。",
        ),
        (
            "dividend_tax_rate",
            INDIVIDUAL_DIVIDEND_TAX_RATE_H,
            "历史字段仅保留 H 股个人投资者 20% 股息税口径。",
        ),
    ):
        item = by_key.get(key)
        if item is None:
            assumptions.append(
                _baseline_assumption(
                    key,
                    value,
                    "%",
                    reason,
                    evidence_refs,
                )
            )
            continue
        item["value"] = value
        item["unit"] = "%"
        item["reason"] = reason
    _normalize_distress_recovery_assumptions(
        assumptions,
        updated=updated,
        packet_summary=packet_summary,
        evidence_refs=evidence_refs,
    )
    for assumption in assumptions:
        refs = [
            str(ref)
            for ref in assumption.get("evidence_refs", [])
            if not allowed_refs or str(ref) in allowed_refs
        ]
        assumption["evidence_refs"] = refs or evidence_refs
    updated["assumptions"] = assumptions
    validate_contract("llm_judgment_v1", updated)
    return updated


def _normalize_distress_recovery_assumptions(
    assumptions: list[dict[str, Any]],
    *,
    updated: dict[str, Any],
    packet_summary: dict[str, Any],
    evidence_refs: list[str],
) -> None:
    selected = {
        str(item.get("model_id") or "")
        for item in updated.get("model_selection", [])
        if isinstance(item, dict)
    }
    if "distress_recovery" not in selected:
        return
    by_key = {
        str(item.get("key") or ""): item
        for item in assumptions
        if isinstance(item, dict)
    }
    percentage_markers = (
        "%",
        "percent",
        "percentage",
        "pct",
        "百分",
        "百分点",
    )
    fraction_markers = (
        "decimal",
        "fraction",
        "ratio",
        "小数",
    )

    def ratio(key: str) -> float | None:
        item = by_key.get(key)
        if item is None:
            return None
        value = item.get("value")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        normalized = float(value)
        unit = str(item.get("unit") or "").strip().casefold().replace(" ", "")
        if any(marker in unit for marker in percentage_markers):
            normalized /= 100.0
            item["value"] = normalized
            item["unit"] = "fraction"
        elif any(marker in unit for marker in fraction_markers):
            item["unit"] = "fraction"
        elif normalized > 1.0:
            normalized /= 100.0
            item["value"] = normalized
            item["unit"] = "fraction"
        elif not unit:
            item["unit"] = "fraction"
        return normalized

    def numeric(key: str) -> float | None:
        item = by_key.get(key)
        value = item.get("value") if item is not None else None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value)

    def ensure(
        key: str,
        value: float,
        *,
        reason: str,
        source_key: str | None = None,
        unit: str | None = None,
    ) -> None:
        if key in by_key:
            return
        source = by_key.get(source_key) if source_key else None
        refs = (
            list(source.get("evidence_refs", []))
            if source is not None
            else list(evidence_refs)
        )
        by_key[key] = _baseline_assumption(
            key,
            value,
            unit
            or (
                "fraction"
                if "probability" in key
                else "x"
            ),
            reason,
            refs,
        )
        assumptions.append(by_key[key])

    for key in (
        "survival_probability_low",
        "survival_probability_mid",
        "survival_probability_high",
    ):
        ratio(key)
    central_probability = numeric("survival_probability_mid")
    if central_probability is None:
        central_probability = ratio("survival_probability")
        if central_probability is None:
            central_probability = 0.20
    central_probability = min(max(central_probability, 0.0), 1.0)
    ensure(
        "survival_probability_mid",
        central_probability,
        reason="困境回收模型的中间存活概率，优先沿用 LLM 显式假设。",
        source_key="survival_probability",
    )
    ensure(
        "survival_probability_low",
        max(0.0, central_probability - 0.15),
        reason="困境回收模型的保守存活概率，由中间存活概率下调 15 个百分点。",
        source_key="survival_probability",
    )
    ensure(
        "survival_probability_high",
        min(1.0, central_probability + 0.15),
        reason="困境回收模型的乐观存活概率，由中间存活概率上调 15 个百分点。",
        source_key="survival_probability",
    )
    going_concern_pb = numeric("going_concern_pb")
    ensure(
        "going_concern_pb",
        going_concern_pb if going_concern_pb is not None else 0.50,
        reason="困境回收模型的持续经营市净率基线。",
    )
    recovery = ratio("liquidation_recovery_pct")
    if recovery is None:
        recovery = ratio("liquidation_recovery_rate")
    ensure(
        "liquidation_recovery_pct",
        recovery if recovery is not None else 0.10,
        reason="困境回收模型的清算回收率，优先沿用 LLM 显式假设。",
        source_key="liquidation_recovery_rate",
        unit="fraction",
    )
    codes = (
        packet_summary.get("instrument", {}).get("codes", {})
        if isinstance(packet_summary.get("instrument"), dict)
        else {}
    )
    if "H" in codes:
        discount = numeric("distress_discount_h")
        if discount is None:
            discount = numeric("h_share_discount")
        ensure(
            "distress_discount_h",
            discount if discount is not None else 10.0,
            reason="H 股困境回收情景的市场折价，优先沿用 LLM 显式假设。",
            source_key="h_share_discount",
            unit="%",
        )


def normalize_evidence_refs(
    judgment: dict[str, Any],
    *,
    packet_summary: dict[str, Any],
) -> dict[str, Any]:
    updated = copy.deepcopy(judgment)
    allowed = [
        str(item["ref"])
        for item in packet_summary.get("evidence_index", [])
        if isinstance(item, dict) and item.get("ref")
    ]
    if not allowed:
        return updated
    fallback = allowed[0]
    items = [
        updated.get("path_decision"),
        updated.get("business_analysis"),
        *updated.get("quality_judgment", {}).get("dimensions", []),
    ]
    for item in items:
        if isinstance(item, dict) and "evidence_refs" in item:
            refs = [
                str(ref)
                for ref in item.get("evidence_refs", [])
                if str(ref) in allowed
            ]
            item["evidence_refs"] = refs or [fallback]
    for assumption in updated.get("assumptions", []):
        refs = [
            str(ref)
            for ref in assumption.get("evidence_refs", [])
            if str(ref) in allowed
        ]
        assumption["evidence_refs"] = refs or [fallback]
    return updated


def _normalize_percentage_assumptions(
    assumptions: list[dict[str, Any]],
) -> None:
    for assumption in assumptions:
        key = str(assumption.get("key") or "")
        canonical_unit = PERCENT_ASSUMPTION_UNITS.get(key)
        if canonical_unit is None:
            continue
        value = assumption.get("value")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        unit = str(assumption.get("unit") or "").strip()
        normalized_unit = unit.casefold().replace(" ", "")
        if any(
            marker in normalized_unit
            for marker in ("%", "percent", "percentage", "pct", "百分", "百分点")
        ):
            assumption["unit"] = canonical_unit
            continue
        if any(
            marker in normalized_unit
            for marker in ("decimal", "fraction", "ratio", "小数")
        ):
            assumption["value"] = float(value) * 100
            assumption["unit"] = canonical_unit
            assumption["reason"] = (
                str(assumption.get("reason") or "")
                + "；已将小数口径统一换算为百分点"
            ).strip("；")
            continue
        if unit:
            raise JudgmentValidationError(
                f"assumption {key} must use percentage-point unit {canonical_unit}"
            )


def _required_return_floor_a(packet_summary: dict[str, Any]) -> float:
    return asset_type_defaults(packet_summary).required_return_a


def _ensure_conclusion_summary(judgment: dict[str, Any]) -> None:
    conclusion = judgment.get("conclusion")
    if not isinstance(conclusion, dict) or conclusion.get("summary"):
        return
    thesis = str(conclusion.get("thesis") or "").strip()
    thesis = re.sub(r"\s*事实依据\s*[:：].*$", "", thesis)
    thesis = re.sub(
        r"\b(?:fact|macro|quote|attempt|snap|model|assumption|parameter):"
        r"[A-Za-z0-9_.@:/-]+",
        "",
        thesis,
    )
    first = re.split(r"[。！？]", thesis, maxsplit=1)[0].strip()
    summary = first or "当前结论为观察等待。"
    if len(summary) > 110:
        summary = summary[:110].rstrip("，,；; ") + "。"
    elif not summary.endswith(("。", "！", "？")):
        summary += "。"
    conclusion["summary"] = summary


def _baseline_assumption(
    key: str,
    value: float,
    unit: str,
    reason: str,
    evidence_refs: list[str],
) -> dict[str, Any]:
    return {
        "key": key,
        "value": value,
        "unit": unit,
        "reason": reason,
        "evidence_refs": evidence_refs,
    }


def carry_forward_judgment(
    judgment: dict[str, Any],
    *,
    change_set: dict[str, Any],
    new_packet_sha256: str,
) -> dict[str, Any]:
    """Carry qualitative judgment to a deterministic-only update without an LLM."""

    if change_set.get("requires_judgment_llm") is not False:
        raise JudgmentCarryForwardError(
            "change set requires an LLM judgment update"
        )
    unsafe_changes = [
        change
        for change in change_set.get("changes", [])
        if change.get("requires_judgment_llm") is not False
    ]
    if unsafe_changes:
        raise JudgmentCarryForwardError(
            "one or more changes require an LLM judgment update"
        )
    _validate_business_analysis(
        judgment["business_analysis"],
        packet_summary={"evidence_index": []},
    )
    updated = copy.deepcopy(judgment)
    updated["packet_sha256"] = new_packet_sha256
    _ensure_conclusion_summary(updated)
    validate_contract("llm_judgment_v1", updated)
    return updated


def validate_patch_evidence(
    patch: dict[str, Any],
    *,
    packet_summary: dict[str, Any],
) -> None:
    validate_contract("llm_judgment_patch_v1", patch)
    allowed_refs = _allowed_refs(packet_summary)
    for index, operation in enumerate(patch["operations"]):
        _validate_refs(
            operation["evidence_refs"],
            allowed_refs,
            f"operations[{index}]",
        )


def apply_judgment_patch(
    current_judgment: dict[str, Any],
    patch: dict[str, Any],
    *,
    expected_base_sha256: str,
    expected_packet_sha256: str,
) -> tuple[dict[str, Any], str]:
    validate_contract("llm_judgment_patch_v1", patch)
    actual_base_sha256 = sha256_json(current_judgment)
    if actual_base_sha256 != expected_base_sha256:
        raise PatchBaseMismatch("judgment base hash does not match published base")
    if patch["base_judgment_sha256"] != expected_base_sha256:
        raise PatchBaseMismatch("patch targets a different base judgment")
    if patch["packet_sha256"] != expected_packet_sha256:
        raise PatchBaseMismatch("patch targets a different packet")

    updated = copy.deepcopy(current_judgment)
    updated["packet_sha256"] = expected_packet_sha256
    for operation in patch["operations"]:
        if operation["path"] == "/packet_sha256":
            if (
                operation["op"] != "replace"
                or operation["value"] != expected_packet_sha256
            ):
                raise InvalidPatch("packet binding must match the current packet")
            continue
        _apply_operation(updated, operation)
    _ensure_conclusion_summary(updated)
    validate_contract("llm_judgment_v1", updated)
    return updated, sha256_json(updated)


def _apply_operation(document: dict[str, Any], operation: dict[str, Any]) -> None:
    tokens = _parse_pointer(operation["path"])
    if not tokens or tokens[0] not in ALLOWED_TOP_LEVEL:
        raise InvalidPatch(
            f"judgment patch cannot modify top-level field: {operation['path']}"
        )
    parent: Any = document
    for token in tokens[:-1]:
        parent = _descend(parent, token)
    final = tokens[-1]
    op = operation["op"]
    if isinstance(parent, dict):
        _apply_mapping_op(parent, final, op, operation["value"])
    elif isinstance(parent, list):
        _apply_list_op(parent, final, op, operation["value"])
    else:
        raise InvalidPatch(f"cannot patch scalar at {operation['path']}")


def _parse_pointer(path: str) -> list[str]:
    if not path.startswith("/"):
        raise InvalidPatch("judgment patch path must be a JSON pointer")
    return [
        token.replace("~1", "/").replace("~0", "~")
        for token in path[1:].split("/")
    ]


def _descend(parent: Any, token: str) -> Any:
    if isinstance(parent, dict):
        if token not in parent:
            raise InvalidPatch(f"path segment does not exist: {token}")
        return parent[token]
    if isinstance(parent, list):
        index = _list_index(token, parent, allow_end=False)
        return parent[index]
    raise InvalidPatch("patch path descends through a scalar")


def _apply_mapping_op(
    parent: dict[str, Any],
    key: str,
    op: str,
    value: Any,
) -> None:
    if op == "remove":
        if key not in parent:
            raise InvalidPatch(f"cannot remove missing key: {key}")
        del parent[key]
    elif op == "replace":
        if key not in parent:
            raise InvalidPatch(f"cannot replace missing key: {key}")
        parent[key] = value
    elif op == "add":
        parent[key] = value
    else:
        raise InvalidPatch(f"unsupported patch operation: {op}")


def _apply_list_op(
    parent: list[Any],
    token: str,
    op: str,
    value: Any,
) -> None:
    if op == "add" and token == "-":
        parent.append(value)
        return
    index = _list_index(token, parent, allow_end=op == "add")
    if op == "remove":
        parent.pop(index)
    elif op == "replace":
        parent[index] = value
    elif op == "add":
        parent.insert(index, value)
    else:
        raise InvalidPatch(f"unsupported patch operation: {op}")


def _list_index(token: str, parent: list[Any], *, allow_end: bool) -> int:
    if not token.isdigit():
        raise InvalidPatch(f"list index must be numeric: {token}")
    index = int(token)
    limit = len(parent) if allow_end else len(parent) - 1
    if index < 0 or index > limit:
        raise InvalidPatch(f"list index out of range: {index}")
    return index


def _validate_refs(
    refs: list[str],
    allowed_refs: set[str],
    location: str,
) -> None:
    unresolved = sorted(set(refs) - allowed_refs)
    if unresolved:
        raise JudgmentValidationError(
            f"{location} has unresolved evidence refs: {', '.join(unresolved)}"
        )


def _allowed_refs(packet_summary: dict[str, Any]) -> set[str]:
    refs = {
        entry["ref"]
        for entry in packet_summary.get("evidence_index", [])
    }
    refs.update(
        entry["source_id"]
        for entry in packet_summary.get("evidence_index", [])
        if entry.get("source_id")
    )
    refs.update(
        metric["metric_id"]
        for metric in packet_summary.get("key_metrics", [])
    )
    return refs
