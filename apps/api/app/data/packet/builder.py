from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.data.packet.contracts import validate_contract
from app.data.packet.metrics import price_to_book
from app.data.packet.quality import QualityIssue, QualityReport, evaluate_quality
from app.data.packet.requirements import (
    AH_PREMIUM_REQUIREMENTS,
    MACRO_MAX_AGE_DAYS,
    MetricRequirement,
    classify_path,
    requirements_for,
)
from app.models import (
    FactObservation,
    Instrument,
    Listing,
    MacroObservation,
    SourceSnapshot,
)


@dataclass(frozen=True)
class PacketBuildResult:
    status: str
    collection_result: dict[str, Any]
    quality: QualityReport
    packet: dict[str, Any] | None
    summary: dict[str, Any] | None


def build_valuation_packet(
    session: Session,
    *,
    instrument_id: int,
    as_of: date,
    run_id: str,
    storage_root: Path,
    fixture_provenance: str = "live_run",
    valuation_path: str | None = None,
    asset_profile: str | None = None,
    path_classification: dict[str, Any] | None = None,
) -> PacketBuildResult:
    instrument = session.get(Instrument, instrument_id)
    if instrument is None:
        raise LookupError(f"instrument {instrument_id} does not exist")
    all_listings = list(session.scalars(
        select(Listing)
        .where(Listing.instrument_id == instrument_id)
        .order_by(Listing.market, Listing.code)
    ).all())
    if not all_listings:
        raise ValueError("instrument has no listings")
    listings, market_warnings = _valuation_listings(
        session,
        instrument=instrument,
        listings=all_listings,
        as_of=as_of,
    )
    path = valuation_path or classify_path(instrument)
    requirement_items = list(requirements_for(path))
    if {"A", "H"}.issubset({listing.market for listing in listings}):
        requirement_items.extend(AH_PREMIUM_REQUIREMENTS)
    requirements = tuple(requirement_items)
    quality = evaluate_quality(
        session,
        instrument=instrument,
        listings=listings,
        requirements=requirements,
        as_of=as_of,
        storage_root=storage_root,
    )
    if market_warnings:
        quality = replace(
            quality,
            warnings=[*quality.warnings, *market_warnings],
            omissions=[
                *quality.omissions,
                *(
                    {
                        "metric_code": "market.valuation",
                        "reason": warning,
                    }
                    for warning in market_warnings
                ),
            ],
        )
    if not listings:
        quality = replace(
            quality,
            status="blocked",
            issues=[
                *quality.issues,
                QualityIssue(
                    "market_history_insufficient",
                    "所有上市市场的估值历史均不足，本次不估值",
                    "market.valuation",
                ),
            ],
        )
    collection = _collection_result(
        run_id=run_id,
        as_of=as_of,
        instrument=instrument,
        requirements=requirements,
        quality=quality,
    )
    validate_contract("collection_result_v1", collection)
    if quality.status != "accepted":
        return PacketBuildResult(
            status="blocked",
            collection_result=collection,
            quality=quality,
            packet=None,
            summary=None,
        )

    snapshots = _snapshots(session, quality.selected_snapshot_ids)
    packet_facts = _packet_facts(quality)
    packet_facts.extend(
        _macro_packet_facts(
            session,
            as_of=as_of,
            existing_codes={
                str(fact["metric_code"])
                for fact in packet_facts
            },
        )
    )
    derived_metrics = _derived_metrics(quality, packet_facts)
    path_candidate = _path_candidate(
        path,
        packet_facts,
        classification=path_classification,
    )
    instrument_payload: dict[str, Any] = {
        "id": instrument.id,
        "name": instrument.name,
        "asset_type": instrument.asset_type,
        "path": path,
        "industry": instrument.industry,
    }
    if asset_profile:
        instrument_payload["profile"] = asset_profile
    model_inputs = _model_inputs(quality, packet_facts)
    packet: dict[str, Any] = {
        "schema_version": "1.0",
        "run_id": run_id,
        "instrument": instrument_payload,
        "as_of": as_of.isoformat(),
        "analysis_date": as_of.isoformat(),
        "timezone": "Asia/Shanghai",
        "codes": {
            listing.market: listing.code
            for listing in listings
        },
        "facts": packet_facts,
        "derived_metrics": derived_metrics,
        "source_snapshots": [
            {
                "snapshot_id": f"snap:{snapshot.id}",
                "provider": snapshot.provider,
                "validation_passed": True,
                "observed_at": (
                    snapshot.observed_at or as_of
                ).isoformat(),
                "available_at": (
                    snapshot.available_at or as_of
                ).isoformat(),
                "content_sha256": snapshot.content_sha256,
            }
            for snapshot in snapshots
        ],
        "path_candidates": [path_candidate],
        "model_inputs": model_inputs,
        "data_quality": {
            "status": (
                "complete"
                if not quality.warnings
                else "complete_with_optional_warnings"
            ),
            "missing": [],
            "warnings": quality.warnings,
            "crosscheck_failures": [],
            "omissions": [
                item["reason"]
                for item in quality.omissions
            ],
        },
        "collection_result_sha256": collection["collection_result_sha256"],
        "packet_sha256": "",
        "fixture_provenance": fixture_provenance,
    }
    packet["packet_sha256"] = sha256_without(packet, "packet_sha256")
    summary = summarize_packet(packet)
    validate_contract("valuation_packet_v1", packet)
    validate_contract("valuation_packet_summary_v1", summary)
    return PacketBuildResult(
        status="accepted",
        collection_result=collection,
        quality=quality,
        packet=packet,
        summary=summary,
    )


