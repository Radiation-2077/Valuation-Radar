from __future__ import annotations

import copy
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.llm.judgment import DEFAULT_ASSUMPTION_RANGES
from app.models import ValuationMarket, ValuationReport, ValuationRun
from app.services.pipeline import _normalize_stress_assumptions
from app.services.run_details import resolve_run_bundle_path
from app.valuation.card_assembly import assemble_valuation_card
from app.valuation.engine import execute_models
from app.valuation.model_planner import (
    plan_market_card_models,
    plan_selected_models,
)
from app.valuation.publication import verify_publication_bundle
from app.valuation.registry import REGISTRY_VERSION

EDITABLE_ASSUMPTIONS = {
    "long_term_growth": ("长期增长", "%/年", 0.5, "growth"),
    "expected_growth": ("预期盈利增长", "%/年", 0.5, "return"),
    "expected_fx": ("预期汇率贡献", "%/年", 0.5, "return"),
    "expected_valuation": ("预期估值贡献", "%/年", 0.5, "return"),
    "required_return_a": ("A 股必要回报率", "%/年", 0.5, "discount"),
    "h_share_premium": ("H 股风险溢价", "%/年", 0.5, "discount"),
    "growth_pct": ("盈利增速", "%/年", 0.5, "model"),
    "fair_pe_low": ("合理 PE 下沿", "x", 0.5, "multiple"),
    "fair_pe_mid": ("合理 PE 中枢", "x", 0.5, "multiple"),
    "fair_pe_high": ("合理 PE 上沿", "x", 0.5, "multiple"),
    "pev_low": ("合理 P/EV 下沿", "x", 0.05, "multiple"),
    "pev_mid": ("合理 P/EV 中枢", "x", 0.05, "multiple"),
    "pev_high": ("合理 P/EV 上沿", "x", 0.05, "multiple"),
    "stress_price": ("压力价格", "本币/股", 0.1, "risk"),
}


def simulation_controls(
    judgment: dict[str, Any],
) -> list[dict[str, Any]]:
    controls: list[dict[str, Any]] = []
    for assumption in judgment.get("assumptions", []):
        key = str(assumption.get("key") or "")
        spec = EDITABLE_ASSUMPTIONS.get(key)
        value = assumption.get("value")
        if spec is None or not isinstance(value, (int, float)):
            continue
        label, unit, step, group = spec
        minimum, maximum = DEFAULT_ASSUMPTION_RANGES.get(
            key,
            (0.0, 1_000_000.0),
        )
        controls.append(
            {
                "key": key,
                "label": label,
                "value": float(value),
                "unit": unit,
                "minimum": minimum,
                "maximum": maximum,
                "step": step,
                "group": group,
                "reason": str(assumption.get("reason") or ""),
            }
        )
    return controls


