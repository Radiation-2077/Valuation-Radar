from __future__ import annotations

import copy
from typing import Any

from app.data.packet.contracts import validate_contract

FINANCIAL_METRICS = {
    "revenue",
    "net_profit_parent",
    "net_profit_deduct_parent",
    "operating_cash_flow",
    "equity_parent",
    "total_assets",
    "total_liabilities",
    "eps_basic",
    "eps_deduct_basic",
    "eps_ttm_basic",
    "eps_ttm_deduct_basic",
    "book_value_per_share",
    "book_value_parent",
    "roe_weighted",
    "roe_weighted_ytd",
    "roe_ttm",
    "normalized_roe_3y",
    "normalized_eps_cycle",
    "net_profit_ttm",
    "dividend.cash_per_share_ttm",
}
BUSINESS_METRICS = {
    "company.profile",
    "company.business_scope",
    "business.main_business",
    "business.segment_mix",
    "business.industry_background",
    "business.competitive_advantage",
}

METRIC_MODELS = {
    "quote": ("safety_margin", "expected_return_total"),
    "revenue": ("pb_roe", "normalized_earnings_pe"),
    "net_profit_parent": ("pb_roe", "normalized_earnings_pe"),
    "net_profit_ttm": ("pb_roe", "normalized_earnings_pe"),
    "roe_weighted": ("pb_roe",),
    "roe_weighted_ytd": ("pb_roe",),
    "roe_ttm": ("pb_roe",),
    "normalized_roe_3y": ("pb_roe",),
    "normalized_eps_cycle": ("normalized_earnings_pe",),
    "eps_ttm_deduct_basic": (
        "market_valuation_metrics",
        "normalized_earnings_pe",
        "peg",
    ),
    "eps_ttm_basic": (
        "market_valuation_metrics",
        "normalized_earnings_pe",
        "peg",
    ),
    "dividend.cash_per_share_ttm": (
        "market_valuation_metrics",
        "expected_return_total",
    ),
    "book_value_per_share": ("pb_roe",),
    "book_value_parent": ("pb_roe",),
    "valuation": ("index_percentile",),
}

CHANGE_SECTIONS = {
    "price_changed": ["dashboard", "valuation", "expected_return"],
    "new_financial_period": [
        "business",
        "quality",
        "model_analysis",
        "valuation",
        "risks",
        "conclusion",
    ],
    "financial_restatement": [
        "business",
        "quality",
        "model_analysis",
        "valuation",
        "risks",
        "conclusion",
    ],
    "model_version_changed": ["model_analysis", "valuation"],
    "classification_changed": ["quality", "cycle", "model_analysis", "valuation", "conclusion"],
    "model_output_changed": ["valuation", "expected_return", "risks", "conclusion"],
    "conclusion_threshold_crossed": ["conclusion", "risks"],
    "risk_logic_changed": ["risks", "conclusion"],
}


