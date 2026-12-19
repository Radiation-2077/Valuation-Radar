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
)
from app.valuation.engine import sha256_json
from app.valuation.model_contract import analysis_models_for_packet
from app.valuation.registry import MODEL_REGISTRY

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROMPT_EVIDENCE_FIELDS = (
    "fact_id",
    "metric_id",
    "metric_code",
    "value",
    "unit",
    "period_start",
    "period_end",
    "period_type",
    "as_of",
    "available_at",
    "available_at_basis",
    "quality_status",
    "formula_id",
    "formula_version",
)

SKILL_NAME = "valuation-judgment"
SKILL_VERSION = "1.0.0"
PROMPT_VERSION = "judgment.1.0.11"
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
    allowed_model_ids = analysis_models_for_packet(packet_summary)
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
        if model_id in allowed_model_ids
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
        "patch.base_judgment_sha256 与 patch.packet_sha256 由服务端绑定并在"
        "校验前覆盖；不要自行计算这两个哈希，可统一填写 "
        "\"server-managed\"。\n"
        if previous
        else ""
    )
    return (
        "你是估值判断层。只能使用本次消息内联的 packet summary、"
        "change set、上一版相关 judgment 和 affected_evidence。\n"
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
        "所有百分比假设必须按百分点记录，例如每年 3% 写 value=3.0、"
        "unit=\"%/年\"，不得写成 0.03。\n"
        "expected_dividend、expected_growth、expected_fx、expected_valuation "
        "都是预期年化收益贡献，不是估值倍数；expected_valuation 必须写成年化"
        "百分比贡献，不得把目标 PB、目标 PE 或价格填在这里，没有明确重估路径时写 0。\n"
        "stress_price 必须是每股压力价格（人民币/股），不得填写 PB、PE 倍数；"
        "若只有压力 PB，只能在 reason 中说明并同时在 stress_price 给出由每股净资产"
        "换算后的价格。A/H 双重上市时，H 股另给 expected_valuation_h（%/年）"
        "和 stress_price_h（人民币/股），分别反映 H 股自身的估值修复空间与压力价格；"
        "两者优先用于 H 股收益和回撤模型。\n"
        "只输出 llm_task_result_v1 envelope："
        '{"schema_version":"1.0","status":"completed|blocked","payload":{}}。\n'
        f"completed payload 必须符合 {output}。所有关键判断必须带 evidence_refs。\n"
        "packet_sha256 由服务端按当前 packet 绑定并覆盖，模型可填写 "
        "\"server-managed\"。\n"
        "conclusion.summary 用一句 15-60 个汉字直接给出估值和操作判断，"
        "不写推导过程、证据编号或长篇论证；详细论证保留在 thesis。\n"
        "business_analysis 是重点章节，必须基于 company.profile、"
        "business.main_business、business.segment_mix、"
        "business.competitive_advantage 等业务证据写清实际经营。"
        "business 说明客户、产品或服务组合以及收入从哪里来，不能只写行业分类；"
        "business_lines 至少两项，逐项写业务内容，涉及收入占比或毛利率时使用"
        "business.segment_mix；profit_logic 和 profit_drivers 至少两项，"
        "解释收入形成、成本、现金流与主要利润驱动；moat 和 moat_factors 至少两项，"
        "先指出公司披露的具体竞争优势，再结合财务和经营事实判断其耐久性；"
        "moat_constraints 至少两项，说明护城河的边界和失效条件。"
        "business、profit_logic、moat 必须给出明确的业务结论，禁止把"
        "“信息不足”“无法判断”“未提供”“未内联”“不推断”等不确定性语句"
        "作为结论；更深层的证据边界只能写入 moat_constraints。"
        "business_analysis.evidence_refs 必须引用业务或公司概况证据。"
        "business、profit_logic、moat 必须是完整字符串；"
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
        "A 股必要回报率下限按资产类型区分：银行为 11.5%，非银金融、"
        "稳定型和周期型为 9.0%；不得把银行下限套用到其他行业。\n"
        "H 股风险溢价必须在 1.0%–2.0% 之间，默认 1.0%；"
        "required_return_h 必须等于 required_return_a + h_share_premium。\n"
        "具体标的的 ROE、增速、股息、历史分位和正常化倍数只能来自该公司"
        "自身证据，不得把其他标的的参数直接套用；跨标的共享的只能是资产类型"
        "级别的通用边界。\n"
        "若选择 peg，eps 使用当前日期之后最近一个年度一致预期 EPS，"
        "growth_pct 必须优先采用当前标的的 consensus.eps_cagr_3y；"
        "只有缺少多年预测时才退回 consensus.eps_growth_next_fy；"
        "可以因价格战、资本投入或盈利下行证据做折减，但必须在 reason "
        "中写明调整幅度和依据，不得脱离一致预期凭主观值。\n"
        "若一致预期增长为非正数，不得选择 peg；必须改选适用于低增长或"
        "负增长情形的模型，或在无法适配时明确阻断，不得把负增长改成正值。\n"
        "peg 必须同时提供 target_peg；该值是市场定价假设，必须在 0.2–3.0 之间"
        "并说明依据，不得使用固定的 PEG=1 替代标的证据。A/H 双重上市时，"
        "H 股必须另给 target_peg_h。\n"
        "盈利高成长公司优先使用 peg；尚未形成稳定利润但收入可验证的高成长公司"
        "使用 growth_scenario，并以近四季收入、归母净资产和每股净资产计算每股收入。"
        "存在 ST、退市警示、负净资产或持续经营重大风险时使用 distress_recovery，"
        "显式给出存活概率、持续经营 PB、清算回收率和 H 股市场折价；标准 assumption key "
        "必须是 survival_probability_low、survival_probability_mid、"
        "survival_probability_high、going_concern_pb、liquidation_recovery_pct，"
        "H 股另给 distress_discount_h。\n"
        "不得输出旧字段 required_return。\n"
        "模型选择必须匹配资产子类型：银行优先 pb_roe；券商属于带杠杆的周期型"
        "标的，优先用正常化 ROE 的 pb_roe，并同时判断资本市场景气位置；"
        "保险有 EV per share 时选择 pev_sensitivity，没有时选择 pb_roe；"
        "商品周期股主模型优先 normalized_earnings_pe，系统会以多年周期 ROE "
        "中位数乘以最新每股净资产生成正常化 EPS，既剔除景气高点利润，也保留"
        "当前产能和净资产扩张；不得把正常化理解为没有成长性，不得用单期 TTM "
        "EPS 替代，并可追加 pb_roe 做资产口径交叉校验。有色金属等商品周期股"
        "合理正常化 PE 中枢通常参考 12–18 倍，低于 10 倍必须给出明确的结构性"
        "衰退证据；"
        "稳定型只有在已实施现金分红形成有意义的股息锚时才优先 "
        "gordon_reverse：税前股息率不得显著低于必要回报率与长期增长之差，"
        "且分红率应与持续经营、再投资需求相容。若股息率或分红率过低，"
        "或公司仍处于高增长、高资本投入阶段，选择 peg，并结合该公司自身"
        "历史增长、盈利预测和行业增速给出 growth_pct。\n"
        "稳定型标的若缺少可验证的现金股息和一致预期增长，应改选 pb_roe，"
        "使用公司自身 ROE 与每股净资产，不得为了使用 Gordon 或 PEG 猜测"
        "股息或增长率。\n"
        "pev_sensitivity 只能用于保险公司，不得用于银行、券商或其他公司；"
        "normalized_earnings_pe 只能用于周期公司，并使用系统生成的多年正常化 EPS，"
        "不得用单期 EPS 覆盖。\n"
        "如果证券同时在 A/H 上市，并且选择 pev_sensitivity 或 "
        "normalized_earnings_pe，必须分别提供 pev_h_low、pev_h_mid、pev_h_high "
        "或 fair_pe_h_low、fair_pe_h_mid、fair_pe_h_high，不得让 H 股复用 A 股倍数。\n"
        "选择 gordon_reverse 时，long_term_growth 不得只写成熟行业的通用 3%；"
        "必须结合留存收益可持续增长 ROE×(1-分红率)、历史利润增速和行业增速，"
        "并核对市场隐含增长 required_return - 股息率。若采用显著更低的增长假设，"
        "必须给出具体业务证据并说明为何市场隐含增长不可持续。\n"
        "保险使用 pb_roe 且证据包含 normalized_roe_3y 时，必须在判断中采用"
        "该正常化 ROE，不得直接用单期 roe_ttm 推导合理 PB。\n"
        "model_selection 只能选择 allowed_model_registry 中的分析模型；"
        "每个已选模型必须在 assumptions 中提供该模型 required_assumptions "
        "列出的全部 key，并保持 key 名称完全一致，不得自行改名或遗漏。"
        "市场估值、汇率转换、安全边际、仓位和回撤等卡片模型由确定性计划器自动追加。\n"
        + patch_rule
        +
        "证据不足、冲突或无法完成判断时必须返回 status=blocked "
        "和 llm_task_blocked payload。\n"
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
                _prompt_evidence(evidence),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
        )
    )


def _prompt_evidence(evidence: dict[str, Any]) -> dict[str, Any]:
    compact: dict[str, Any] = {}
    for ref, item in evidence.items():
        if not isinstance(item, dict):
            compact[ref] = item
            continue
        selected = {
            key: item[key]
            for key in PROMPT_EVIDENCE_FIELDS
            if key in item
        }
        compact[ref] = selected or item
    return compact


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
