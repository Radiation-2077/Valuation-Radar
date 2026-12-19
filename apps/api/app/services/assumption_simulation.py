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

from app.data.packet.builder import summarize_packet
from app.llm.judgment import (
    DEFAULT_ASSUMPTION_RANGES,
    normalize_required_return_assumptions,
)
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
    "expected_valuation_h": (
        "H 股预期估值贡献",
        "%/年",
        0.5,
        "return",
    ),
    "required_return_a": ("A 股必要回报率", "%/年", 0.5, "discount"),
    "required_return_h": ("H 股必要回报率", "%/年", 0.5, "discount"),
    "h_share_premium": ("H 股风险溢价", "%/年", 0.5, "discount"),
    "growth_pct": ("盈利增速", "%/年", 0.5, "model"),
    "fair_pe_low": ("合理 PE 下沿", "x", 0.5, "multiple"),
    "fair_pe_mid": ("合理 PE 中枢", "x", 0.5, "multiple"),
    "fair_pe_high": ("合理 PE 上沿", "x", 0.5, "multiple"),
    "pev_low": ("合理 P/EV 下沿", "x", 0.05, "multiple"),
    "pev_mid": ("合理 P/EV 中枢", "x", 0.05, "multiple"),
    "pev_high": ("合理 P/EV 上沿", "x", 0.05, "multiple"),
    "stress_price": ("压力价格", "本币/股", 0.1, "risk"),
    "stress_price_h": ("H 股压力价格", "人民币/股", 0.1, "risk"),
}
MODEL_ASSUMPTION_KEYS = {
    "pb_roe": {"long_term_growth"},
    "gordon_reverse": {
        "long_term_growth",
    },
    "normalized_earnings_pe": {
        "fair_pe_low",
        "fair_pe_mid",
        "fair_pe_high",
    },
    "peg": {"growth_pct"},
    "pev_sensitivity": {"pev_low", "pev_mid", "pev_high"},
}
COMMON_ASSUMPTION_KEYS = {
    "expected_growth",
    "expected_valuation",
    "stress_price",
}
MODEL_LABELS = {
    "pb_roe": "PB-ROE",
    "gordon_reverse": "Gordon",
    "normalized_earnings_pe": "正常化 PE",
    "peg": "PEG",
    "pev_sensitivity": "P/E-V",
}
MODEL_CONTROL_LABELS = {
    ("pb_roe", "long_term_growth"): "可持续增长率",
    ("pb_roe", "required_return_a"): "股权必要回报率",
    ("gordon_reverse", "long_term_growth"): "股息永续增长率",
    ("gordon_reverse", "required_return_a"): "股权必要回报率",
    ("pb_roe", "required_return_h"): "H 股必要回报率",
    ("gordon_reverse", "required_return_h"): "H 股必要回报率",
    ("peg", "growth_pct"): "预测盈利增速",
}