def detect_packet_changes(
    previous_packet: dict[str, Any] | None,
    current_packet: dict[str, Any],
    *,
    previous_bundle_sha256: str | None = None,
) -> dict[str, Any]:
    if previous_packet is None:
        change = _change(
            "initial_analysis",
            node_refs=[],
            affected_metrics=sorted(
                {
                    fact["metric_code"]
                    for fact in current_packet.get("facts", [])
                }
            ),
            affected_models=[
                "safety_margin",
                "expected_return_total",
                "pb_roe",
                "normalized_earnings_pe",
            ],
            affected_sections=[
                "business",
                "quality",
                "cycle",
                "model_analysis",
                "valuation",
                "position",
                "expected_return",
                "risks",
                "conclusion",
            ],
            materiality="high",
            requires_judgment_llm=True,
            reason="首次分析，需要完整判断和假设",
        )
        return _pre_model_set(
            previous_bundle_sha256,
            current_packet["packet_sha256"],
            [change],
        )

    changes: list[dict[str, Any]] = []
    previous_latest = _latest_facts(previous_packet)
    current_latest = _latest_facts(current_packet)

    price_changes = []
    for metric_code in sorted(_quote_metrics(current_latest)):
        previous = previous_latest.get(metric_code)
        current = current_latest.get(metric_code)
        if previous is None or current is None:
            continue
        if not _same_number(previous.get("value"), current.get("value")):
            price_changes.append(current["fact_id"])
    if price_changes:
        changes.append(
            _change(
                "price_changed",
                node_refs=price_changes,
                affected_metrics=["current_price", "safety_margin", "expected_return_total"],
                affected_models=["safety_margin", "expected_return_total"],
                affected_sections=CHANGE_SECTIONS["price_changed"],
                materiality="low",
                requires_judgment_llm=False,
                reason="仅行情价格变化，脚本可重算估值结果",
            )
        )

    new_periods: set[str] = set()
    restated: set[str] = set()
    for metric_code in sorted(FINANCIAL_METRICS):
        previous = previous_latest.get(metric_code)
        current = current_latest.get(metric_code)
        if current is None:
            continue
        if previous is None:
            new_periods.add(metric_code)
            continue
        previous_period = _date_text(previous.get("period_end"))
        current_period = _date_text(current.get("period_end"))
        if current_period > previous_period:
            new_periods.add(metric_code)
        elif current_period == previous_period and not _same_number(
            previous.get("value"),
            current.get("value"),
        ):
            restated.add(metric_code)
    if new_periods:
        changes.append(
            _change(
                "new_financial_period",
                node_refs=_fact_refs_for_metrics(current_packet, new_periods),
                affected_metrics=sorted(new_periods),
                affected_models=_models_for_metrics(new_periods),
                affected_sections=CHANGE_SECTIONS["new_financial_period"],
                materiality="high",
                requires_judgment_llm=True,
                reason="出现新的财务报告期，需要复核质量和核心假设",
            )
        )
    if restated:
        changes.append(
            _change(
                "financial_restatement",
                node_refs=_fact_refs_for_metrics(current_packet, restated),
                affected_metrics=sorted(restated),
                affected_models=_models_for_metrics(restated),
                affected_sections=CHANGE_SECTIONS["financial_restatement"],
                materiality="high",
                requires_judgment_llm=True,
                reason="同一报告期事实发生变化",
            )
        )

    business_changes: set[str] = set()
    for metric_code in sorted(BUSINESS_METRICS):
        previous = previous_latest.get(metric_code)
        current = current_latest.get(metric_code)
        if current is None:
            continue
        if previous is None or previous.get("value") != current.get("value"):
            business_changes.add(metric_code)
    if business_changes:
        changes.append(
            _change(
                "industry_evidence_changed",
                node_refs=_fact_refs_for_metrics(current_packet, business_changes),
                affected_metrics=sorted(business_changes),
                affected_models=[],
                affected_sections=[
                    "business",
                    "quality",
                    "cycle",
                    "risks",
                    "conclusion",
                ],
                materiality="high",
                requires_judgment_llm=True,
                reason="公司业务、收入结构或护城河证据发生变化",
            )
        )

    previous_versions = {
        metric["metric_code"]: metric.get("formula_version")
        for metric in previous_packet.get("derived_metrics", [])
    }
    current_versions = {
        metric["metric_code"]: metric.get("formula_version")
        for metric in current_packet.get("derived_metrics", [])
    }
    if previous_versions != current_versions:
        changes.append(
            _change(
                "model_version_changed",
                node_refs=[],
                affected_metrics=sorted(
                    key
                    for key in previous_versions.keys() | current_versions.keys()
                    if previous_versions.get(key) != current_versions.get(key)
                ),
                affected_models=["safety_margin", "expected_return_total"],
                affected_sections=CHANGE_SECTIONS["model_version_changed"],
                materiality="medium",
                requires_judgment_llm=False,
                reason="模型或派生公式版本发生变化",
            )
        )

    previous_paths = {
        item.get("path") for item in previous_packet.get("path_candidates", [])
    }
    current_paths = {
        item.get("path") for item in current_packet.get("path_candidates", [])
    }
    if previous_paths != current_paths:
        changes.append(
            _change(
                "classification_changed",
                node_refs=[],
                affected_metrics=[],
                affected_models=[],
                affected_sections=CHANGE_SECTIONS["classification_changed"],
                materiality="high",
                requires_judgment_llm=True,
                reason="估值路径分类发生变化",
            )
        )

    if not changes:
        changes.append(
            _change(
                "no_change",
                node_refs=[],
                affected_metrics=[],
                affected_models=[],
                affected_sections=[],
                materiality="low",
                requires_judgment_llm=False,
                reason="输入未发生实质变化",
            )
        )
    return _pre_model_set(
        previous_bundle_sha256,
        current_packet["packet_sha256"],
        changes,
    )


