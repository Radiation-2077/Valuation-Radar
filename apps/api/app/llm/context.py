from __future__ import annotations

import json
import math
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.data.packet.builder import sha256_without
from app.data.packet.contracts import validate_contract
from app.valuation.analysis_models import (
    ANALYSIS_MODEL_ASSUMPTIONS,
    ANALYSIS_MODEL_IDS,
)
from app.valuation.engine import sha256_json
from app.valuation.registry import MODEL_REGISTRY

PROJECT_ROOT = Path(__file__).resolve().parents[4]

SKILL_NAME = "valuation-judgment"
SKILL_VERSION = "1.0.0"
PROMPT_VERSION = "judgment.1.0.1"
ALLOWED_TOOLS: list[dict[str, object]] = []


class LLMNotRequired(RuntimeError):
    pass


class ContextBudgetExceeded(RuntimeError):
    def __init__(self, *, estimated_tokens: int, max_tokens: int) -> None:
        super().__init__(
            f"context budget exceeded: {estimated_tokens} > {max_tokens}"
        )
        self.estimated_tokens = estimated_tokens
        self.max_tokens = max_tokens


@dataclass(frozen=True)
class ContextBundle:
    prompt: str
    manifest: dict[str, Any]
    packet_summary: dict[str, Any]
    change_set: dict[str, Any]
    previous_judgment: dict[str, Any] | None
    affected_evidence: dict[str, Any]
    allowed_model_registry: dict[str, Any]


def build_judgment_context(
    *,
    packet_summary: dict[str, Any],
    pre_model_change_set: dict[str, Any],
    previous_judgment: dict[str, Any] | None = None,
    evidence_by_ref: dict[str, Any] | None = None,
    max_input_tokens: int = 8000,
) -> ContextBundle:
    validate_contract("valuation_packet_summary_v1", packet_summary)
    if sha256_without(packet_summary, "summary_sha256") != packet_summary["summary_sha256"]:
        raise ValueError("packet summary content hash does not match summary_sha256")
    validate_contract("change_set_v1", pre_model_change_set)
    if pre_model_change_set["current_packet_sha256"] != packet_summary["packet_sha256"]:
        raise ValueError("change set packet hash does not match packet summary")
    if previous_judgment is not None:
        validate_contract("llm_judgment_v1", previous_judgment)
    if not pre_model_change_set["requires_judgment_llm"]:
        raise LLMNotRequired("change set does not require a judgment LLM call")
    selected_refs = sorted(
        {
            ref
            for change in pre_model_change_set["changes"]
            for ref in change["node_refs"]
        }
    )
    if not selected_refs:
        selected_refs = sorted(
            {
                str(item["ref"])
                for item in packet_summary.get("evidence_index", [])
                if isinstance(item, dict) and item.get("ref")
            }
        )
    evidence = {
        ref: (evidence_by_ref or {}).get(ref)
        for ref in selected_refs
    }
    filtered_previous = (
        _filter_previous_judgment(
            previous_judgment,
            set(pre_model_change_set["affected_sections"]),
        )
        if previous_judgment is not None
        else None
    )
    allowed_paths = {
        candidate["path"]
        for candidate in packet_summary.get("path_candidates", [])
    }
    allowed_registry = {
        model_id: {
            "version": definition.version,
            "paths": sorted(definition.paths),
            "required_inputs": list(definition.required_inputs),
            "output_keys": list(definition.output_keys),
            "required_assumptions": list(
                ANALYSIS_MODEL_ASSUMPTIONS.get(model_id, ())
            ),
            "formula_id": definition.formula.formula_id,
            "latex": definition.formula.latex,
        }
        for model_id, definition in sorted(MODEL_REGISTRY.items())
        if model_id in ANALYSIS_MODEL_IDS and definition.paths & allowed_paths
    }
    stable_prefix = _stable_prompt(
        previous=previous_judgment is not None,
    )
    variable_context = _variable_context(
        packet_summary=packet_summary,
        change_set=pre_model_change_set,
        previous_judgment=filtered_previous,
        evidence=evidence,
    )
    prompt = stable_prefix + "\n\n[本次增量上下文]\n" + variable_context
    estimated_tokens = estimate_tokens(prompt)
    if estimated_tokens > max_input_tokens:
        raise ContextBudgetExceeded(
            estimated_tokens=estimated_tokens,
            max_tokens=max_input_tokens,
        )
    manifest: dict[str, Any] = {
        "schema_version": "1.0",
        "skill_name": SKILL_NAME,
        "skill_version": SKILL_VERSION,
        "skill_sha256": sha256_json(
            {
                "name": SKILL_NAME,
                "version": SKILL_VERSION,
            }
        ),
        "prompt_version": PROMPT_VERSION,
        "base_instruction_sha256": sha256_json(stable_prefix),
        "model_registry_sha256": sha256_json(allowed_registry),
        "packet_summary_sha256": packet_summary["summary_sha256"],
        "change_set_sha256": sha256_json(pre_model_change_set),
        "previous_judgment_sha256": (
            sha256_json(previous_judgment)
            if previous_judgment is not None
            else None
        ),
        "selected_evidence_refs": selected_refs,
        "allowed_tools_sha256": sha256_json(ALLOWED_TOOLS),
        "tool_trace_sha256": sha256_json([]),
        "estimated_input_tokens": estimated_tokens,
        "max_input_tokens": max_input_tokens,
        "cache_prefix_sha256": sha256_json(stable_prefix),
    }
    validate_contract("context_manifest_v1", manifest)
    return ContextBundle(
        prompt=prompt,
        manifest=manifest,
        packet_summary=packet_summary,
        change_set=pre_model_change_set,
        previous_judgment=filtered_previous,
        affected_evidence=evidence,
        allowed_model_registry=allowed_registry,
    )


