from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.data.packet.contracts import validate_contract
from app.domain.asset_classification import (
    classify_asset_path,
    classify_asset_profile,
)
from app.llm.context import PROJECT_ROOT, estimate_tokens
from app.llm.deepseek_judgment import DeepSeekJudgmentExecutor
from app.llm.executor import JudgmentExecutor
from app.llm.section_cache import get_reusable_section, put_section
from app.llm.usage import TokenUsage, record_llm_usage
from app.models import AiRun, FactObservation, Instrument
from app.services.ai_settings import load_deepseek_runtime
from app.valuation.engine import sha256_json

CLASSIFIER_VERSION = "asset-classification.1.0.0"
CLASSIFIER_SECTION_KEY = "asset_classification"
CLASSIFIER_SCHEMA_PATH = (
    PROJECT_ROOT / "schemas" / "valuation" / "asset_classification_v1.json"
)
TEXT_METRICS = (
    "company.profile",
    "company.business_scope",
    "company.industry",
    "business.main_business",
    "business.segment_mix",
    "business.industry_background",
    "business.competitive_advantage",
)
NUMERIC_METRICS = (
    "revenue",
    "net_profit_parent",
    "net_profit_deduct_parent",
    "net_profit_ttm",
    "operating_cash_flow",
    "operating_cash_flow_ttm",
    "roe_ttm",
    "roe_weighted",
    "normalized_roe_3y",
    "eps_ttm_deduct_basic",
    "eps_basic",
    "dividend.cash_per_share_ttm",
    "total_assets",
    "total_liabilities",
)


@dataclass(frozen=True)
class AssetClassificationResult:
    path: str
    profile: str
    confidence: str
    reason: str
    evidence_refs: tuple[str, ...]
    source: str
    model: str
    warning: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "profile": self.profile,
            "confidence": self.confidence,
            "reason": self.reason,
            "evidence_refs": list(self.evidence_refs),
            "source": self.source,
            "model": self.model,
            "warning": self.warning,
            "classifier_version": CLASSIFIER_VERSION,
        }