def detect_post_model_changes(
    pre_model_change_set: dict[str, Any],
    *,
    previous_results: list[dict[str, Any]],
    current_results: list[dict[str, Any]],
    conclusion_crossed: bool,
    risk_logic_changed: bool,
) -> dict[str, Any]:
    changes = copy.deepcopy(pre_model_change_set["changes"])
    output_changes = _model_output_changes(previous_results, current_results)
    if output_changes:
        changes.append(
            _change(
                "model_output_changed",
                node_refs=[],
                affected_metrics=sorted(output_changes),
                affected_models=sorted(output_changes),
                affected_sections=CHANGE_SECTIONS["model_output_changed"],
                materiality="medium",
                requires_judgment_llm=False,
                reason="确定性模型输出发生变化",
            )
        )
    if conclusion_crossed:
        changes.append(
            _change(
                "conclusion_threshold_crossed",
                node_refs=[],
                affected_metrics=["conclusion"],
                affected_models=sorted(output_changes),
                affected_sections=CHANGE_SECTIONS["conclusion_threshold_crossed"],
                materiality="high",
                requires_judgment_llm=False,
                reason="确定性结果跨越结论阈值",
            )
        )
    if risk_logic_changed:
        changes.append(
            _change(
                "risk_logic_changed",
                node_refs=[],
                affected_metrics=["risk_flags"],
                affected_models=sorted(output_changes),
                affected_sections=CHANGE_SECTIONS["risk_logic_changed"],
                materiality="high",
                requires_judgment_llm=False,
                reason="风险触发条件发生变化",
            )
        )

    requires_narrative = conclusion_crossed or risk_logic_changed
    for change in changes:
        change["requires_narrative_refresh"] = requires_narrative
    result = {
        **copy.deepcopy(pre_model_change_set),
        "phase": "final",
        "changes": changes,
        "affected_sections": sorted(
            {
                section
                for change in changes
                for section in change["affected_sections"]
            }
        ),
        "requires_narrative_refresh": requires_narrative,
    }
    validate_contract("change_set_v1", result)
    return result


def _pre_model_set(
    base_bundle_sha256: str | None,
    packet_sha256: str,
    changes: list[dict[str, Any]],
) -> dict[str, Any]:
    result = {
        "schema_version": "1.0",
        "phase": "pre_model",
        "base_bundle_sha256": base_bundle_sha256,
        "current_packet_sha256": packet_sha256,
        "changes": changes,
        "affected_sections": sorted(
            {
                section
                for change in changes
                for section in change["affected_sections"]
            }
        ),
        "requires_judgment_llm": any(
            change["requires_judgment_llm"] for change in changes
        ),
        "requires_narrative_refresh": None,
    }
    validate_contract("change_set_v1", result)
    return result


def _change(
    change_type: str,
    *,
    node_refs: list[str],
    affected_metrics: list[str],
    affected_models: list[str],
    affected_sections: list[str],
    materiality: str,
    requires_judgment_llm: bool,
    reason: str,
) -> dict[str, Any]:
    return {
        "change_type": change_type,
        "node_refs": node_refs,
        "affected_metrics": affected_metrics,
        "affected_models": affected_models,
        "affected_sections": affected_sections,
        "materiality": materiality,
        "requires_judgment_llm": requires_judgment_llm,
        "requires_narrative_refresh": None,
        "reason": reason,
    }


def _latest_facts(packet: dict[str, Any]) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for fact in packet.get("facts", []):
        current = latest.get(fact["metric_code"])
        if current is None or fact["period_end"] > current["period_end"]:
            latest[fact["metric_code"]] = fact
    return latest


def _quote_metrics(facts: dict[str, dict[str, Any]]) -> set[str]:
    return {
        metric_code
        for metric_code in facts
        if metric_code.startswith("quote.price_")
    }


def _models_for_metrics(metrics: set[str]) -> list[str]:
    models: set[str] = set()
    for metric in metrics:
        for key, values in METRIC_MODELS.items():
            if metric.startswith(key):
                models.update(values)
    return sorted(models)


def _fact_refs_for_metrics(
    packet: dict[str, Any],
    metrics: set[str],
) -> list[str]:
    latest_periods: dict[str, str] = {}
    for fact in packet.get("facts", []):
        code = fact["metric_code"]
        if code not in metrics:
            continue
        latest_periods[code] = max(
            latest_periods.get(code, ""),
            fact["period_end"],
        )
    return sorted(
        fact["fact_id"]
        for fact in packet.get("facts", [])
        if fact["metric_code"] in metrics
        and fact["period_end"] == latest_periods[fact["metric_code"]]
    )


def _same_number(left: object, right: object) -> bool:
    if not isinstance(left, (int, float)) or not isinstance(right, (int, float)):
        return left == right
    return abs(float(left) - float(right)) <= max(
        abs(float(left)),
        abs(float(right)),
        1,
    ) * 1e-9


def _date_text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _model_output_changes(
    previous_results: list[dict[str, Any]],
    current_results: list[dict[str, Any]],
) -> set[str]:
    previous = {
        result["model_id"]: result.get("outputs", {})
        for result in previous_results
    }
    current = {
        result["model_id"]: result.get("outputs", {})
        for result in current_results
    }
    changed: set[str] = set()
    for model_id in previous.keys() | current.keys():
        if previous.get(model_id, {}) != current.get(model_id, {}):
            changed.add(model_id)
    return changed
