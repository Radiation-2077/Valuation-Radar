from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.domain.asset_classification import classify_asset_profile


@dataclass(frozen=True)
class DefaultRange:
    minimum: float
    maximum: float
    default: float


@dataclass(frozen=True)
class AssetTypeDefaults:
    code: str
    label: str
    long_term_growth: DefaultRange
    required_return_a: float
    fair_pe: DefaultRange | None = None
    pev: DefaultRange | None = None


TYPE_DEFAULTS = {
    "bank": AssetTypeDefaults(
        code="bank",
        label="银行",
        long_term_growth=DefaultRange(3.0, 4.0, 3.5),
        required_return_a=11.5,
    ),
    "broker": AssetTypeDefaults(
        code="broker",
        label="券商",
        long_term_growth=DefaultRange(3.0, 5.0, 3.0),
        required_return_a=9.0,
    ),
    "insurance": AssetTypeDefaults(
        code="insurance",
        label="保险",
        long_term_growth=DefaultRange(3.0, 4.0, 3.5),
        required_return_a=9.0,
        pev=DefaultRange(0.4, 1.8, 1.0),
    ),
    "stable": AssetTypeDefaults(
        code="stable",
        label="稳定型",
        long_term_growth=DefaultRange(3.0, 6.0, 4.0),
        required_return_a=9.0,
    ),
    "cyclical": AssetTypeDefaults(
        code="cyclical",
        label="周期型",
        long_term_growth=DefaultRange(2.0, 5.0, 3.0),
        required_return_a=9.0,
        fair_pe=DefaultRange(6.0, 25.0, 15.0),
    ),
}

H_SHARE_PREMIUM_MIN = 1.0
H_SHARE_PREMIUM_MAX = 2.0
H_SHARE_PREMIUM_DEFAULT = 1.0

ASSUMPTION_POLICY = {
    "required_return_a": {
        "floor_pct_by_asset_type": {
            code: defaults.required_return_a
            for code, defaults in TYPE_DEFAULTS.items()
        },
        "kind": "按资产类型设置的保守必要回报率下限",
        "derivation": (
            "以人民币无风险利率、中国股票风险溢价和资产类型风险缓冲构成；"
            "当前系统没有保存 ERP、Beta 等完整逐项精算。"
        ),
    },
    "h_share_premium": {
        "minimum_pct": H_SHARE_PREMIUM_MIN,
        "maximum_pct": H_SHARE_PREMIUM_MAX,
        "default_pct": H_SHARE_PREMIUM_DEFAULT,
        "kind": "H 股相对 A 股的市场溢价假设",
    },
}


def asset_type_defaults(packet_summary: dict[str, Any]) -> AssetTypeDefaults:
    instrument = packet_summary.get("instrument")
    instrument = instrument if isinstance(instrument, dict) else {}
    industry = str(instrument.get("industry") or "")
    path = str(instrument.get("path") or "")
    if not path:
        candidates = packet_summary.get("path_candidates")
        if isinstance(candidates, list) and candidates:
            first = candidates[0]
            if isinstance(first, dict):
                path = str(first.get("path") or "")
    name = str(instrument.get("name") or "")
    profile = str(instrument.get("profile") or "") or classify_asset_profile(
        path=path,
        industry=industry,
        name=name,
    )
    return TYPE_DEFAULTS.get(profile, TYPE_DEFAULTS["stable"])


def apply_type_default_bounds(
    assumptions: list[dict[str, Any]],
    *,
    packet_summary: dict[str, Any],
    evidence_refs: list[str],
) -> None:
    defaults = asset_type_defaults(packet_summary)
    by_key = {
        str(item.get("key")): item
        for item in assumptions
    }
    growth = by_key.get("long_term_growth")
    if growth is None:
        growth = {
            "key": "long_term_growth",
            "value": defaults.long_term_growth.default,
            "unit": "%/年",
            "reason": f"{defaults.label}资产默认长期增长基线。",
            "evidence_refs": list(evidence_refs),
        }
        assumptions.append(growth)
        by_key["long_term_growth"] = growth
    _bound(
        growth,
        defaults.long_term_growth,
        label="长期增长",
    )
    for key in (
        "fair_pe_low",
        "fair_pe_mid",
        "fair_pe_high",
        "fair_pe_h_low",
        "fair_pe_h_mid",
        "fair_pe_h_high",
        "pev_low",
        "pev_mid",
        "pev_high",
        "pev_h_low",
        "pev_h_mid",
        "pev_h_high",
    ):
        item = by_key.get(key)
        if item is None:
            continue
        if key.startswith("fair_pe") and defaults.fair_pe is not None:
            _bound(item, defaults.fair_pe, label="正常化 PE")
        elif key.startswith("pev") and defaults.pev is not None:
            _bound(item, defaults.pev, label="P/EV")


def _bound(
    item: dict[str, Any],
    bound: DefaultRange,
    *,
    label: str,
) -> None:
    value = item.get("value")
    if not isinstance(value, (int, float)):
        return
    bounded = min(max(float(value), bound.minimum), bound.maximum)
    if bounded == float(value):
        return
    item["value"] = bounded
    item["reason"] = (
        str(item.get("reason") or "")
        + f"；{label}已按资产类型默认边界约束为 "
        f"{bound.minimum:.1f}–{bound.maximum:.1f}"
    ).strip("；")
