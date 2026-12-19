from __future__ import annotations

from collections.abc import Iterable

from app.valuation.analysis_models import ANALYSIS_MODEL_IDS
from app.valuation.registry import MODEL_REGISTRY

MODEL_CARD_MODULES = {
    "gordon_reverse": "gordon_reverse",
    "peg": "peg",
    "normalized_earnings_pe": "normalized_earnings",
    "pb_roe": "pb_roe",
    "pev_sensitivity": "pev_sensitivity",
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


def model_card_module(model_id: str) -> str | None:
    return MODEL_CARD_MODULES.get(model_id)