def simulation_controls(
    judgment: dict[str, Any],
    packet: dict[str, Any] | None = None,
    market: str = "A",
) -> list[dict[str, Any]]:
    model_ids = [
        str(item.get("model_id") or "")
        for item in judgment.get("model_selection", [])
    ]
    assumptions = {
        str(item.get("key") or ""): item
        for item in judgment.get("assumptions", [])
        if isinstance(item, dict)
    }
    editable_keys = set(COMMON_ASSUMPTION_KEYS)
    for model_id in model_ids:
        editable_keys.update(MODEL_ASSUMPTION_KEYS.get(model_id, set()))
        if model_id in {"pb_roe", "gordon_reverse"}:
            editable_keys.add(
                "required_return_a" if market == "A" else "required_return_h"
            )
    if market == "H":
        editable_keys.add("expected_fx")
        if "expected_valuation_h" in assumptions:
            editable_keys.discard("expected_valuation")
            editable_keys.add("expected_valuation_h")
        if "stress_price_h" in assumptions:
            editable_keys.discard("stress_price")
            editable_keys.add("stress_price_h")
    controls: list[dict[str, Any]] = []
    for assumption in judgment.get("assumptions", []):
        key = str(assumption.get("key") or "")
        spec = EDITABLE_ASSUMPTIONS.get(key)
        value = assumption.get("value")
        if (
            spec is None
            or key not in editable_keys
            or not isinstance(value, (int, float))
        ):
            continue
        label, unit, step, group = spec
        model_id = next(
            (
                candidate
                for candidate in model_ids
                if key in MODEL_ASSUMPTION_KEYS.get(candidate, set())
                or (
                    key
                    in {"required_return_a", "required_return_h"}
                    and candidate in {"pb_roe", "gordon_reverse"}
                )
            ),
            "",
        )
        label = MODEL_CONTROL_LABELS.get((model_id, key), label)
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
                "group": "model" if model_id else group,
                "model_id": model_id,
                "model_label": MODEL_LABELS.get(model_id, ""),
                "reason": str(assumption.get("reason") or ""),
            }
        )
    controls.sort(
        key=lambda item: (
            0 if item["group"] == "model" else 1,
            [
                "long_term_growth",
                "required_return_a",
                "required_return_h",
                "h_share_premium",
                "fair_pe_low",
                "fair_pe_mid",
                "fair_pe_high",
                "growth_pct",
                "pev_low",
                "pev_mid",
                "pev_high",
                "expected_growth",
                "expected_valuation",
                "expected_valuation_h",
                "expected_fx",
                "stress_price",
                "stress_price_h",
            ].index(str(item["key"]))
            if str(item["key"])
            in {
                "long_term_growth",
                "required_return_a",
                "required_return_h",
                "h_share_premium",
                "fair_pe_low",
                "fair_pe_mid",
                "fair_pe_high",
                "growth_pct",
                "pev_low",
                "pev_mid",
                "pev_high",
                "expected_growth",
                "expected_valuation",
                "expected_valuation_h",
                "expected_fx",
                "stress_price",
                "stress_price_h",
            }
            else 99,
        )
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
            validate_current_contracts=False,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=409,
            detail={"message": f"冻结运行无法验证：{exc}"},
        ) from exc
    packet = verification.artifacts["valuation_packet"]
    try:
        judgment = _normalize_frozen_judgment(
            verification.artifacts["llm_judgment"],
            packet,
        )
        packet = _backfill_packet_for_simulation(packet, judgment)
    except Exception as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "message": f"旧版冻结判断不兼容当前模拟器：{exc}",
            },
        ) from exc
    unknown = sorted(set(overrides) - set(EDITABLE_ASSUMPTIONS))
    if unknown:
        raise HTTPException(
            status_code=422,
            detail={"message": "不支持编辑：" + "、".join(unknown)},
        )
    _apply_overrides(judgment, overrides)
    judgment = _normalize_stress_assumptions(judgment, packet)
    controls = simulation_controls(
        judgment,
        packet,
        market=market.listing.market,
    )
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
        "model_ids": [
            str(item.get("model_id") or "")
            for item in judgment.get("model_selection", [])
        ],
        "model_labels": [
            MODEL_LABELS.get(str(item.get("model_id") or ""), "")
            for item in judgment.get("model_selection", [])
        ],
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
    if (
        "required_return_h" not in overrides
        and return_a is not None
        and premium is not None
        and required_h is not None
    ):
        required_h["value"] = float(return_a["value"]) + float(premium["value"])
        required_h["reason"] = "由用户设定的 A 股必要回报率加 H 股风险溢价自动推导。"
    judgment["assumptions"] = assumptions


def _normalize_frozen_judgment(
    judgment: dict[str, Any],
    packet: dict[str, Any],
) -> dict[str, Any]:
    normalized = copy.deepcopy(judgment)
    quality = normalized.get("quality_judgment")
    if isinstance(quality, dict):
        quality.pop("gate_pass", None)
    normalized = normalize_required_return_assumptions(
        normalized,
        packet_summary=summarize_packet(packet),
    )
    _backfill_model_assumptions(normalized, packet)
    return _normalize_stress_assumptions(normalized, packet)


