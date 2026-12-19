from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from app.domain.asset_classification import classify_asset_profile
from app.valuation.analysis_models import ANALYSIS_MODEL_IDS
from app.valuation.registry import MODEL_REGISTRY

MODEL_CARD_MODULES = {
    "gordon_reverse": "gordon_reverse",
    "peg": "peg",
    "normalized_earnings_pe": "normalized_earnings",
    "pb_roe": "pb_roe",
    "pev_sensitivity": "pev_sensitivity",
    "growth_scenario": "growth_scenario",
    "distress_recovery": "distress_recovery",
}


def analysis_models_for_paths(paths: Iterable[str]) -> set[str]:
    allowed_paths = set(paths)
    return {
        model_id
        for model_id in ANALYSIS_MODEL_IDS
        if model_id in MODEL_CARD_MODULES
        and MODEL_REGISTRY[model_id].paths & allowed_paths
    }


def analysis_models_for_path(path: str) -> set[str]:
    return analysis_models_for_paths((path,))


def analysis_models_for_packet(
    packet_summary: dict[str, Any],
) -> set[str]:
    candidates = {
        str(candidate.get("path"))
        for candidate in packet_summary.get("path_candidates", [])
        if isinstance(candidate, dict) and candidate.get("path")
    }
    instrument = packet_summary.get("instrument")
    instrument = instrument if isinstance(instrument, dict) else {}
    path = (
        str(instrument.get("path") or "")
        or next(iter(sorted(candidates)), "")
    )
    profile = str(instrument.get("profile") or "") or classify_asset_profile(
        path=path,
        industry=str(instrument.get("industry") or ""),
        name=str(instrument.get("name") or ""),
    )
    allowed = analysis_models_for_paths(candidates)
    if profile != "insurance":
        allowed.discard("pev_sensitivity")
    if profile not in {"cyclical"}:
        allowed.discard("normalized_earnings_pe")
    if profile not in {"stable", "cyclical"}:
        allowed.discard("growth_scenario")
    if profile == "bank":
        allowed.discard("distress_recovery")
    return allowed


def model_card_module(model_id: str) -> str | None:
    return MODEL_CARD_MODULES.get(model_id)