def _valuation_listings(
    session: Session,
    *,
    instrument: Instrument,
    listings: list[Listing],
    as_of: date,
) -> tuple[list[Listing], list[str]]:
    available: list[Listing] = []
    warnings: list[str] = []
    for listing in listings:
        if listing.market != "H":
            available.append(listing)
            continue
        metric_code = f"valuation.{listing.market.lower()}.pb_percentile"
        latest_period = session.scalar(
            select(FactObservation.period_end)
            .where(
                FactObservation.instrument_id == instrument.id,
                FactObservation.metric_code == metric_code,
                FactObservation.observed_at <= as_of,
                FactObservation.available_at <= as_of,
            )
            .order_by(FactObservation.period_end.desc())
            .limit(1)
        )
        if latest_period is not None and (as_of - latest_period).days <= 31:
            available.append(listing)
        else:
            warnings.append(
                f"{listing.market} 市场上市时间或历史样本不足，本次跳过该市场估值"
            )
    return available, warnings


def summarize_packet(packet: dict[str, Any]) -> dict[str, Any]:
    instrument = {
        "name": packet["instrument"]["name"],
        "asset_type": packet["instrument"]["asset_type"],
        "codes": packet["codes"],
        "path": packet["instrument"].get("path", ""),
        "industry": packet["instrument"].get("industry", ""),
    }
    if packet["instrument"].get("profile"):
        instrument["profile"] = str(packet["instrument"]["profile"])
    summary: dict[str, Any] = {
        "schema_version": "1.0",
        "packet_sha256": packet["packet_sha256"],
        "summary_sha256": "",
        "instrument": instrument,
        "as_of": packet["as_of"],
        "data_quality": {
            "status": packet["data_quality"]["status"],
            "warnings": packet["data_quality"]["warnings"],
        },
        "path_candidates": [
            {
                "path": candidate["path"],
                "score": candidate["score"],
                "reason": candidate["reasons"][0],
            }
            for candidate in packet["path_candidates"]
        ],
        "key_metrics": [
            {
                "metric_id": metric["metric_id"],
                "value": metric["value"],
                "unit": metric["unit"],
                "as_of": metric["as_of"],
            }
            for metric in packet["derived_metrics"]
        ],
        "evidence_index": [
            {
                "ref": fact["fact_id"],
                "label": fact["metric_code"],
                "source_id": fact["source_snapshot_id"],
            }
            for fact in _summary_evidence_facts(packet["facts"])
        ],
        "changed_since_previous": [],
    }
    summary["summary_sha256"] = sha256_without(summary, "summary_sha256")
    return summary


