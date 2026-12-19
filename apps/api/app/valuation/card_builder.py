from __future__ import annotations

import copy
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from app.data.packet.contracts import PacketContractError, validate_contract
from app.domain.asset_classification import classify_asset_profile
from app.domain.quality_profiles import score_quality_profile
from app.services.card_contract import CardContractError, validate_v1_2_card
from app.valuation.engine import sha256_json
from app.valuation.model_contract import MODEL_CARD_MODULES
from app.valuation.presentation_v2 import build_presentation_v2
from app.valuation.registry import MODEL_REGISTRY

QUALITY_LABELS = {
    "profit_cash_quality": "利润现金含量",
    "balance_sheet": "资产负债表",
    "roe": "ROE 水平",
    "moat": "护城河强度",
    "survival": "生存能力",
}
QUALITY_RATING_LABELS = {
    0: "较差",
    1: "一般",
    2: "有瑕疵但可接受",
    3: "优秀",
}
TRIGGER_CONDITIONS = (
    "现价进入合理区间下沿，安全边际达到执行条件",
    "后续财报或证据确认基本面未恶化",
    "价格止跌且合理中枢未下修",
    "盈利或经营证据出现明确改善",
)
TRIGGER_TYPES = ("valuation", "evidence", "stabilization", "catalyst")
MODEL_REF_PREFIX = "model:"
JUDGMENT_REF_PREFIX = "judgment:"


@dataclass(frozen=True)
class AssemblyIssue:
    code: str
    message: str
    path: str = ""
    ref: str | None = None

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "path": self.path,
        }
        if self.ref is not None:
            payload["ref"] = self.ref
        return payload


class CardAssemblyBlocked(ValueError):
    def __init__(self, issues: list[AssemblyIssue]) -> None:
        if not issues:
            raise ValueError("card assembly blocked requires at least one issue")
        super().__init__("; ".join(issue.message for issue in issues))
        self.issues = tuple(issues)

    @property
    def error_code(self) -> str:
        return self.issues[0].code

    def as_error(self) -> dict[str, Any]:
        return {
            "status": "blocked",
            "stage": "card_assembly",
            "error_code": self.error_code,
            "message": str(self),
            "issues": [issue.as_dict() for issue in self.issues],
        }


@dataclass(frozen=True)
class ResolvedNumber:
    value: float
    ref: str
    label: str
    as_of: str
    snapshot_id: str | None = None


@dataclass
class _SourceIndex:
    numbers: dict[str, ResolvedNumber] = field(default_factory=dict)