def write_context_bundle(bundle: ContextBundle, output_dir: Path) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    run_brief = {
        "instrument": bundle.packet_summary["instrument"],
        "as_of": bundle.packet_summary["as_of"],
        "packet_sha256": bundle.packet_summary["packet_sha256"],
        "affected_sections": bundle.change_set["affected_sections"],
        "previous_judgment": bundle.previous_judgment is not None,
    }
    written = [
        _write_json(output_dir / "run_brief.json", run_brief),
        _write_text(output_dir / "prompt.md", bundle.prompt),
        _write_json(
            output_dir / "valuation_packet_summary.json",
            bundle.packet_summary,
        ),
        _write_json(
            output_dir / "change_set.pre_model.json",
            bundle.change_set,
        ),
        _write_json(
            output_dir / "affected_evidence.json",
            bundle.affected_evidence,
        ),
        _write_json(
            output_dir / "allowed_model_registry.json",
            bundle.allowed_model_registry,
        ),
        _write_json(output_dir / "allowed_tools.json", {"tools": ALLOWED_TOOLS}),
        _write_json(output_dir / "context_manifest.json", bundle.manifest),
    ]
    schema_target = output_dir / "llm_judgment.schema.json"
    payload_schema = (
        "llm_judgment_patch_v1"
        if bundle.previous_judgment is not None
        else "llm_judgment_v1"
    )
    _write_json(
        schema_target,
        _build_task_result_schema(payload_schema=payload_schema),
    )
    written.append(schema_target)
    for auxiliary_schema in (payload_schema, "llm_task_blocked_v1"):
        target = output_dir / f"{auxiliary_schema}.schema.json"
        shutil.copyfile(
            PROJECT_ROOT / "schemas" / "valuation" / f"{auxiliary_schema}.json",
            target,
        )
        written.append(target)
    if bundle.previous_judgment is not None:
        written.append(
            _write_json(
                output_dir / "previous_judgment.json",
                bundle.previous_judgment,
            )
        )
    return written


def _build_task_result_schema(*, payload_schema: str) -> dict[str, Any]:
    envelope = _load_schema("llm_task_result_v1")
    completed_payload = _load_schema(payload_schema)
    blocked_payload = _load_schema("llm_task_blocked_v1")

    def branch(status: str, payload: dict[str, Any]) -> dict[str, Any]:
        nested_payload = {
            key: value
            for key, value in payload.items()
            if key not in {"$schema", "$id", "title"}
        }
        return {
            "type": "object",
            "additionalProperties": False,
            "required": ["schema_version", "status", "payload"],
            "properties": {
                "schema_version": {"const": "1.0"},
                "status": {"const": status},
                "payload": nested_payload,
            },
        }

    envelope.pop("type", None)
    envelope.pop("additionalProperties", None)
    envelope.pop("required", None)
    envelope.pop("properties", None)
    envelope["anyOf"] = [
        branch("completed", completed_payload),
        branch("blocked", blocked_payload),
    ]
    return envelope


def _load_schema(name: str) -> dict[str, Any]:
    return json.loads(
        (PROJECT_ROOT / "schemas" / "valuation" / f"{name}.json").read_text(
            encoding="utf-8"
        )
    )


def estimate_tokens(text: str) -> int:
    return max(1, math.ceil(len(text) / 3))