def _summary_evidence_facts(
    facts: list[dict[str, Any]],
    *,
    limit: int = 48,
) -> list[dict[str, Any]]:
    priority_codes = {
        "business.main_business": 1,
        "business.segment_mix": 2,
        "business.competitive_advantage": 3,
        "company.profile": 4,
        "business.industry_background": 5,
        "company.business_scope": 6,
        "company.industry": 7,
        "book_value_per_share": 20,
        "revenue": 21,
        "net_profit_parent": 22,
        "net_profit_ttm": 23,
        "roe_ttm": 24,
        "roe_weighted": 25,
        "eps_ttm_deduct_basic": 26,
        "eps_ttm_basic": 27,
        "eps_basic": 28,
        "eps_deduct_basic": 29,
        "consensus.eps_growth_next_fy": 30,
        "consensus.eps_cagr_3y": 31,
        "consensus.eps_forecast_1": 32,
        "consensus.eps_forecast_2": 33,
        "consensus.eps_forecast_3": 34,
        "dividend.cash_per_share_ttm": 35,
        "dividend.cash_per_share_pretax": 36,
        "dividend.yield_reported": 37,
        "valuation.a.pb_percentile": 40,
        "valuation.h.pb_percentile": 41,
        "valuation.a.pe_ttm": 42,
        "valuation.a.pb_mrq": 43,
        "capital_adequacy_ratio": 44,
        "core_tier_1_capital_ratio": 45,
        "npl_ratio": 46,
        "special_mention_ratio": 47,
        "overdue_loan_ratio": 48,
        "credit_cost": 49,
        "provision_coverage_ratio": 50,
        "loan_provision_ratio": 51,
        "roa": 52,
        "rorwa": 53,
        "net_interest_margin": 54,
        "cost_income_ratio": 55,
        "loan_to_deposit_ratio": 56,
        "deposit_cost": 57,
        "demand_deposit_ratio": 58,
        "liquidity_coverage_ratio": 59,
        "net_stable_funding_ratio": 60,
        "capital_leverage_ratio": 61,
        "retail_customer_count": 62,
        "retail_aum": 63,
        "msci_esg_rating_level": 64,
    }

    def rank(fact: dict[str, Any]) -> tuple[int, int, str, str, str]:
        code = str(fact["metric_code"])
        if code.startswith("macro."):
            priority = 0
            group = 0
        elif code.startswith("quote.price_"):
            priority = 10
            group = 0
        else:
            priority = priority_codes.get(code, 90)
            group = 1 if priority < 90 else 2
        return (
            priority,
            group,
            code,
            str(fact.get("period_end") or ""),
            str(fact["fact_id"]),
        )

    selected: list[dict[str, Any]] = []
    seen_codes: set[str] = set()
    for fact in sorted(facts, key=rank):
        code = str(fact["metric_code"])
        if code in seen_codes:
            continue
        selected.append(fact)
        seen_codes.add(code)
        if len(selected) >= limit:
            break
    return selected


def write_packet_result(result: PacketBuildResult, output_dir: Path) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    written = [
        _write_json_atomic(output_dir / "collection_result.json", result.collection_result)
    ]
    if result.packet is not None:
        written.append(_write_json_atomic(output_dir / "valuation_packet.json", result.packet))
    if result.summary is not None:
        written.append(
            _write_json_atomic(
                output_dir / "valuation_packet_summary.json",
                result.summary,
            )
        )
    return written