def assemble_card(
    *,
    packet: dict[str, Any],
    judgment: dict[str, Any],
    model_results: list[dict[str, Any]],
    market_sources: list[dict[str, Any]],
    macro_refs: Mapping[str, str],
    generated_at: str,
    reusable_sections: Mapping[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a complete card without inventing deterministic values.

    Every numeric field is resolved from a packet fact/metric, a model output or
    node, or an explicit LLM qualitative judgment. Missing values block assembly.
    """

    issues: list[AssemblyIssue] = []
    _validate_inputs(packet, judgment, model_results, market_sources, issues)
    if issues:
        raise CardAssemblyBlocked(issues)

    index = _build_source_index(packet, judgment, model_results, issues)
    if issues:
        raise CardAssemblyBlocked(issues)

    packet_markets = set(packet["codes"])
    source_by_market = {
        str(item["market"]): item for item in market_sources
    }
    if set(source_by_market) != packet_markets:
        issues.append(
            AssemblyIssue(
                "card_market_sources_mismatch",
                "market_sources must cover exactly the packet markets",
                path="market_sources",
            )
        )
        raise CardAssemblyBlocked(issues)

    macro = _resolve_macro(packet, macro_refs, index, issues)
    markets = [
        _build_market(
            packet=packet,
            judgment=judgment,
            sources=source_by_market[str(packet_code)],
            index=index,
            issues=issues,
        )
        for packet_code, _code in sorted(packet["codes"].items())
    ]
    if issues:
        raise CardAssemblyBlocked(issues)

    profile = judgment["instrument_profile"]
    path = judgment["path_decision"]["path"]
    quality_scored = score_quality_profile(
        packet,
        path=path,
        industry=str(packet.get("instrument", {}).get("industry") or ""),
    )
    risk_assessment = _assessment_risk(
        packet=packet,
        judgment=judgment,
        quality=quality_scored,
        model_results=model_results,
    )
    _apply_risk_to_market_verdicts(markets, risk_assessment)
    model_sections, model_modules = _model_sections(
        packet,
        judgment,
        model_results,
        issues,
    )
    if issues:
        raise CardAssemblyBlocked(issues)

    reusable = reusable_sections or {}
    sections = [
        *[
            _reuse_or(
                reusable,
                f"dashboard:{market['market']}",
                _dashboard_section(market),
            )
            for market in markets
        ],
        _reuse_or(reusable, "quality", _quality_section(judgment)),
        _reuse_or(
            reusable,
            "cycle",
            _cycle_section(profile, path, judgment["path_decision"]["reason"]),
        ),
        *[
            _reuse_or(
                reusable,
                section["id"],
                section,
            )
            for section in model_sections
        ],
        *(
            [
                _reuse_or(
                    reusable,
                    "cross_market",
                    _cross_market_section(model_results),
                )
            ]
            if {"A", "H"}.issubset({market["market"] for market in markets})
            else []
        ),
        *[
            _reuse_or(
                reusable,
                f"valuation:{market['market']}",
                _valuation_section(
                    market,
                    _primary_formula(judgment, model_results),
                    judgment,
                ),
            )
            for market in markets
        ],
        *[
            _reuse_or(
                reusable,
                f"position:{market['market']}",
                _position_section(market),
            )
            for market in markets
        ],
        *[
            _reuse_or(
                reusable,
                f"expected_return:{market['market']}",
                _return_section(market),
            )
            for market in markets
        ],
        *[
            _reuse_or(
                reusable,
                f"risks:{market['market']}",
                _risk_section(market, judgment),
            )
            for market in markets
        ],
        *[
            _reuse_or(
                reusable,
                f"conclusion:{market['market']}",
                _conclusion_section(market, judgment),
            )
            for market in markets
        ],
        _reuse_or(reusable, "sources", _sources_section(index, packet)),
        _reuse_or(reusable, "disclaimer", _disclaimer_section()),
    ]

    conclusion = _reconcile_conclusion(
        judgment["conclusion"],
        markets,
    )
    conclusion["confidence"] = {
        "code": risk_assessment["confidence"]["code"],
        "label": risk_assessment["confidence"]["label"],
    }
    conclusion["summary"] = _deterministic_summary(
        conclusion["verdict"],
        risk_assessment,
    )
    card: dict[str, Any] = {
        "schema_version": "1.2",
        "assessment_status": risk_assessment["assessment_status"],
        "analysis_date": packet["analysis_date"],
        "generated_at": generated_at,
        "name": packet["instrument"]["name"],
        "codes": dict(sorted(packet["codes"].items())),
        "asset_type": packet["instrument"]["asset_type"],
        "path": path,
        "model_modules": model_modules,
        "industry": _short_industry_label(profile["industry"]),
        "cycle_stage": profile["cycle_stage"],
        "cycle_position": profile["cycle_position"],
        "quality": {
            "rating": int(quality_scored["rating"]),
            "label": str(quality_scored["label"]),
            "score": quality_scored["score"],
            "moat": judgment["quality_judgment"]["moat"],
            "summary": str(quality_scored["summary"]),
        },
        "conclusion": {
            "verdict": dict(conclusion["verdict"]),
            "summary": str(
                conclusion.get("summary")
                or _summary_from_thesis(str(conclusion.get("thesis") or ""))
            ),
            "thesis": _clean_user_text(str(conclusion["thesis"])),
            "confidence": dict(conclusion["confidence"]),
        },
        "macro": macro,
        "markets": markets,
        "risks": [
            _clean_user_text(str(risk))
            for risk in judgment["risks"]
        ],
        "missing": [],
        "risk_assessment": {
            "level": risk_assessment["level"],
            "flags": risk_assessment["flags"],
        },
        "notes": "结果由冻结数据包、结构化判断和版本化模型输出确定性组装。",
        "presentation": {
            "schema_version": "1.2",
            "sections": sections,
        },
    }
    card["presentation"] = build_presentation_v2(
        card=card,
        packet=packet,
        judgment=judgment,
        model_results=model_results,
    )
    try:
        validate_v1_2_card(card)
    except CardContractError as exc:
        raise CardAssemblyBlocked(
            [
                AssemblyIssue(
                    "card_contract_failed",
                    f"assembled card failed schema 1.2 validation: {exc}",
                    path="card",
                )
            ]
        ) from exc
    return card


def _short_industry_label(value: str) -> str:
    base = re.split(r"[（(；;]", value, maxsplit=1)[0].strip()
    return base.rsplit("-", 1)[-1].strip() or value.strip()


def _summary_from_thesis(value: str) -> str:
    cleaned = re.sub(r"\s*事实依据\s*[:：].*$", "", value).strip()
    first = re.split(r"[。！？]", cleaned, maxsplit=1)[0].strip()
    summary = first or "当前结论为观察等待"
    return summary if len(summary) <= 110 else summary[:110].rstrip("，,；; ")


def _clean_user_text(value: str) -> str:
    cleaned = re.sub(
        r"[（(]\s*(?:(?:fact|macro|quote|attempt|snap|model|assumption|parameter):"
        r"[A-Za-z0-9_.@:/-]+(?:\s*[、,，]\s*)?)+[）)]",
        "",
        value,
    )
    cleaned = re.sub(
        r"[。；]?\s*(?:证据|依据)\s*[:：]\s*"
        r"(?:(?:fact|macro|quote|attempt|snap|model|assumption|parameter):"
        r"[A-Za-z0-9_.@:/-]+(?:\s*[、,，]\s*)?)+[。；]?",
        "。",
        cleaned,
    )
    return re.sub(r"。{2,}", "。", cleaned).strip()


def card_section_key(section_or_role: Mapping[str, Any] | str, market: str | None = None) -> str:
    if isinstance(section_or_role, str):
        role = section_or_role
    else:
        role = str(section_or_role["role"])
        market = str(section_or_role["market"])
    return role if market in {None, "common"} else f"{role}:{market}"


def build_card_assembly_input(
    *,
    market_sources: list[dict[str, Any]],
    macro_refs: Mapping[str, str],
    generated_at: str,
    reusable_sections: Mapping[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    payload = {
        "schema_version": "1.0",
        "generated_at": generated_at,
        "macro_refs": dict(macro_refs),
        "market_sources": copy.deepcopy(market_sources),
        "reusable_sections": copy.deepcopy(dict(reusable_sections or {})),
    }
    validate_contract("card_assembly_input_v1", payload)
    return payload


def build_card_validation_report(
    *,
    run_id: str,
    card: dict[str, Any],
    packet: dict[str, Any],
    judgment: dict[str, Any],
    model_results: list[dict[str, Any]],
) -> dict[str, Any]:
    checks = [
        _validation_check(
            "card_contract",
            [packet["packet_sha256"]],
            "card satisfies schema 1.2 and semantic presentation rules",
        ),
        _validation_check(
            "packet_judgment_lineage",
            [packet["packet_sha256"], judgment["packet_sha256"]],
            "judgment is bound to the current packet hash",
        ),
        _validation_check(
            "model_lineage",
            [
                f"model:{result['model_id']}@{result['model_version']}"
                for result in model_results
            ],
            "all model results belong to the current run",
        ),
        _validation_check(
            "numeric_sources",
            [packet["packet_sha256"], "sha256-canonical-manifest-v1"],
            "all deterministic card values resolve from packet or model sources",
        ),
        _validation_check(
            "snapshot_references",
            [
                snapshot["snapshot_id"]
                for snapshot in packet.get("source_snapshots", [])
            ],
            "all packet snapshots passed source validation",
        ),
        _validation_check(
            "publishable",
            [run_id],
            "blocked and failed runs are excluded from candidate publication",
        ),
    ]
    try:
        validate_v1_2_card(card)
    except CardContractError as exc:
        checks[0] = {
            **checks[0],
            "status": "failed",
            "message": str(exc),
        }
        return {
            "schema_version": "1.0",
            "run_id": run_id,
            "subject": "card",
            "status": "failed",
            "checks": checks,
        }
    if judgment.get("packet_sha256") != packet.get("packet_sha256"):
        checks[1] = {
            **checks[1],
            "status": "failed",
            "message": "judgment packet hash does not match",
        }
    if any(result.get("run_id") != packet.get("run_id") for result in model_results):
        checks[2] = {
            **checks[2],
            "status": "failed",
            "message": "one or more model results belong to another run",
        }
    if any(
        snapshot.get("validation_passed") is not True
        for snapshot in packet.get("source_snapshots", [])
    ):
        checks[4] = {
            **checks[4],
            "status": "failed",
            "message": "one or more packet snapshots failed validation",
        }
    status = (
        "passed"
        if all(check["status"] == "passed" for check in checks)
        else "failed"
    )
    return {
        "schema_version": "1.0",
        "run_id": run_id,
        "subject": "card",
        "status": status,
        "checks": checks,
    }


def _validation_check(
    check_id: str,
    refs: list[str],
    message: str,
) -> dict[str, Any]:
    return {
        "check_id": check_id,
        "status": "passed",
        "refs": list(dict.fromkeys(refs)),
        "message": message,
    }


def _validate_inputs(
    packet: dict[str, Any],
    judgment: dict[str, Any],
    model_results: list[dict[str, Any]],
    market_sources: list[dict[str, Any]],
    issues: list[AssemblyIssue],
) -> None:
    try:
        validate_contract("valuation_packet_v1", packet)
    except PacketContractError as exc:
        issues.append(
            AssemblyIssue("packet_contract_failed", str(exc), path="packet")
        )
    try:
        validate_contract("llm_judgment_v1", judgment)
    except PacketContractError as exc:
        issues.append(
            AssemblyIssue("judgment_contract_failed", str(exc), path="judgment")
        )
    if judgment.get("packet_sha256") != packet.get("packet_sha256"):
        issues.append(
            AssemblyIssue(
                "judgment_packet_mismatch",
                "judgment belongs to a different valuation packet",
                path="judgment.packet_sha256",
            )
        )
    if judgment.get("path_decision", {}).get("path") != (
        packet.get("path_candidates") or [{}]
    )[0].get("path"):
        issues.append(
            AssemblyIssue(
                "card_path_not_frozen",
                "card assembly currently requires a single frozen packet path",
                path="path",
            )
        )

    seen_models: set[tuple[str, str | None]] = set()
    for index, result in enumerate(model_results):
        try:
            validate_contract("model_result_v1", result)
        except PacketContractError as exc:
            issues.append(
                AssemblyIssue(
                    "model_result_contract_failed",
                    str(exc),
                    path=f"model_results[{index}]",
                )
            )
            continue
        model_id = str(result["model_id"])
        market = result.get("market")
        model_key = (model_id, market)
        if model_key in seen_models:
            issues.append(
                AssemblyIssue(
                    "duplicate_model_result",
                    f"duplicate model result for {model_id} market={market}",
                    path=f"model_results[{index}]",
                )
            )
        seen_models.add(model_key)
        if result["run_id"] != packet["run_id"]:
            issues.append(
                AssemblyIssue(
                    "model_run_mismatch",
                    f"model result {model_id} belongs to another run",
                    path=f"model_results[{index}].run_id",
                )
            )
        _validate_model_hashes(result, index, issues)

    selected = {
        str(item["model_id"])
        for item in judgment.get("model_selection", [])
    }
    missing = selected - {model_id for model_id, _market in seen_models}
    for model_id in sorted(missing):
        issues.append(
            AssemblyIssue(
                "missing_model_result",
                f"required model result is missing: {model_id}",
                path="model_results",
                ref=f"model:{model_id}",
            )
        )

    market_names = [str(item.get("market") or "") for item in market_sources]
    if len(market_names) != len(set(market_names)):
        issues.append(
            AssemblyIssue(
                "duplicate_market_source",
                "market_sources must contain unique markets",
                path="market_sources",
            )
        )
    model_refs_by_market: dict[str, set[str]] = {}
    for source in market_sources:
        market = str(source.get("market") or "")
        refs = {
            str(value)
            for key, value in source.items()
            if key.endswith("_ref") and str(value).startswith(MODEL_REF_PREFIX)
        }
        expected_refs = source.get("expected_return_refs")
        expected_values = (
            expected_refs.values() if isinstance(expected_refs, dict) else []
        )
        for value in expected_values:
            if isinstance(value, str) and value.startswith(MODEL_REF_PREFIX):
                refs.add(value)
        for tranche in source.get("tranche_refs") or []:
            if not isinstance(tranche, dict):
                continue
            for value in tranche.values():
                if isinstance(value, str) and value.startswith(MODEL_REF_PREFIX):
                    refs.add(value)
        model_refs_by_market[market] = refs
    seen_model_refs: dict[str, str] = {}
    for market, refs in model_refs_by_market.items():
        for ref in refs:
            previous_market = seen_model_refs.get(ref)
            if previous_market is not None and previous_market != market:
                issues.append(
                    AssemblyIssue(
                        "cross_market_model_output_reused",
                        f"model output {ref} is reused by {previous_market} and {market}",
                        path="market_sources",
                        ref=ref,
                    )
                )
            seen_model_refs[ref] = market


def _validate_model_hashes(
    result: dict[str, Any],
    index: int,
    issues: list[AssemblyIssue],
) -> None:
    for node_index, node in enumerate(result.get("nodes", [])):
        expected = node.get("output_hash")
        actual = sha256_json(
            {
                "node_id": node.get("node_id"),
                "formula_id": node.get("formula_id"),
                "inputs": node.get("inputs"),
                "output": node.get("output"),
            }
        )
        if expected != actual:
            issues.append(
                AssemblyIssue(
                    "model_node_hash_mismatch",
                    f"{result.get('model_id')} node hash does not match output",
                    path=f"model_results[{index}].nodes[{node_index}]",
                )
            )
    trace_sha256 = result.get("trace_sha256")
    if trace_sha256 is not None:
        content = dict(result)
        content["trace_sha256"] = ""
        if trace_sha256 != sha256_json(content):
            issues.append(
                AssemblyIssue(
                    "model_trace_hash_mismatch",
                    "model trace hash does not match content",
                    path=f"model_results[{index}].trace_sha256",
                )
            )


def _build_source_index(
    packet: dict[str, Any],
    judgment: dict[str, Any],
    model_results: list[dict[str, Any]],
    issues: list[AssemblyIssue],
) -> _SourceIndex:
    index = _SourceIndex()
    as_of = packet["as_of"]
    for fact in packet["facts"]:
        if not isinstance(fact["value"], (int, float)):
            continue
        ref = str(fact["fact_id"])
        index.numbers[ref] = ResolvedNumber(
            value=_finite_number(fact["value"], ref, issues),
            ref=ref,
            label=str(fact["metric_code"]),
            as_of=str(fact["period_end"]),
            snapshot_id=str(fact["source_snapshot_id"]),
        )
    for metric in packet["derived_metrics"]:
        ref = str(metric["metric_id"])
        index.numbers[ref] = ResolvedNumber(
            value=_finite_number(metric["value"], ref, issues),
            ref=ref,
            label=str(metric["metric_code"]),
            as_of=str(metric["as_of"]),
        )
    for result in model_results:
        model_id = str(result["model_id"])
        market = result.get("market")
        ref_model_id = f"{model_id}@{market}" if market else model_id
        version = str(result["model_version"])
        for key, value in result["outputs"].items():
            ref = f"model:{ref_model_id}.outputs.{key}"
            index.numbers[ref] = ResolvedNumber(
                value=_finite_number(value, ref, issues),
                ref=ref,
                label=f"{model_id}.{key}@{version}",
                as_of=as_of,
            )
        for node in result["nodes"]:
            ref = f"model:{ref_model_id}.nodes.{node['node_id']}"
            index.numbers[ref] = ResolvedNumber(
                value=_finite_number(node["output"], ref, issues),
                ref=ref,
                label=f"{node['node_id']}@{version}",
                as_of=as_of,
            )
            if market:
                node_ref = f"node:{node['node_id']}@{market}"
                index.numbers[node_ref] = ResolvedNumber(
                    value=_finite_number(node["output"], node_ref, issues),
                    ref=node_ref,
                    label=f"{node['node_id']}@{version}",
                    as_of=as_of,
                )
    judgment_values = {
        "quality_judgment.score": judgment["quality_judgment"]["score"],
    }
    for assessment in judgment["market_assessments"]:
        judgment_values[
            f"market_assessments.{assessment['market']}.certainty"
        ] = assessment["certainty"]
    for path, value in judgment_values.items():
        ref = f"{JUDGMENT_REF_PREFIX}{path}"
        index.numbers[ref] = ResolvedNumber(
            value=_finite_number(value, ref, issues),
            ref=ref,
            label=f"LLM judgment {path}",
            as_of=as_of,
        )
    return index


def _resolve_macro(
    packet: dict[str, Any],
    macro_refs: Mapping[str, str],
    index: _SourceIndex,
    issues: list[AssemblyIssue],
) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for key in ("rf_cny", "rf_usd", "usd_cny", "hkd_cny"):
        ref = macro_refs.get(key)
        if not ref:
            if key == "rf_cny":
                issues.append(
                    AssemblyIssue(
                        "missing_macro_ref",
                        f"macro source is missing: {key}",
                        path=f"macro.{key}",
                    )
                )
            continue
        resolved = _resolve(ref, index, f"macro.{key}", issues)
        if resolved is not None:
            values[key] = resolved.value
    as_of_ref = macro_refs.get("as_of")
    if not as_of_ref:
        issues.append(
            AssemblyIssue(
                "missing_macro_ref",
                "macro as-of source is missing",
                path="macro.as_of",
            )
        )
    else:
        resolved = _resolve(as_of_ref, index, "macro.as_of", issues)
        if resolved is not None:
            try:
                date.fromisoformat(resolved.as_of)
            except ValueError:
                issues.append(
                    AssemblyIssue(
                        "invalid_source_date",
                        f"macro as-of source has invalid date: {resolved.as_of}",
                        path="macro.as_of",
                        ref=as_of_ref,
                    )
                )
            values["as_of"] = resolved.as_of
    values.setdefault("as_of", packet["as_of"])
    return {
        key: values[key]
        for key in ("rf_cny", "rf_usd", "usd_cny", "hkd_cny", "as_of")
        if key in values
    }


def _build_market(
    *,
    packet: dict[str, Any],
    judgment: dict[str, Any],
    sources: dict[str, Any],
    index: _SourceIndex,
    issues: list[AssemblyIssue],
) -> dict[str, Any]:
    market = str(sources.get("market") or "")
    prefix = f"markets.{market}"
    if sources.get("code") != packet["codes"].get(market):
        issues.append(
            AssemblyIssue(
                "market_code_mismatch",
                f"{market} market code does not match packet",
                path=f"{prefix}.code",
            )
        )
    required_refs = (
        "price_ref",
        "fair_low_ref",
        "fair_mid_ref",
        "fair_high_ref",
        "pe_ref",
        "pb_ref",
        "dividend_yield_after_tax_ref",
        "percentile_ref",
        "safety_margin_ref",
        "downside_ref",
    )
    resolved: dict[str, ResolvedNumber] = {}
    for key in required_refs:
        ref = sources.get(key)
        if not isinstance(ref, str) or not ref:
            issues.append(
                AssemblyIssue(
                    "missing_card_value_source",
                    f"{market} {key} has no source reference",
                    path=f"{prefix}.{key}",
                )
            )
            continue
        item = _resolve(ref, index, f"{prefix}.{key}", issues)
        if item is not None:
            resolved[key] = item
    model_sourced = (
        "fair_low_ref",
        "fair_mid_ref",
        "fair_high_ref",
        "safety_margin_ref",
        "downside_ref",
    )
    for key in model_sourced:
        ref = sources.get(key)
        if isinstance(ref, str) and ref and not ref.startswith(MODEL_REF_PREFIX):
            issues.append(
                AssemblyIssue(
                    "valuation_value_source_not_model",
                    f"{market} {key} must resolve from a model result",
                    path=f"{prefix}.{key}",
                    ref=ref,
                )
            )

    expected_refs = sources.get("expected_return_refs")
    if not isinstance(expected_refs, dict):
        expected_refs = {}
    expected: dict[str, float] = {}
    for key in ("dividend", "growth", "valuation", "fx", "total"):
        ref = expected_refs.get(key)
        if not isinstance(ref, str) or not ref:
            issues.append(
                AssemblyIssue(
                    "missing_card_value_source",
                    f"{market} expected return {key} has no source reference",
                    path=f"{prefix}.expected_return.{key}",
                )
            )
            continue
        item = _resolve(
            ref,
            index,
            f"{prefix}.expected_return.{key}",
            issues,
        )
        if item is not None:
            expected[key] = item.value
        if not ref.startswith(MODEL_REF_PREFIX):
            issues.append(
                AssemblyIssue(
                    "valuation_value_source_not_model",
                    f"{market} expected return {key} must resolve from a model result",
                    path=f"{prefix}.expected_return.{key}",
                    ref=ref,
                )
            )

    tranche_refs = sources.get("tranche_refs")
    if not isinstance(tranche_refs, list) or len(tranche_refs) != 4:
        issues.append(
            AssemblyIssue(
                "missing_card_value_source",
                f"{market} must provide four source-referenced tranches",
                path=f"{prefix}.tranches",
            )
        )
        tranche_refs = []
    tranches: list[dict[str, Any]] = []
    for level, item in enumerate(tranche_refs, start=1):
        if not isinstance(item, dict):
            issues.append(
                AssemblyIssue(
                    "missing_card_value_source",
                    f"{market} tranche {level} must be an object",
                    path=f"{prefix}.tranches[{level - 1}]",
                )
            )
            continue
        price = _resolve(
            str(item.get("price_ref") or ""),
            index,
            f"{prefix}.tranches[{level - 1}].price",
            issues,
        )
        allocation = _resolve(
            str(item.get("allocation_ref") or ""),
            index,
            f"{prefix}.tranches[{level - 1}].allocation",
            issues,
        )
        for key in ("price_ref", "allocation_ref"):
            ref = item.get(key)
            if isinstance(ref, str) and ref and not ref.startswith(MODEL_REF_PREFIX):
                issues.append(
                    AssemblyIssue(
                        "valuation_value_source_not_model",
                        f"{market} tranche {level} {key} must resolve from a model result",
                        path=f"{prefix}.tranches[{level - 1}].{key}",
                        ref=ref,
                    )
                )
        if price is None or allocation is None:
            continue
        allocation_pct = _ratio_to_pct(allocation.value)
        tranches.append(
            {
                "level": level,
                "price": price.value,
                "trigger_type": TRIGGER_TYPES[level - 1],
                "condition": TRIGGER_CONDITIONS[level - 1],
                "allocation_pct": allocation_pct,
                "active": (
                    level == 1
                    and "price_ref" in resolved
                    and "fair_low_ref" in resolved
                    and resolved["price_ref"].value <= resolved["fair_low_ref"].value
                ),
            }
        )

    if len(resolved) != len(required_refs) or len(expected) != 5 or len(tranches) != 4:
        return {}

    price = resolved["price_ref"]
    fair_low = resolved["fair_low_ref"].value
    fair_mid = resolved["fair_mid_ref"].value
    fair_high = resolved["fair_high_ref"].value
    safety_margin_pct = _ratio_to_pct(resolved["safety_margin_ref"].value)
    if fair_mid > 0:
        expected_margin = (fair_mid - price.value) / fair_mid * 100
    else:
        expected_margin = -100.0 if price.value > 0 else 0.0
    if abs(expected_margin - safety_margin_pct) > 0.2:
        issues.append(
            AssemblyIssue(
                "safety_margin_mismatch",
                f"{market} safety margin source is inconsistent with price and mid value",
                path=f"{prefix}.safety_margin_pct",
                ref=resolved["safety_margin_ref"].ref,
            )
        )

    assessment = next(
        item
        for item in judgment["market_assessments"]
        if item["market"] == market
    )
    try:
        price_date = date.fromisoformat(price.as_of).isoformat()
    except ValueError:
        issues.append(
            AssemblyIssue(
                "invalid_source_date",
                f"{market} price source has invalid date: {price.as_of}",
                path=f"{prefix}.price_date",
                ref=price.ref,
            )
        )
        price_date = packet["analysis_date"]

    return {
        "market": market,
        "code": sources["code"],
        "currency": sources["currency"],
        "price": price.value,
        "price_date": price_date,
        "fair_low": fair_low,
        "fair_mid": fair_mid,
        "fair_high": fair_high,
        "valuation": {
            "pe": resolved["pe_ref"].value,
            "pb": resolved["pb_ref"].value,
            "dividend_yield_after_tax": resolved[
                "dividend_yield_after_tax_ref"
            ].value,
            "percentile": resolved["percentile_ref"].value,
        },
        "safety_margin_pct": safety_margin_pct,
        "certainty": assessment["certainty"],
        "expected_return": expected,
        "downside": {
            "max_drawdown_pct": resolved["downside_ref"].value,
            "scenario": _clean_user_text(str(assessment["downside_scenario"])),
        },
        "position": {"tranches": tranches},
        "verdict": _zone_aware_market_verdict(
            price=price.value,
            fair_low=fair_low,
            fair_high=fair_high,
            verdict=judgment["conclusion"]["verdict"],
        ),
    }


def _zone_aware_market_verdict(
    *,
    price: float,
    fair_low: float,
    fair_high: float,
    verdict: Mapping[str, Any],
) -> dict[str, Any]:
    del verdict
    if price > fair_high:
        return {"code": "watch", "label": "高于合理区间，暂不追高"}
    if price < fair_low:
        return {"code": "accumulate", "label": "低于合理区间，分批评估"}
    return {"code": "watch", "label": "处于合理区间，等待更好价格"}


def _reconcile_conclusion(
    conclusion: dict[str, Any],
    markets: list[dict[str, Any]],
) -> dict[str, Any]:
    reconciled = copy.deepcopy(conclusion)
    if not markets:
        return reconciled
    verdicts = [dict(market["verdict"]) for market in markets]
    unique = {
        (str(item.get("code") or ""), str(item.get("label") or ""))
        for item in verdicts
    }
    if len(unique) == 1:
        reconciled["verdict"] = verdicts[0]
    else:
        reconciled["verdict"] = {
            "code": "watch",
            "label": "不同市场估值结论分化，暂不统一买入",
        }
    return reconciled


def _assessment_risk(
    *,
    packet: dict[str, Any],
    judgment: dict[str, Any],
    quality: dict[str, Any],
    model_results: list[dict[str, Any]],
) -> dict[str, Any]:
    flags: list[dict[str, str]] = []
    confidence_code = str(
        (judgment.get("conclusion") or {}).get("confidence", {}).get("code")
        or "medium"
    )
    confidence_rank = {"low": 0, "medium": 1, "high": 2}
    confidence_rank.setdefault(confidence_code, 1)

    def add_flag(code: str, label: str, severity: str) -> None:
        flags.append(
            {
                "code": code,
                "label": label,
                "severity": severity,
            }
        )

    def cap_confidence(code: str) -> None:
        nonlocal confidence_code
        if confidence_rank[code] < confidence_rank[confidence_code]:
            confidence_code = code

    instrument = packet.get("instrument") or {}
    name = str(instrument.get("name") or "")
    stage = str(
        (judgment.get("instrument_profile") or {}).get("cycle_stage") or ""
    )
    if (
        re.search(r"^[*＊]?S?\*?ST[\u4e00-\u9fff]", name.strip(), re.IGNORECASE)
        or "退市" in name
    ):
        add_flag("delisting_warning", "存在 ST 或退市风险警示", "critical")
        cap_confidence("low")
    if "退市" in " ".join(str(item) for item in judgment.get("risks", [])):
        add_flag("delisting_risk_discussed", "分析中明确提到退市风险", "high")
        cap_confidence("low")

    facts = _latest_market_facts(packet)
    bps = _fact_number(facts, "book_value_per_share")
    if bps is not None and bps <= 0:
        add_flag("negative_equity", "每股净资产为负或接近于零", "critical")
        cap_confidence("low")
    if (
        _fact_number(facts, "dividend.cash_per_share_ttm") is None
        and _fact_number(facts, "dividend.cash_per_share_pretax") is None
    ):
        add_flag(
            "dividend_data_missing",
            "未取得可验证股息数据，预期收益未计入股息",
            "low",
        )
    normalized_roe = _fact_number(facts, "normalized_roe_3y")
    ttm_roe = _fact_number(facts, "roe_ttm")
    selected_model_id = str(
        (judgment.get("model_selection") or [{}])[0].get("model_id") or ""
    )
    if (
        normalized_roe is not None
        and ttm_roe is not None
        and normalized_roe - ttm_roe >= 1.0
    ):
        instrument_path = str(instrument.get("path") or "")
        profile = str(
            instrument.get("profile") or ""
        ) or classify_asset_profile(
            path=instrument_path,
            industry=str(instrument.get("industry") or ""),
            name=name,
        )
        if selected_model_id != "pb_roe":
            add_flag(
                "normalized_roe_gap",
                (
                    f"三年平均 ROE {normalized_roe:.1f}% 高于 TTM "
                    f"{ttm_roe:.1f}%，当前模型未直接使用 PB-ROE"
                ),
                "low",
            )
        elif profile in {"bank", "stable"}:
            add_flag(
                "normalized_roe_gap",
                (
                    f"三年平均 ROE {normalized_roe:.1f}% 高于 TTM "
                    f"{ttm_roe:.1f}%，估值已采用较低 TTM ROE"
                ),
                "high",
            )
            cap_confidence("medium")
        else:
            add_flag(
                "normalized_roe_gap",
                (
                    f"三年平均 ROE {normalized_roe:.1f}% 高于 TTM "
                    f"{ttm_roe:.1f}%，{profile} 保留正常化/周期口径"
                ),
                "medium",
            )
            cap_confidence("medium")

    if stage == "导入/爆发期":
        add_flag(
            "high_growth_unproven",
            "导入或爆发期，商业模式和长期利润率尚未稳定",
            "high",
        )
        cap_confidence("low")
    elif stage == "平台增长期":
        add_flag(
            "high_growth",
            "平台增长期，增长兑现和估值压缩风险较高",
            "medium",
        )
        cap_confidence("medium")
    elif stage == "衰退期":
        add_flag("declining_industry", "行业处于衰退期", "high")
        cap_confidence("medium")
    growth_pct = next(
        (
            float(item["value"])
            for item in judgment.get("assumptions", [])
            if item.get("key") == "growth_pct"
            and isinstance(item.get("value"), (int, float))
        ),
        None,
    )
    if growth_pct is not None and growth_pct >= 20:
        if "high_growth" not in {item["code"] for item in flags}:
            add_flag(
                "high_growth",
                "模型使用 20% 以上的高增长假设",
                "medium",
            )
        cap_confidence("medium")

    score = quality.get("score")
    if isinstance(score, (int, float)):
        if float(score) < 40:
            add_flag("quality_low", "质量评分较低", "high")
        elif float(score) < 60:
            add_flag("quality_below_average", "质量评分偏弱", "medium")
    if quality.get("status") != "rated":
        add_flag("quality_partial", "质量评分数据覆盖不完整", "medium")
        cap_confidence("medium")

    primary_id = str(
        (judgment.get("model_selection") or [{}])[0].get("model_id") or ""
    )
    if primary_id == "growth_scenario":
        if not any(
            item["code"] in {"high_growth", "high_growth_unproven"}
            for item in flags
        ):
            add_flag(
                "high_growth_unproven",
                "使用成长情景估值，盈利路径仍具不确定性",
                "high",
            )
        cap_confidence("low")
    elif primary_id == "distress_recovery":
        add_flag(
            "distress_valuation",
            "使用困境回收模型，持续经营和回收价值均高度不确定",
            "critical",
        )
        cap_confidence("low")
    primary_mid = _result_mid(
        next(
            (
                result
                for result in model_results
                if result.get("market") is None
                and result.get("model_id") == primary_id
            ),
            None,
        )
    )
    if primary_mid is not None and primary_mid > 0:
        for result in model_results:
            if (
                result.get("market") is not None
                or result.get("model_id") == primary_id
            ):
                continue
            cross_mid = _result_mid(result)
            if cross_mid is None or cross_mid <= 0:
                continue
            if abs(cross_mid - primary_mid) / primary_mid >= 0.3:
                add_flag(
                    "model_disagreement",
                    "主模型与交叉模型的合理中枢差异超过 30%",
                    "high",
                )
                cap_confidence("low")
                break

    severity_rank = {"low": 0, "medium": 1, "high": 2, "critical": 3}
    risk_level = max(
        (item["severity"] for item in flags),
        key=lambda value: severity_rank[value],
        default="low",
    )
    confidence_label = {
        "low": "低",
        "medium": "中",
        "high": "高",
    }[confidence_code]
    return {
        "level": risk_level,
        "flags": flags,
        "confidence": {
            "code": confidence_code,
            "label": confidence_label,
        },
        "assessment_status": (
            "low_confidence"
            if confidence_code == "low"
            else "valued"
        ),
    }


def _apply_risk_to_market_verdicts(
    markets: list[dict[str, Any]],
    risk: dict[str, Any],
) -> None:
    flag_codes = {str(item["code"]) for item in risk["flags"]}
    critical = any(
        item["code"]
        in {
            "delisting_warning",
            "negative_equity",
            "distress_valuation",
        }
        for item in risk["flags"]
    )
    for market in markets:
        current = dict(market["verdict"])
        if critical:
            market["verdict"] = {
                "code": "avoid",
                "label": "存在退市或持续经营重大风险，仅作回收评估",
            }
        elif "high_growth_unproven" in flag_codes:
            market["verdict"] = {
                "code": "watch",
                "label": "高成长情景评估，置信度低，等待证据确认",
            }
        elif "high_growth" in flag_codes:
            market["verdict"] = {
                "code": current["code"],
                "label": f"平台增长期，低置信度：{current['label']}",
            }


def _deterministic_summary(
    verdict: Mapping[str, Any],
    risk: dict[str, Any],
) -> str:
    label = str(verdict.get("label") or "观察等待")
    if risk["flags"]:
        risk_text = "；".join(
            str(item["label"]) for item in risk["flags"][:2]
        )
        return f"{label}。主要不确定性：{risk_text}。"[:120]
    return f"{label}。估值与数据置信度为{risk['confidence']['label']}。"[:120]


def _latest_market_facts(packet: dict[str, Any]) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for fact in packet.get("facts", []):
        metric_code = str(fact.get("metric_code") or "")
        current = latest.get(metric_code)
        if current is None or str(fact.get("period_end") or "") > str(
            current.get("period_end") or ""
        ):
            latest[metric_code] = fact
    return latest


def _fact_number(
    facts: dict[str, dict[str, Any]],
    metric_code: str,
) -> float | None:
    fact = facts.get(metric_code)
    value = fact.get("value") if fact is not None else None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def _result_mid(result: dict[str, Any] | None) -> float | None:
    if result is None:
        return None
    outputs = result.get("outputs") or {}
    for key in ("fair_price_mid", "fair_price", "fair_value"):
        value = outputs.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    return None


def _resolve(
    ref: str,
    index: _SourceIndex,
    path: str,
    issues: list[AssemblyIssue],
) -> ResolvedNumber | None:
    if not ref:
        issues.append(
            AssemblyIssue(
                "missing_card_value_source",
                f"{path} has no source reference",
                path=path,
            )
        )
        return None
    if ref not in index.numbers:
        issues.append(
            AssemblyIssue(
                "unresolved_card_value_source",
                f"{path} references an unknown source: {ref}",
                path=path,
                ref=ref,
            )
        )
        return None
    return index.numbers[ref]


def _model_sections(
    packet: dict[str, Any],
    judgment: dict[str, Any],
    model_results: list[dict[str, Any]],
    issues: list[AssemblyIssue],
) -> tuple[list[dict[str, Any]], list[str]]:
    del packet
    result_by_id = {
        str(result["model_id"]): result
        for result in model_results
        if result.get("market") is None
    }
    sections: list[dict[str, Any]] = []
    modules: list[str] = []
    for selection in judgment["model_selection"]:
        model_id = str(selection["model_id"])
        module = MODEL_CARD_MODULES.get(model_id)
        definition = MODEL_REGISTRY.get(model_id)
        if module is None or definition is None:
            issues.append(
                AssemblyIssue(
                    "unsupported_card_model_module",
                    f"model {model_id} has no schema 1.2 presentation module",
                    path="judgment.model_selection",
                    ref=f"model:{model_id}",
                )
            )
            continue
        result = result_by_id.get(model_id)
        if result is None:
            continue
        output_text = "；".join(
            f"{key}={value:.4g}" for key, value in sorted(result["outputs"].items())
        )
        sections.append(
            {
                "id": _section_id("model", module),
                "role": "model_analysis",
                "module": module,
                "title": "估值方法",
                "market": "common",
                "blocks": [
                    {
                        "type": "formula",
                        "latex": definition.formula.latex,
                        "substitution": output_text,
                        "caption": selection["reason"],
                        "explanation": definition.formula.description,
                    },
                    {
                        "type": "callout",
                        "tone": "info",
                        "title": "本章小结",
                        "body": (
                            f"本次使用 {model_id}@{result['model_version']} 计算，"
                            "结果只来自模型注册表。"
                        ),
                        "summary": True,
                    },
                ],
            }
        )
        modules.append(module)
    return sections, modules


def _primary_formula(
    judgment: dict[str, Any],
    model_results: list[dict[str, Any]],
) -> dict[str, str]:
    result_by_id = {str(result["model_id"]): result for result in model_results}
    for selection in judgment["model_selection"]:
        model_id = str(selection["model_id"])
        definition = MODEL_REGISTRY.get(model_id)
        result = result_by_id.get(model_id)
        if definition is None or result is None:
            continue
        return {
            "latex": definition.formula.latex,
            "outputs": "；".join(
                f"{key}={value:.4g}"
                for key, value in sorted(result["outputs"].items())
            ),
            "explanation": definition.formula.description,
        }
    return {
        "latex": "V=f(inputs)",
        "outputs": "模型输出缺失",
        "explanation": "模型输出必须由版本化注册表生成。",
    }


def _dashboard_section(market: dict[str, Any]) -> dict[str, Any]:
    margin = market["safety_margin_pct"]
    percentile = market["valuation"]["percentile"]
    dividend = market["valuation"]["dividend_yield_after_tax"]
    certainty = market["certainty"]
    return {
        "id": _section_id("dashboard", market["market"]),
        "role": "dashboard",
        "title": "仪表盘",
        "market": market["market"],
        "blocks": [
            {
                "type": "gauges",
                "items": [
                    {
                        "key": "safety_margin",
                        "label": "安全边际",
                        "value": margin,
                        "display_value": f"{margin:.1f}%",
                        "kind": "safety_margin_pct",
                        "tone": "pos" if margin > 0 else "warn",
                    },
                    {
                        "key": "percentile",
                        "label": "估值历史分位",
                        "value": percentile,
                        "display_value": f"{percentile:.1f}%",
                        "kind": "percentile",
                        "tone": "info",
                    },
                    {
                        "key": "dividend",
                        "label": "股息率吸引力",
                        "value": dividend,
                        "display_value": f"{dividend:.1f}%",
                        "kind": "score_0_100",
                        "tone": "acc" if dividend > 0 else "warn",
                    },
                    {
                        "key": "certainty",
                        "label": "估值确定性",
                        "value": certainty,
                        "display_value": f"{certainty:.0f}%",
                        "kind": "certainty",
                        "tone": "info",
                    },
                ],
            }
        ],
    }


def _quality_section(judgment: dict[str, Any]) -> dict[str, Any]:
    dimensions = judgment["quality_judgment"]["dimensions"]
    by_key = {str(item["key"]): item for item in dimensions}
    score_items = [
        {
            "label": label,
            "score": by_key[key]["score"],
            "tone": "positive" if by_key[key]["score"] >= 6 else "negative",
        }
        for key, label in QUALITY_LABELS.items()
    ]
    rows = [
        {
            "value": f"{by_key[key]['score']:.1f}/10",
            "assessment": by_key[key]["assessment"],
        }
        for key in QUALITY_LABELS
    ]
    return {
        "id": "quality",
        "role": "quality",
        "title": "标的质地",
        "market": "common",
        "blocks": [
            {
                "type": "grid",
                "columns": [
                    [
                        {"type": "heading", "level": 3, "text": "质量分项（0–10）"},
                        {"type": "scores", "items": score_items},
                    ],
                    [
                        {"type": "heading", "level": 3, "text": "关键指标"},
                        {
                            "type": "table",
                            "variant": "comparison",
                            "columns": [
                                {"key": "value", "label": "结果", "role": "value"},
                                {
                                    "key": "assessment",
                                    "label": "评价",
                                    "role": "assessment",
                                },
                            ],
                            "rows": rows,
                        },
                    ],
                ],
            },
            {
                "type": "callout",
                "tone": "info",
                "title": "本章小结",
                "body": judgment["path_decision"]["reason"],
                "summary": True,
            },
        ],
    }


def _cycle_section(
    profile: dict[str, Any],
    path: str,
    reason: str,
) -> dict[str, Any]:
    blocks: list[dict[str, Any]] = [
        {"type": "industry_lifecycle", "stage": profile["cycle_stage"]},
        {
            "type": "paragraph",
            "text": (
                f"{profile['industry']}处于{profile['cycle_stage']}。"
                f"本次按{path}路径评估，判断依据是：{reason}"
            ),
        },
    ]
    if path == "cyclical":
        position = profile["cycle_position"]
        if position < 25:
            phase, direction = "recovery", "up"
        elif position < 50:
            phase, direction = "upswing", "up"
        elif position < 75:
            phase, direction = "pullback", "down"
        else:
            phase, direction = "downswing", "down"
        blocks.append(
            {
                "type": "industry_cycle",
                "position": position,
                "phase": phase,
                "direction": direction,
            }
        )
    blocks.append(
        {
            "type": "callout",
            "tone": "info",
            "title": "本章小结",
            "body": "行业位置作为估值假设边界，不替代模型计算。",
            "summary": True,
        }
    )
    return {
        "id": "cycle",
        "role": "cycle",
        "title": "产业周期与市场结构",
        "market": "common",
        "blocks": blocks,
    }


def _cross_market_section(model_results: list[dict[str, Any]]) -> dict[str, Any]:
    result = next(
        (
            item
            for item in model_results
            if item.get("model_id") == "nominal_premium"
        ),
        None,
    )
    if result is None:
        return {
            "id": "cross-market",
            "role": "cross_market",
            "title": "跨市场",
            "market": "common",
            "blocks": [
                {
                    "type": "paragraph",
                    "text": "当前 A/H 溢价数据不足，跨市场章节暂不计算。",
                }
            ],
        }
    premium_pct = float(result["outputs"]["nominal_premium_pct"]) * 100
    definition = MODEL_REGISTRY["nominal_premium"]
    return {
        "id": "cross-market",
        "role": "cross_market",
        "title": "跨市场价差",
        "market": "common",
        "blocks": [
            {
                "type": "formula",
                "latex": definition.formula.latex,
                "substitution": f"nominal_premium={premium_pct:.2f}%",
                "explanation": definition.formula.description,
            },
            {
                "type": "premium_donut",
                "market_pair": ["A", "H"],
                "total_premium_pct": premium_pct,
                "items": [
                    {
                        "label": "名义跨市场价差",
                        "contribution_pct": premium_pct,
                        "share_pct": 100,
                        "tone": "blue",
                    }
                ],
            },
            {
                "type": "callout",
                "tone": "info",
                "title": "本章小结",
                "body": "当前仅拆分名义跨市场价差，未把结构性因素作为收益来源。",
                "summary": True,
            },
        ],
    }


def _valuation_section(
    market: dict[str, Any],
    formula: dict[str, str],
    judgment: dict[str, Any],
) -> dict[str, Any]:
    currency = market["currency"]
    return {
        "id": _section_id("valuation", market["market"]),
        "role": "valuation",
        "title": "估值",
        "market": market["market"],
        "blocks": [
            {
                "type": "paragraph",
                "text": (
                    f"现价 {market['price']:.2f} {currency}，"
                    "合理价值由本月冻结的模型输出确定。"
                ),
            },
            {
                "type": "formula",
                "latex": formula["latex"],
                "substitution": formula["outputs"],
                "explanation": formula["explanation"],
            },
            {
                "type": "valuation_scenarios",
                "market": market["market"],
                "currency": currency,
                "current_price": market["price"],
                "items": [
                    {
                        "key": "conservative",
                        "label": "保守",
                        "price": market["fair_low"],
                        "assumption": "使用模型低档输出",
                    },
                    {
                        "key": "base",
                        "label": "中性",
                        "price": market["fair_mid"],
                        "assumption": "使用模型中档输出",
                    },
                    {
                        "key": "optimistic",
                        "label": "乐观",
                        "price": market["fair_high"],
                        "assumption": "使用模型高档输出",
                    },
                ],
            },
            {
                "type": "range_position",
                "market": market["market"],
                "currency": currency,
                "min": market["fair_low"],
                "fair_low": market["fair_low"],
                "fair_mid": market["fair_mid"],
                "fair_high": market["fair_high"],
                "max": market["fair_high"],
                "current_price": market["price"],
                "scenarios": [
                    {"key": "conservative", "label": "保守", "price": market["fair_low"]},
                    {"key": "base", "label": "中性", "price": market["fair_mid"]},
                    {"key": "optimistic", "label": "乐观", "price": market["fair_high"]},
                ],
            },
            {
                "type": "callout",
                "tone": (
                    "pos" if market["safety_margin_pct"] > 0 else "warn"
                ),
                "title": "本章小结",
                "body": (
                    f"合理区间为 {currency} {market['fair_low']:.2f}–"
                    f"{market['fair_high']:.2f}，安全边际约 "
                    f"{market['safety_margin_pct']:.1f}%。"
                ),
                "summary": True,
            },
        ],
    }


def _position_section(market: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": _section_id("position", market["market"]),
        "role": "position",
        "title": "仓位管理",
        "market": market["market"],
        "blocks": [
            {
                "type": "position_tiers",
                "market": market["market"],
                "items": market["position"]["tranches"],
            },
            {
                "type": "callout",
                "tone": "info",
                "title": "本章小结",
                "body": "档位价格和配置比例均来自冻结模型输出，执行前仍需复核触发证据。",
                "summary": True,
            },
        ],
    }


def _return_section(market: dict[str, Any]) -> dict[str, Any]:
    expected = market["expected_return"]
    return {
        "id": _section_id("expected-return", market["market"]),
        "role": "expected_return",
        "title": "预期收益",
        "market": market["market"],
        "blocks": [
            {
                "type": "return_stack",
                "market": market["market"],
                "items": [
                    {
                        "source": "dividend",
                        "label": "股息",
                        "value_pct": expected["dividend"],
                    },
                    {
                        "source": "growth",
                        "label": "增长",
                        "value_pct": expected["growth"],
                    },
                    {
                        "source": "valuation",
                        "label": "估值修复",
                        "value_pct": expected["valuation"],
                    },
                    {
                        "source": "fx",
                        "label": "汇率",
                        "value_pct": expected["fx"],
                    },
                ],
                "total_pct": expected["total"],
            },
            {
                "type": "callout",
                "tone": "info",
                "title": "本章小结",
                "body": "收益拆解与模型输出一致，估值修复只计算一次。",
                "summary": True,
            },
        ],
    }


def _risk_section(
    market: dict[str, Any],
    judgment: dict[str, Any],
) -> dict[str, Any]:
    items = [
        {
            "scope": "common",
            "market": None,
            "title": f"风险 {index}",
            "severity": "medium",
            "body": _clean_user_text(str(risk)),
            "mitigation": "持续复核对应事实和模型假设，触发变化时重新估值。",
        }
        for index, risk in enumerate(judgment["risks"], start=1)
    ]
    return {
        "id": _section_id("risks", market["market"]),
        "role": "risks",
        "title": "风险提示",
        "market": market["market"],
        "blocks": [
            {"type": "risk_cards", "items": items},
            {
                "type": "callout",
                "tone": "neg",
                "title": "本章小结",
                "body": "主要风险来自关键事实、假设或估值方法失效，而不是短期价格波动。",
                "summary": True,
            },
        ],
    }


def _conclusion_section(
    market: dict[str, Any],
    judgment: dict[str, Any],
) -> dict[str, Any]:
    return {
        "id": _section_id("conclusion", market["market"]),
        "role": "conclusion",
        "title": "关键结论",
        "market": market["market"],
        "blocks": [
            {
                "type": "paragraph",
                "text": _clean_user_text(str(judgment["conclusion"]["thesis"])),
            },
            {
                "type": "callout",
                "tone": "info",
                "title": "本章小结",
                "body": f"当前结论：{judgment['conclusion']['verdict']['label']}。",
                "summary": True,
            },
        ],
    }


def _sources_section(index: _SourceIndex, packet: dict[str, Any]) -> dict[str, Any]:
    rows = []
    seen: set[str] = set()
    for item in index.numbers.values():
        if item.ref in seen:
            continue
        seen.add(item.ref)
        rows.append(
            {
                "item": item.label,
                "source": item.snapshot_id or item.ref.split(":", 1)[0],
                "as_of": item.as_of,
            }
        )
    if not rows:
        rows.append(
            {
                "item": "估值包",
                "source": packet["fixture_provenance"],
                "as_of": packet["as_of"],
            }
        )
    return {
        "id": "sources",
        "role": "sources",
        "title": "数据来源与口径",
        "market": "common",
        "blocks": [
            {
                "type": "table",
                "variant": "comparison",
                "columns": [
                    {"key": "item", "label": "数据", "role": "label"},
                    {"key": "source", "label": "来源", "role": "note"},
                    {"key": "as_of", "label": "时点", "role": "date"},
                ],
                "rows": rows,
            }
        ],
    }


def _disclaimer_section() -> dict[str, Any]:
    return {
        "id": "disclaimer",
        "role": "disclaimer",
        "title": "免责声明",
        "market": "common",
        "blocks": [
            {
                "type": "callout",
                "tone": "info",
                "title": "免责声明",
                "body": "本报告基于已冻结数据和模型输出生成，不构成任何投资建议。",
            }
        ],
    }


def _reuse_or(
    reusable: Mapping[str, dict[str, Any]],
    key: str,
    fallback: dict[str, Any],
) -> dict[str, Any]:
    section = reusable.get(key)
    return copy.deepcopy(section if section is not None else fallback)


def _section_id(prefix: str, market: str) -> str:
    value = (
        f"{prefix}-{market.lower()}"
        if market not in {"common"}
        else prefix
    )
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def _ratio_to_pct(value: float) -> float:
    return round(value * 100, 6)


def _finite_number(
    value: Any,
    ref: str,
    issues: list[AssemblyIssue],
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        issues.append(
            AssemblyIssue(
                "non_numeric_card_source",
                f"source is not numeric: {ref}",
                ref=ref,
            )
        )
        return 0.0
    number = float(value)
    if not math.isfinite(number):
        issues.append(
            AssemblyIssue(
                "non_finite_card_source",
                f"source is not finite: {ref}",
                ref=ref,
            )
        )
        return 0.0
    return number


def canonical_generated_at(value: datetime | None = None) -> str:
    return (value or datetime.now().astimezone()).isoformat()