def simulate_valuation_assumptions(
    session: Session,
    *,
    valuation_market_id: int,
    overrides: dict[str, float],
    storage_root: Path,
) -> dict[str, Any]:
    market = session.scalar(
        select(ValuationMarket)
        .where(ValuationMarket.id == valuation_market_id)
        .options(
            selectinload(ValuationMarket.listing),
            selectinload(ValuationMarket.report)
            .selectinload(ValuationReport.instrument),
        )
    )
    if market is None or market.report is None:
        raise HTTPException(status_code=404, detail={"message": "估值记录不存在"})
    report = market.report
    run = (
        session.get(ValuationRun, report.valuation_run_id)
        if report.valuation_run_id is not None
        else None
    )
    if run is None or not run.bundle_path:
        raise HTTPException(
            status_code=409,
            detail={"message": "当前估值没有可模拟的冻结运行"},
        )
    try:
        bundle_path = resolve_run_bundle_path(
            session,
            run_id=run.run_id,
            storage_root=storage_root,
        )
        verification = verify_publication_bundle(
            bundle_path,
            expected_sha256=run.bundle_sha256,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=409,
            detail={"message": f"冻结运行无法验证：{exc}"},
        ) from exc
    packet = verification.artifacts["valuation_packet"]
    judgment = copy.deepcopy(verification.artifacts["llm_judgment"])
    unknown = sorted(set(overrides) - set(EDITABLE_ASSUMPTIONS))
    if unknown:
        raise HTTPException(
            status_code=422,
            detail={"message": "不支持编辑：" + "、".join(unknown)},
        )
    _apply_overrides(judgment, overrides)
    judgment = _normalize_stress_assumptions(judgment, packet)
    controls = simulation_controls(judgment)
    checked = {item["key"]: item for item in controls}
    for key, value in overrides.items():
        item = checked.get(key)
        if item is None:
            raise HTTPException(
                status_code=422,
                detail={"message": f"当前模型不包含参数：{key}"},
            )
        if not float(item["minimum"]) <= float(value) <= float(item["maximum"]):
            raise HTTPException(
                status_code=422,
                detail={
                    "message": (
                        f"{item['label']}必须在 {item['minimum']}–"
                        f"{item['maximum']} {item['unit']}之间"
                    )
                },
            )
    try:
        analysis = plan_selected_models(packet, judgment)
        analysis_results, _ = execute_models(
            run_id=packet["run_id"],
            jobs=[
                (item.definition, item.inputs)
                for item in analysis
            ],
            registry_version=REGISTRY_VERSION,
        )
        card_models = plan_market_card_models(
            packet,
            judgment,
            analysis_results,
        )
        card_results, _ = execute_models(
            run_id=packet["run_id"],
            jobs=[
                (item.definition, item.inputs)
                for item in card_models
            ],
            registry_version=REGISTRY_VERSION,
        )
        assembly = assemble_valuation_card(
            run_id=packet["run_id"],
            packet=packet,
            judgment=judgment,
            model_results=[*analysis_results, *card_results],
            generated_at=datetime.now(UTC).isoformat(),
        )
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail={"message": f"参数组合无法估值：{exc}"},
        ) from exc
    simulated_market = next(
        (
            item
            for item in assembly.card["markets"]
            if item["market"] == market.listing.market
        ),
        None,
    )
    if simulated_market is None:
        raise HTTPException(status_code=500, detail={"message": "模拟结果缺少市场数据"})
    assembly.card["conclusion"]["summary"] = _simulation_summary(simulated_market)
    assembly.card["conclusion"]["verdict"] = dict(simulated_market["verdict"])
    return {
        "schema_version": "1.0",
        "basis_run_id": run.run_id,
        "instrument_id": report.instrument_id,
        "instrument_name": report.instrument.name,
        "market": market.listing.market,
        "currency": market.listing.currency,
        "assumptions": controls,
        "baseline": _market_result(
            card=verification.artifacts["card"],
            market=market.listing.market,
        ),
        "simulated": _market_result(card=assembly.card, market=market.listing.market),
        "conclusion": assembly.card["conclusion"],
        "card": assembly.card,
        "published": False,
        "override_sha256": _sha256(overrides),
    }


def _apply_overrides(
    judgment: dict[str, Any],
    overrides: dict[str, float],
) -> None:
    assumptions = list(judgment.get("assumptions", []))
    by_key = {
        str(item.get("key")): item
        for item in assumptions
    }
    for key, value in overrides.items():
        item = by_key.get(key)
        if item is None:
            continue
        item["value"] = float(value)
        item["reason"] = (
            str(item.get("reason") or "")
            + "；用户在模拟器中修改"
        ).strip("；")
    return_a = by_key.get("required_return_a")
    premium = by_key.get("h_share_premium")
    required_h = by_key.get("required_return_h")
    if return_a is not None and premium is not None and required_h is not None:
        required_h["value"] = float(return_a["value"]) + float(premium["value"])
        required_h["reason"] = "由用户设定的 A 股必要回报率加 H 股风险溢价自动推导。"
    judgment["assumptions"] = assumptions


def _market_result(*, card: dict[str, Any], market: str) -> dict[str, Any]:
    item = next(
        value
        for value in card["markets"]
        if value["market"] == market
    )
    return {
        "price": item["price"],
        "fair_low": item["fair_low"],
        "fair_mid": item["fair_mid"],
        "fair_high": item["fair_high"],
        "safety_margin_pct": item["safety_margin_pct"],
        "expected_return": item["expected_return"],
        "downside": item["downside"],
        "verdict": item["verdict"],
    }


def _simulation_summary(market: dict[str, Any]) -> str:
    price = float(market["price"])
    low = float(market["fair_low"])
    mid = float(market["fair_mid"])
    high = float(market["fair_high"])
    if price < low:
        zone = "低于合理区间下沿"
    elif price > high:
        zone = "高于合理区间上沿"
    else:
        zone = "处于合理区间"
    return (
        f"模拟中性目标为 {market['currency']} {mid:.2f}，"
        f"现价 {price:.2f}，{zone}；结论为{market['verdict']['label']}。"
    )


def _sha256(payload: dict[str, float]) -> str:
    return hashlib.sha256(
        json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
