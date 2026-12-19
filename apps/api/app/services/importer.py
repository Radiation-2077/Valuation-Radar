from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.domain.card_fields import confidence_label, display_label
from app.models import (
    Instrument,
    Listing,
    ValuationMarket,
    ValuationReport,
)
from app.services.card_contract import CardContractError, validate_v1_2_card


class CardValidationError(ValueError):
    pass


def validate_card(card: dict[str, Any], source_path: Path | None = None) -> None:
    label = str(source_path or card.get("name") or "unknown")
    required = (
        "schema_version",
        "analysis_date",
        "name",
        "asset_type",
        "path",
        "quality",
        "conclusion",
        "macro",
        "markets",
    )
    missing = [key for key in required if key not in card]
    if missing:
        raise CardValidationError(f"{label} 缺少字段：{', '.join(missing)}")
    schema_version = str(card["schema_version"])
    if schema_version != "1.2":
        raise CardValidationError(
            f"{label} schema_version 非法：{schema_version}（只支持 1.2）"
        )
    _validate_v1_2_card(card, label)
    try:
        analysis_date = date.fromisoformat(str(card["analysis_date"]))
    except ValueError as exc:
        raise CardValidationError(f"{label} analysis_date 非 ISO 日期") from exc
    if not isinstance(card.get("markets"), list) or not card["markets"]:
        raise CardValidationError(f"{label} markets 必须是非空数组")

    seen_markets: set[tuple[str, str]] = set()
    for market in card["markets"]:
        market_key = (str(market.get("market") or ""), str(market.get("code") or ""))
        if market_key in seen_markets:
            raise CardValidationError(f"{label} 存在重复市场：{market_key}")
        seen_markets.add(market_key)
        for key in ("price", "fair_low", "fair_mid", "fair_high", "expected_return"):
            if market.get(key) is None:
                raise CardValidationError(f"{label} {market_key[0]} 缺少 {key}")
        low = float(market["fair_low"])
        mid = float(market["fair_mid"])
        high = float(market["fair_high"])
        if not 0 <= low <= mid <= high:
            raise CardValidationError(f"{label} {market_key[0]} 合理区间顺序错误")
        drawdown = (market.get("downside") or {}).get("max_drawdown_pct")
        if isinstance(drawdown, (int, float)) and drawdown > 0:
            raise CardValidationError(f"{label} {market_key[0]} 最大回撤必须为负数")
        safety_margin = market.get("safety_margin_pct")
        if isinstance(safety_margin, (int, float)):
            price = float(market["price"])
            expected = (
                (mid - price) / mid * 100
                if mid > 0
                else (-100.0 if price > 0 else 0.0)
            )
            if abs(expected - float(safety_margin)) > 0.25:
                raise CardValidationError(f"{label} {market_key[0]} 安全边际与现价/中枢不一致")
    if analysis_date > date.today():
        raise CardValidationError(f"{label} analysis_date 晚于当前日期")