def classify_instrument(
    session: Session,
    *,
    instrument: Instrument,
    job_id: int,
    as_of: date,
    settings: Settings,
    run_id: str,
    output_dir: Path,
    executor: JudgmentExecutor | None = None,
) -> AssetClassificationResult:
    if instrument.asset_type == "etf":
        return AssetClassificationResult(
            path="etf",
            profile="etf",
            confidence="high",
            reason="资产类型为 ETF，直接使用 ETF 估值路径。",
            evidence_refs=(),
            source="system",
            model="",
        )

    evidence = _classification_evidence(
        session,
        instrument_id=instrument.id,
        as_of=as_of,
    )
    input_refs = [item["ref"] for item in evidence]
    input_hashes = {
        item["ref"]: sha256_json(item)
        for item in evidence
    }
    runtime = load_deepseek_runtime(settings)
    model_versions = {
        "asset_classifier": f"{CLASSIFIER_VERSION}:{runtime.judgment_model}",
    }
    cached = get_reusable_section(
        session,
        instrument_id=instrument.id,
        section_key=CLASSIFIER_SECTION_KEY,
        input_hashes=input_hashes,
        model_versions=model_versions,
    )
    if cached is not None:
        payload = dict(cached.content_json)
        return _result_from_payload(
            payload,
            source="cache",
            model=runtime.judgment_model,
        )

    if not evidence:
        return _fallback_classification(
            instrument,
            warning="缺少可用于 AI 分类的业务与财务证据",
        )
    if not settings.valuation_llm_enabled:
        return _fallback_classification(
            instrument,
            warning="估值 LLM 未启用",
        )
    if executor is None and runtime.token is None:
        return _fallback_classification(
            instrument,
            warning="尚未配置 DeepSeek API Token",
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    prompt = _classification_prompt(instrument, evidence)
    prompt_path = output_dir / "prompt.md"
    prompt_path.write_text(prompt, encoding="utf-8")
    output_path = output_dir / "classification_result.json"
    estimated_input_tokens = estimate_tokens(prompt)
    context_manifest = {
        "schema_version": "1.0",
        "classifier_version": CLASSIFIER_VERSION,
        "input_refs": input_refs,
        "input_hashes": input_hashes,
        "estimated_input_tokens": estimated_input_tokens,
        "model": runtime.judgment_model,
    }
    context_manifest_path = output_dir / "context_manifest.json"
    context_manifest_path.write_text(
        json.dumps(
            context_manifest,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    ai_run = AiRun(
        job_id=job_id,
        instrument_id=instrument.id,
        status="running",
        model=runtime.judgment_model,
        model_name=runtime.judgment_model,
        model_version=runtime.judgment_model,
        call_type="asset_classification",
        prompt_path=str(prompt_path),
        output_path=str(output_path),
        metadata_json={
            "provider": "deepseek",
            "endpoint": "chat/completions",
            "classifier_version": CLASSIFIER_VERSION,
        },
        started_at=datetime.now(UTC).replace(tzinfo=None),
    )
    session.add(ai_run)
    session.commit()

    if executor is None:
        executor = DeepSeekJudgmentExecutor(
            base_url=runtime.base_url,
            token=runtime.token or "",
            model=runtime.judgment_model,
            timeout_seconds=90,
            max_output_tokens=2_048,
            thinking=False,
            max_attempts=2,
        )
    warning = ""
    try:
        execution = executor.run(
            cwd=output_dir,
            prompt=prompt,
            output_schema=CLASSIFIER_SCHEMA_PATH,
            output_path=output_path,
        )
        if execution.exit_code != 0 or not output_path.is_file():
            raise RuntimeError(
                execution.failure
                or f"asset classifier exited {execution.exit_code}"
            )
        payload = json.loads(output_path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("asset classifier output must be an object")
        validate_contract("asset_classification_v1", payload)
        allowed_refs = set(input_refs)
        refs = tuple(
            ref
            for ref in payload["evidence_refs"]
            if isinstance(ref, str) and ref in allowed_refs
        )
        if not refs:
            raise ValueError("asset classifier returned no valid evidence refs")
        result = AssetClassificationResult(
            path=str(payload["path"]),
            profile=str(payload["profile"]),
            confidence=str(payload["confidence"]),
            reason=str(payload["reason"]),
            evidence_refs=refs,
            source="ai",
            model=runtime.judgment_model,
        )
        usage = execution.usage or TokenUsage(
            input_tokens=estimated_input_tokens,
            cached_input_tokens=0,
            output_tokens=estimate_tokens(
                json.dumps(payload, ensure_ascii=False, sort_keys=True)
            ),
        )
        ai_run.status = "completed"
        ai_run.exit_code = 0
        ai_run.finished_at = datetime.now(UTC).replace(tzinfo=None)
        record_llm_usage(
            ai_run,
            packet_sha256=sha256_json(
                {
                    "instrument_id": instrument.id,
                    "input_hashes": input_hashes,
                }
            ),
            prompt=prompt,
            output=payload,
            context_manifest=context_manifest,
            context_manifest_path=str(context_manifest_path),
            token_usage=usage,
            model_name=runtime.judgment_model,
            model_version=runtime.judgment_model,
            call_type="asset_classification",
            affected_sections=["valuation"],
        )
        put_section(
            session,
            instrument_id=instrument.id,
            section_key=CLASSIFIER_SECTION_KEY,
            content={
                "path": result.path,
                "profile": result.profile,
                "confidence": result.confidence,
                "reason": result.reason,
                "evidence_refs": list(result.evidence_refs),
            },
            input_refs=input_refs,
            input_hashes=input_hashes,
            model_versions=model_versions,
            created_from_run_id=run_id,
        )
        session.commit()
        return result
    except Exception as exc:
        warning = str(exc)
        ai_run.status = "failed"
        ai_run.exit_code = -1
        ai_run.error_code = "asset_classification_failed"
        ai_run.error_json = {"message": warning[:1000]}
        ai_run.finished_at = datetime.now(UTC).replace(tzinfo=None)
        session.commit()

    return _fallback_classification(instrument, warning=warning)


def _classification_evidence(
    session: Session,
    *,
    instrument_id: int,
    as_of: date,
) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(FactObservation)
        .where(
            FactObservation.instrument_id == instrument_id,
            FactObservation.metric_code.in_(
                (*TEXT_METRICS, *NUMERIC_METRICS)
            ),
            FactObservation.available_at <= as_of,
            FactObservation.quality_status != "superseded",
        )
        .order_by(
            FactObservation.metric_code,
            FactObservation.period_end.desc(),
            FactObservation.id.desc(),
        )
    ).all()
    selected: list[dict[str, Any]] = []
    per_metric: dict[str, int] = {}
    for row in rows:
        metric_code = str(row.metric_code)
        if metric_code in TEXT_METRICS:
            if per_metric.get(metric_code, 0) >= 1:
                continue
            value: Any = row.text_value
        else:
            if per_metric.get(metric_code, 0) >= 3:
                continue
            value = row.numeric_value
        if value is None:
            continue
        period_end = row.period_end.isoformat()
        if any(
            item["metric_code"] == metric_code
            and item["period_end"] == period_end
            for item in selected
        ):
            continue
        per_metric[metric_code] = per_metric.get(metric_code, 0) + 1
        selected.append(
            {
                "ref": f"fact:{row.id}",
                "metric_code": metric_code,
                "period_end": period_end,
                "period_type": row.period_type,
                "value": value,
                "unit": row.unit,
            }
        )
    return selected


def _classification_prompt(
    instrument: Instrument,
    evidence: list[dict[str, Any]],
) -> str:
    payload = {
        "instrument": {
            "name": instrument.name,
            "industry": instrument.industry,
            "asset_type": instrument.asset_type,
        },
        "evidence": evidence,
    }
    return (
        "你是股票估值路径分类器。只能依据下方证据判断，不得联网，不得猜测。\n"
        "可选 path：\n"
        "- stable：需求与竞争格局相对稳定，利润增长通常温和，现金流与分红可持续；"
        "例如具有全球份额、稳定客户认证和持续分红的汽车零部件制造商，不能仅因"
        "公司名称含有“玻璃”等材料词就归为周期。\n"
        "- cyclical：利润主要由商品价格、供需、产能周期或项目投产周期驱动，"
        "年度 ROE 或利润明显大幅波动；例如煤炭、有色、钢铁、建材玻璃、航运。\n"
        "- financial：银行、券商、保险等金融企业。\n"
        "profile 规则：path=stable 时 profile=stable；path=cyclical 时 "
        "profile=cyclical；path=financial 时 profile 只能是 bank、broker、insurance。\n"
        "重点比较多年收入、利润和 ROE 的波动，以及业务描述中的收入来源、客户、"
        "产品、分红和资本投入特征。不要用单一公司名称关键词决定分类。\n"
        "confidence 只能是 low、medium、high；reason 必须简洁说明判断依据；"
        "evidence_refs 必须引用输入证据中的 ref。\n"
        "只返回符合 asset_classification_v1 Schema 的 JSON，不要输出解释性文字。\n"
        "classification_input="
        + json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    )


def _fallback_classification(
    instrument: Instrument,
    *,
    warning: str,
) -> AssetClassificationResult:
    path = classify_asset_path(
        asset_type=instrument.asset_type,
        configured_path=instrument.path,
        industry=instrument.industry,
        name=instrument.name,
    )
    profile = (
        "etf"
        if path == "etf"
        else classify_asset_profile(
            path=path,
            industry=instrument.industry,
            name=instrument.name,
        )
    )
    reason = (
        f"确定性规则兜底判定为 {path}：{warning}"
        if warning
        else f"确定性规则判定为 {path}"
    )
    return AssetClassificationResult(
        path=path,
        profile=profile,
        confidence="low",
        reason=reason,
        evidence_refs=(),
        source="fallback",
        model="",
        warning=warning,
    )


def _result_from_payload(
    payload: dict[str, Any],
    *,
    source: str,
    model: str,
) -> AssetClassificationResult:
    return AssetClassificationResult(
        path=str(payload["path"]),
        profile=str(payload["profile"]),
        confidence=str(payload["confidence"]),
        reason=str(payload["reason"]),
        evidence_refs=tuple(
            str(ref)
            for ref in payload.get("evidence_refs", [])
            if isinstance(ref, str)
        ),
        source=source,
        model=model,
    )