def _stable_prompt(*, previous: bool) -> str:
    output = "llm_judgment_patch_v1" if previous else "llm_judgment_v1"
    patch_rule = (
        "patch.base_judgment_sha256 必须等于 context_manifest."
        "previous_judgment_sha256，patch.packet_sha256 必须等于当前 packet。\n"
        if previous
        else ""
    )
    return (
        "你是估值判断层。只能使用当前工作目录内的 packet summary、"
        "change set、上一版相关 judgment 和按需查询的证据。\n"
        "禁止联网，禁止猜测缺失事实，禁止输出模型计算的合理价格、"
        "安全边际、收益率或排名结果。\n"
        "packet_summary.evidence_index 是本轮可用证据索引；"
        "change_set 只描述相对上一版的变化，不能据此推断整体证据缺失。"
        "上一版 judgment 中已不再成立的“数据缺失”描述必须删除。\n"
        "本轮全部可用证据的数值已内联在 affected_evidence，不得调用外部工具；"
        "直接依据内联事实完成判断。\n"
        "若银行证据索引已包含不良率、关注类贷款占比、逾期率、信用成本、"
        "拨备覆盖率、资本充足率、净息差、RORWA、存款成本、活期存款占比、"
        "LCR、NSFR、零售 AUM 或 MSCI ESG 评级，不得再声称这些指标未进入"
        "本次证据。\n"
        "若保险证据索引已包含偿付能力充足率、新业务价值、新业务价值率、"
        "净投资收益率、总投资收益率、退保率或已赚保费，不得再声称这些"
        "指标缺失；投资资产质量不得用 ROA 或权益占资产冒充。\n"
        "允许并必须为所选分析模型提供显式输入假设，例如 P/E/V 倍数、"
        "合理 PE 区间或 PEG 增长假设；这些是模型输入，不是计算结果。\n"
        "只输出 llm_task_result_v1 envelope："
        '{"schema_version":"1.0","status":"completed|blocked","payload":{}}。\n'
        f"completed payload 必须符合 {output}。所有关键判断必须带 evidence_refs。\n"
        "conclusion.summary 用一句 15-60 个汉字直接给出估值和操作判断，"
        "不写推导过程、证据编号或长篇论证；详细论证保留在 thesis。\n"
        "business_analysis 必须详细写清：business 概述公司业务组合；"
        "business_lines 分项说明主要业务；profit_logic 和 profit_drivers "
        "解释收入、成本、现金流与主要利润驱动；moat 和 moat_factors "
        "解释护城河来源与耐久性；moat_constraints 说明护城河的边界、"
        "失效条件或证据缺口。business、profit_logic、moat 必须是完整字符串；"
        "business_lines 每项只含 name、description；profit_drivers 和 "
        "moat_constraints 是字符串数组；moat_factors 每项只含 name、"
        "assessment、durability，durability 只能是“强”“中”“弱”“待验证”。"
        "business_analysis 顶层提供 evidence_refs。\n"
        "quality_judgment.dimensions 必须恰好覆盖且使用以下 key："
        "profit_cash_quality、balance_sheet、roe、moat、survival。\n"
        "首次或完整 judgment 至少包含 long_term_growth、required_return_a、"
        "required_return_h、h_share_premium、"
        "expected_dividend、expected_growth、expected_fx、expected_valuation、"
        "stress_price、dividend_tax_rate_a、dividend_tax_rate_h、"
        "dividend_tax_rate 这些假设；每个假设必须说明单位和证据。\n"
        "本产品面向内地个人投资者，股息税固定采用 A 股 0%、H 股 20%，"
        "不得改用其他投资者类型或 10% H 股税率。\n"
        "required_return_h 必须等于 required_return_a + h_share_premium；"
        "不得输出旧字段 required_return。\n"
        "模型选择必须匹配资产子类型：银行和券商优先 pb_roe；保险有 EV per share "
        "时选择 pev_sensitivity，没有时选择 pb_roe；周期股优先 "
        "normalized_earnings_pe；稳定型有现金分红时优先 gordon_reverse，"
        "否则选择 peg。\n"
        "保险使用 pb_roe 且证据包含 normalized_roe_3y 时，必须在判断中采用"
        "该正常化 ROE，不得直接用单期 roe_ttm 推导合理 PB。\n"
        "model_selection 只能选择 allowed_model_registry 中的分析模型；"
        "市场估值、汇率转换、安全边际、仓位和回撤等卡片模型由确定性计划器自动追加。\n"
        + patch_rule
        +
        "证据查询失败时必须返回 status=blocked 和 llm_task_blocked payload。\n"
        "只更新受到本次变更影响的字段；未变化内容不得重写。"
    )


def _variable_context(
    *,
    packet_summary: dict[str, Any],
    change_set: dict[str, Any],
    previous_judgment: dict[str, Any] | None,
    evidence: dict[str, Any],
) -> str:
    return "\n".join(
        (
            "packet_summary="
            + json.dumps(
                packet_summary,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
            "change_set="
            + json.dumps(
                change_set,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
            "previous_judgment="
            + (
                json.dumps(
                    previous_judgment,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
                if previous_judgment is not None
                else "null"
            ),
            "affected_evidence="
            + json.dumps(
                evidence,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
        )
    )


def _filter_previous_judgment(
    judgment: dict[str, Any],
    affected_sections: set[str],
) -> dict[str, Any]:
    selected: dict[str, Any] = {}
    if affected_sections & {"quality", "cycle", "conclusion"}:
        for key in (
            "path_decision",
            "business_analysis",
            "quality_judgment",
            "instrument_profile",
            "market_assessments",
            "conclusion",
            "risks",
            "warnings",
        ):
            if key in judgment:
                selected[key] = judgment[key]
    if affected_sections & {"model_analysis", "valuation", "risks", "conclusion"}:
        for key in ("assumptions", "model_selection", "warnings"):
            if key in judgment:
                selected[key] = judgment[key]
    selected["schema_version"] = judgment.get("schema_version", "1.0")
    selected["packet_sha256"] = judgment.get("packet_sha256", "")
    return selected


def _write_json(path: Path, payload: dict[str, Any]) -> Path:
    return _write_text(
        path,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )


def _write_text(path: Path, text: str) -> Path:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)
    return path