def _import_card(
    session: Session,
    card: dict[str, Any],
    detail_json: dict[str, Any],
    source: str,
    status: str,
    apply_metadata: bool = True,
) -> bool:
    card_bytes = json.dumps(card, ensure_ascii=False, sort_keys=True).encode("utf-8")
    card_hash = hashlib.sha256(card_bytes).hexdigest()
    analysis_date = date.fromisoformat(str(card["analysis_date"]))
    conclusion = card["conclusion"]

    instrument = session.scalar(select(Instrument).where(Instrument.name == card["name"]))
    if instrument is None:
        instrument = Instrument(name=str(card["name"]))
        session.add(instrument)
    elif instrument.archived_at is not None:
        raise CardValidationError(f"标的 {instrument.name} 已归档，不能导入新的估值")
    if apply_metadata:
        apply_instrument_metadata(instrument, card)
    session.flush()

    existing = session.scalar(
        select(ValuationReport).where(
            ValuationReport.instrument_id == instrument.id,
            ValuationReport.analysis_date == analysis_date,
            ValuationReport.card_sha256 == card_hash,
        )
    )
    if existing is not None:
        if detail_json:
            existing.detail_json = detail_json
        return False

    revision = (
        session.scalar(
            select(func.max(ValuationReport.revision)).where(
                ValuationReport.instrument_id == instrument.id,
                ValuationReport.analysis_date == analysis_date,
            )
        )
        or 0
    ) + 1
    generated_at = _parse_datetime(card.get("generated_at"))
    report = ValuationReport(
        instrument_id=instrument.id,
        analysis_date=analysis_date,
        generated_at=generated_at,
        revision=revision,
        schema_version=str(card["schema_version"]),
        source=source,
        macro=dict(card.get("macro") or {}),
        risks=[str(item) for item in card.get("risks") or []],
        missing=[str(item) for item in card.get("missing") or []],
        notes=str(card.get("notes") or ""),
        raw_card=card,
        detail_json=detail_json,
        card_sha256=card_hash,
        status=status,
    )
    session.add(report)
    session.flush()

    codes = card.get("codes") or {}
    for market in card["markets"]:
        market_code = str(market.get("code") or codes.get(str(market.get("market"))) or "")
        if not market_code:
            raise CardValidationError(f"{card['name']} 市场缺少证券代码")
        listing = session.scalar(
            select(Listing).where(
                Listing.market == str(market.get("market") or ""),
                Listing.code == market_code,
            )
        )
        if listing is None:
            listing = Listing(
                instrument_id=instrument.id,
                market=str(market.get("market") or ""),
                code=market_code,
                currency=str(market.get("currency") or "CNY"),
            )
            session.add(listing)
            session.flush()
        elif listing.instrument_id != instrument.id:
            raise CardValidationError(f"证券代码 {market_code} 已属于其他标的")

        valuation = market.get("valuation") or {}
        session.add(
            ValuationMarket(
                report_id=report.id,
                listing_id=listing.id,
                price=float(market["price"]),
                price_date=_parse_date(market.get("price_date"), analysis_date),
                fair_low=float(market["fair_low"]),
                fair_mid=float(market["fair_mid"]),
                fair_high=float(market["fair_high"]),
                safety_margin_pct=_optional_float(market.get("safety_margin_pct")),
                pe=_optional_float(valuation.get("pe")),
                pb=_optional_float(valuation.get("pb")),
                dividend_yield_after_tax=_optional_float(valuation.get("dividend_yield_after_tax")),
                percentile=_optional_float(valuation.get("percentile")),
                gauges=(
                    dict(market.get("gauges") or {})
                    if "gauges" in market
                    else {"certainty": market.get("certainty")}
                ),
                expected_return=dict(market["expected_return"]),
                downside=dict(market.get("downside") or {}),
                position=dict(market.get("position") or {}),
                verdict=display_label(
                    market.get("verdict") or conclusion.get("verdict"),
                ),
            )
        )
    return True


def import_valuation_card(
    session: Session,
    card_path: Path,
    *,
    source: str = "import",
) -> ValuationReport:
    card = json.loads(card_path.read_text(encoding="utf-8"))
    validate_card(card, card_path)
    if card["schema_version"] != "1.2":
        raise CardValidationError("新候选估值必须使用 schema 1.2")
    instrument = session.scalar(select(Instrument).where(Instrument.name == card["name"]))
    if instrument is None:
        raise CardValidationError(f"候选估值对应的标的不存在：{card['name']}")
    imported = _import_card(
        session,
        card,
        dict(card["presentation"]),
        source=source,
        status="published",
        apply_metadata=True,
    )
    card_hash = hashlib.sha256(
        json.dumps(card, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    report = session.scalar(
        select(ValuationReport).where(
            ValuationReport.instrument_id == instrument.id,
            ValuationReport.card_sha256 == card_hash,
        )
    )
    if report is None:
        raise RuntimeError("候选估值导入后未能找到版本记录" if not imported else "候选估值导入失败")
    return report


def apply_instrument_metadata(instrument: Instrument, card: dict[str, Any]) -> None:
    quality = card["quality"]
    conclusion = card["conclusion"]
    instrument.asset_type = str(card["asset_type"])
    instrument.path = str(card["path"])
    instrument.industry = str(card.get("industry") or "")
    instrument.cycle_stage = str(card.get("cycle_stage") or "")
    instrument.cycle_position = _optional_float(card.get("cycle_position"))
    instrument.quality_rating = int(quality.get("rating") or 0)
    instrument.quality_label = str(quality.get("label") or "")
    instrument.quality_score = float(quality.get("score") or 0)
    instrument.moat = str(quality.get("moat") or "")
    instrument.quality_summary = str(quality.get("summary") or "")
    instrument.verdict = display_label(conclusion.get("verdict"))
    instrument.thesis = str(conclusion.get("thesis") or "")
    instrument.confidence = confidence_label(conclusion.get("confidence"))


def _validate_v1_2_card(card: dict[str, Any], label: str) -> None:
    try:
        validate_v1_2_card(card)
    except CardContractError as exc:
        raise CardValidationError(f"{label} schema 1.2 校验失败：{exc}") from exc



def _parse_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    return parsed


def _parse_date(value: object, default: date) -> date:
    if isinstance(value, str) and value:
        return date.fromisoformat(value)
    return default


def _optional_float(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None