def _backfill_model_assumptions(
    judgment: dict[str, Any],
    packet: dict[str, Any],
) -> None:
    assumptions = judgment.setdefault("assumptions", [])
    by_key = {
        str(item.get("key") or ""): item
        for item in assumptions
        if isinstance(item, dict)
    }

    def ensure(
        key: str,
        value: float,
        *,
        unit: str,
        reason: str,
        source_key: str | None = None,
    ) -> None:
        if key in by_key:
            return
        source = by_key.get(source_key) if source_key else None
        refs = (
            list(source.get("evidence_refs", []))
            if source is not None
            else [
                str(fact["fact_id"])
                for fact in packet.get("facts", [])
                if isinstance(fact, dict)
                and isinstance(fact.get("fact_id"), str)
            ][:1]
        )
        item = {
            "key": key,
            "value": value,
            "unit": unit,
            "reason": reason,
            "evidence_refs": refs,
        }
        assumptions.append(item)
        by_key[key] = item

    model_ids = {
        str(item.get("model_id") or "")
        for item in judgment.get("model_selection", [])
        if isinstance(item, dict)
    }
    if "peg" in model_ids:
        ensure(
            "target_peg",
            1.0,
            unit="x",
            reason=(
                "历史冻结运行未记录目标 PEG，模拟回放按 1.0x "
                "中性基线补全。"
            ),
            source_key="growth_pct",
        )
    if "H" not in (packet.get("codes") or {}):
        return
    if "peg" in model_ids:
        ensure(
            "target_peg_h",
            float(by_key["target_peg"]["value"]),
            unit="x",
            reason="沿用历史 A 股目标 PEG 作为 H 股回放基线。",
            source_key="target_peg",
        )
    mappings = {
        "normalized_earnings_pe": (
            ("fair_pe_low", "fair_pe_h_low"),
            ("fair_pe_mid", "fair_pe_h_mid"),
            ("fair_pe_high", "fair_pe_h_high"),
        ),
        "pev_sensitivity": (
            ("pev_low", "pev_h_low"),
            ("pev_mid", "pev_h_mid"),
            ("pev_high", "pev_h_high"),
        ),
        "growth_scenario": (
            ("fair_ps_low", "fair_ps_h_low"),
            ("fair_ps_mid", "fair_ps_h_mid"),
            ("fair_ps_high", "fair_ps_h_high"),
        ),
    }
    for model_id, pairs in mappings.items():
        if model_id not in model_ids:
            continue
        for source_key, target_key in pairs:
            source = by_key.get(source_key)
            if source is None:
                continue
            ensure(
                target_key,
                float(source["value"]),
                unit=str(source.get("unit") or "x"),
                reason="历史冻结运行未区分 A/H 倍数，沿用原倍数回放。",
                source_key=source_key,
            )


def _backfill_packet_for_simulation(
    packet: dict[str, Any],
    judgment: dict[str, Any],
) -> dict[str, Any]:
    model_ids = {
        str(item.get("model_id") or "")
        for item in judgment.get("model_selection", [])
        if isinstance(item, dict)
    }
    if "normalized_earnings_pe" not in model_ids:
        return packet
    facts = packet.get("facts", [])
    if any(
        isinstance(fact, dict)
        and fact.get("metric_code") == "normalized_eps_cycle"
        for fact in facts
    ):
        return packet
    normalized_eps = next(
        (
            item
            for item in judgment.get("assumptions", [])
            if isinstance(item, dict)
            and item.get("key") == "normalized_eps"
        ),
        None,
    )
    value = normalized_eps.get("value") if normalized_eps is not None else None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return packet
    template = next(
        (
            fact
            for fact in facts
            if isinstance(fact, dict)
            and fact.get("metric_code") == "eps_ttm_deduct_basic"
        ),
        None,
    ) or next(
        (
            fact
            for fact in facts
            if isinstance(fact, dict)
            and isinstance(fact.get("value"), (int, float))
        ),
        None,
    )
    if template is None:
        return packet
    updated = copy.deepcopy(packet)
    fact = copy.deepcopy(template)
    fact.update(
        {
            "fact_id": "fact:simulation-normalized-eps",
            "metric_code": "normalized_eps_cycle",
            "value": float(value),
            "unit": "CNY/share",
            "period_start": None,
            "period_type": "annual",
        }
    )
    updated.setdefault("facts", []).append(fact)
    return updated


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