def sha256_without(payload: dict[str, Any], field: str) -> str:
    content = dict(payload)
    content[field] = ""
    return "sha256:" + hashlib.sha256(
        json.dumps(
            content,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def _collection_result(
    *,
    run_id: str,
    as_of: date,
    instrument: Instrument,
    requirements: tuple[MetricRequirement, ...],
    quality: QualityReport,
) -> dict[str, Any]:
    selected_fact_ids = [
        fact_id
        for metric in quality.resolved.values()
        for fact_id in (fact.id for fact in metric.facts)
    ]
    quoted_fact_ids = [
        f"quote:{listing_id}:{quote.id}"
        for metric in quality.resolved.values()
        for listing_id, quote in metric.quotes.items()
    ]
    config = {
        "as_of": as_of.isoformat(),
        "requirements": [
            {
                "metric_code": requirement.metric_code,
                "source_kind": requirement.source_kind,
                "max_age_days": requirement.max_age_days,
                "min_sources": requirement.min_sources,
                "allow_single_source": requirement.allow_single_source,
            }
            for requirement in requirements
        ],
    }
    result: dict[str, Any] = {
        "schema_version": "1.0",
        "run_id": run_id,
        "status": quality.status,
        "as_of": as_of.isoformat(),
        "required_metric_codes": [
            requirement.metric_code for requirement in requirements
        ],
        "reusable_fact_ids": [],
        "accepted_fact_ids": [
            *(f"fact:{fact_id}" for fact_id in selected_fact_ids),
            *quoted_fact_ids,
        ],
        "attempt_ids": [
            f"attempt:{attempt_id}"
            for attempt_id in sorted(quality.selected_attempt_ids)
        ],
        "snapshot_ids": [
            f"snap:{snapshot_id}"
            for snapshot_id in sorted(quality.selected_snapshot_ids)
        ],
        "used_fallbacks": [],
        "crosschecks": _crosschecks(quality),
        "warnings": quality.warnings,
        "omissions": quality.omissions,
        "blocking_errors": [
            {
                "error_code": issue.error_code,
                "stage": "packet_quality",
                "retryable": False,
                "instrument_id": instrument.id,
                "market": issue.market,
                "metric_codes": [issue.metric_code],
                "attempt_ids": [],
                "snapshot_ids": [],
                "message": issue.message,
            }
            for issue in quality.issues
        ],
        "collection_config_sha256": _sha256(config),
        "metric_collection_policy_sha256": _sha256(config["requirements"]),
        "collection_result_sha256": "",
    }
    result["collection_result_sha256"] = sha256_without(
        result,
        "collection_result_sha256",
    )
    return result


def _packet_facts(quality: QualityReport) -> list[dict[str, Any]]:
    facts: list[dict[str, Any]] = []
    seen: set[str] = set()
    for resolved in quality.resolved.values():
        for fact in _latest_fact_versions(resolved.facts):
            value = (
                fact.numeric_value
                if fact.numeric_value is not None
                else fact.text_value
            )
            if value is None:
                continue
            ref = f"fact:{fact.id}"
            if ref in seen:
                continue
            seen.add(ref)
            facts.append(
                {
                    "fact_id": ref,
                    "metric_code": fact.metric_code,
                    "period_start": (
                        fact.period_start.isoformat()
                        if fact.period_start is not None
                        else None
                    ),
                    "period_end": fact.period_end.isoformat(),
                    "period_type": fact.period_type,
                    "value": value,
                    "unit": fact.unit,
                    "observed_at": fact.observed_at.isoformat(),
                    "available_at": fact.available_at.isoformat(),
                    "available_at_basis": fact.available_at_basis,
                    "backtest_eligible": fact.backtest_eligible,
                    "source_snapshot_id": f"snap:{fact.source_snapshot_id}",
                    "source_attempt_id": f"attempt:{fact.source_attempt_id}",
                    "quality_status": fact.quality_status,
                }
            )
        for listing_id, quote in resolved.quotes.items():
            ref = f"quote:{listing_id}:{quote.id}"
            if ref in seen:
                continue
            seen.add(ref)
            listing = quote.listing
            facts.append(
                {
                    "fact_id": ref,
                    "metric_code": f"quote.price_{listing.market.lower()}",
                    "period_start": None,
                    "period_end": quote.quote_date.isoformat(),
                    "period_type": "point_in_time",
                    "value": quote.price,
                    "unit": f"{listing.currency}/share",
                    "observed_at": quote.quote_date.isoformat(),
                    "available_at": quote.quote_date.isoformat(),
                    "available_at_basis": "fetched_at",
                    "backtest_eligible": True,
                    "source_snapshot_id": f"snap:{quote.source_snapshot_id}",
                    "source_attempt_id": f"attempt:{quote.source_attempt_id}",
                    "quality_status": "verified",
                }
            )
    return sorted(
        facts,
        key=lambda item: (item["metric_code"], item["period_end"], item["fact_id"]),
    )


def _latest_fact_versions(
    facts: tuple[FactObservation, ...],
) -> list[FactObservation]:
    latest: dict[
        tuple[str, date, str, str, str],
        FactObservation,
    ] = {}
    for fact in facts:
        key = (
            fact.metric_code,
            fact.period_end,
            fact.period_type,
            fact.basis,
            fact.adapter_id,
        )
        current = latest.get(key)
        if current is None or (
            fact.source_attempt_id or -1,
            fact.id,
        ) > (
            current.source_attempt_id or -1,
            current.id,
        ):
            latest[key] = fact
    return list(latest.values())


def _derived_metrics(
    quality: QualityReport,
    packet_facts: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    bps = _canonical_fact(quality, "book_value_per_share")
    quote = next(
        (fact for fact in packet_facts if fact["metric_code"].startswith("quote.price_")),
        None,
    )
    if bps is None or quote is None:
        return []
    book_value_per_share = float(bps.numeric_value or 0)
    if book_value_per_share <= 0:
        return []
    value = price_to_book(
        current_price=float(quote["value"]),
        book_value_per_share=book_value_per_share,
    )
    input_refs = [f"fact:{bps.id}", quote["fact_id"]]
    output_hash = _sha256(
        {
            "formula_id": "pb.v1",
            "inputs": input_refs,
            "parameters": {},
            "value": value,
        }
    )
    return [
        {
            "metric_id": "metric:pb",
            "metric_code": "pb",
            "value": value,
            "unit": "x",
            "as_of": quote["period_end"],
            "formula_id": "pb.v1",
            "input_refs": input_refs,
            "parameters": {},
            "formula_version": "1.0.0",
            "output_hash": output_hash,
        }
    ]


def _path_candidate(
    path: str,
    facts: list[dict[str, Any]],
    *,
    classification: dict[str, Any] | None = None,
) -> dict[str, Any]:
    labels = {
        "financial": "行业匹配金融估值路径",
        "stable": "利润和现金流特征匹配稳定增长路径",
        "cyclical": "利润波动特征匹配周期路径",
        "etf": "资产类型为 ETF",
    }
    fact_ids = {str(fact["fact_id"]) for fact in facts}
    if classification and classification.get("path") == path:
        confidence = str(classification.get("confidence") or "low")
        score = {"high": 100, "medium": 85, "low": 70}.get(confidence, 70)
        refs = [
            str(ref)
            for ref in classification.get("evidence_refs", [])
            if str(ref) in fact_ids
        ]
        reason = str(classification.get("reason") or labels[path])
        source = str(classification.get("source") or "")
        prefix = "AI 分类" if source in {"ai", "cache"} else "规则兜底"
        return {
            "path": path,
            "score": score,
            "reasons": [f"{prefix}：{reason}"],
            "evidence_refs": refs or [fact["fact_id"] for fact in facts[:3]],
        }
    return {
        "path": path,
        "score": 100,
        "reasons": [labels[path]],
        "evidence_refs": [fact["fact_id"] for fact in facts[:3]],
    }


def _macro_packet_facts(
    session: Session,
    *,
    as_of: date,
    existing_codes: set[str],
) -> list[dict[str, Any]]:
    cutoff = datetime.combine(as_of, time.max)
    stale_before = as_of - timedelta(days=MACRO_MAX_AGE_DAYS)
    rows = session.scalars(
        select(MacroObservation)
        .where(
            MacroObservation.key.in_(
                ("rf_cny", "rf_usd", "usd_cny", "hkd_cny")
            ),
            MacroObservation.observed_at <= cutoff,
            MacroObservation.as_of <= as_of,
            MacroObservation.as_of >= stale_before,
        )
        .order_by(
            MacroObservation.observed_at.desc(),
            MacroObservation.id.desc(),
        )
    ).all()
    latest: dict[str, MacroObservation] = {}
    for row in rows:
        latest.setdefault(row.key, row)
    return [
        {
            "fact_id": f"macro:{row.id}",
            "metric_code": f"macro.{key}",
            "period_start": None,
            "period_end": row.as_of.isoformat(),
            "period_type": "point_in_time",
            "value": row.value,
            "unit": row.unit,
            "observed_at": row.observed_at.date().isoformat(),
            "available_at": row.as_of.isoformat(),
            "available_at_basis": "fetched_at",
            "backtest_eligible": True,
            "source_snapshot_id": f"macro:{row.id}",
            "source_attempt_id": f"macro:{row.id}",
            "quality_status": "single_source",
        }
        for key, row in sorted(latest.items())
        if f"macro.{key}" not in existing_codes
    ]
def _model_inputs(
    quality: QualityReport,
    packet_facts: list[dict[str, Any]],
) -> dict[str, list[str]]:
    inputs: dict[str, list[str]] = {}
    for metric_code, resolved in quality.resolved.items():
        if resolved.requirement.source_kind == "quote":
            inputs[metric_code] = [
                fact["fact_id"]
                for fact in packet_facts
                if fact["metric_code"].startswith("quote.price_")
            ]
        else:
            inputs[metric_code] = [
                f"fact:{fact.id}" for fact in resolved.facts
            ]
    return inputs


def _crosschecks(quality: QualityReport) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for metric_code, resolved in quality.resolved.items():
        if len(resolved.facts) < 2:
            continue
        values = [
            float(fact.numeric_value)
            for fact in resolved.facts
            if fact.numeric_value is not None
        ]
        if not values:
            continue
        relative_diff = (
            (max(values) - min(values)) / max(abs(min(values)), abs(max(values)), 1e-12) * 100
        )
        status = (
            "passed"
            if all(fact.quality_status == "crosschecked" for fact in resolved.facts)
            else "failed"
        )
        results.append(
            {
                "metric_code": metric_code,
                "status": status,
                "sources": sorted({fact.adapter_id for fact in resolved.facts}),
                "relative_diff_pct": relative_diff,
            }
        )
    return results


def _snapshots(
    session: Session,
    snapshot_ids: set[int],
) -> list[SourceSnapshot]:
    if not snapshot_ids:
        return []
    return list(
        session.scalars(
            select(SourceSnapshot)
            .where(SourceSnapshot.id.in_(snapshot_ids))
            .order_by(SourceSnapshot.id)
        ).all()
    )


def _canonical_fact(
    quality: QualityReport,
    metric_code: str,
) -> FactObservation | None:
    resolved = quality.resolved.get(metric_code)
    if resolved is None or not resolved.facts:
        return None
    return sorted(resolved.facts, key=lambda fact: fact.adapter_id)[0]


def _sha256(payload: object) -> str:
    return "sha256:" + hashlib.sha256(
        json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> Path:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)
    return path
