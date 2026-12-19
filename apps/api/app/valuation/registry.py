from __future__ import annotations

from app.valuation.contracts import ModelDefinition
from app.valuation.models.common import (
    AFTER_TAX_DIVIDEND_DEFINITION,
    CURRENCY_CONVERT_DEFINITION,
    CURRENCY_CONVERT_RANGE_DEFINITION,
    DIVIDEND_ATTRACTIVENESS_DEFINITION,
    EXPECTED_RETURN_DEFINITION,
    LOCAL_TO_CNY_DEFINITION,
    MARKET_VALUATION_METRICS_DEFINITION,
    MAX_DRAWDOWN_DEFINITION,
    POSITION_PRICE_LADDER_DEFINITION,
    POSITION_TRANCHES_DEFINITION,
    SAFETY_MARGIN_DEFINITION,
)
from app.valuation.models.cross_market import (
    AH_PREMIUM_DEFINITION,
    RESIDUAL_PREMIUM_DEFINITION,
)
from app.valuation.models.cyclical import (
    NORMALIZED_PE_DEFINITION,
)
from app.valuation.models.etf import (
    HARMONIC_PB_DEFINITION,
    INDEX_PERCENTILE_DEFINITION,
    NAV_PREMIUM_DEFINITION,
)
from app.valuation.models.financial import PB_ROE_DEFINITION, PEV_DEFINITION
from app.valuation.models.scenario import (
    DISTRESS_RECOVERY_DEFINITION,
    GROWTH_SCENARIO_DEFINITION,
)
from app.valuation.models.stable import GORDON_DEFINITION, PEG_DEFINITION

REGISTRY_VERSION = "1.6.0"

MODEL_REGISTRY: dict[str, ModelDefinition] = {
    definition.model_id: definition
    for definition in (
        SAFETY_MARGIN_DEFINITION,
        AFTER_TAX_DIVIDEND_DEFINITION,
        MARKET_VALUATION_METRICS_DEFINITION,
        CURRENCY_CONVERT_DEFINITION,
        LOCAL_TO_CNY_DEFINITION,
        CURRENCY_CONVERT_RANGE_DEFINITION,
        DIVIDEND_ATTRACTIVENESS_DEFINITION,
        EXPECTED_RETURN_DEFINITION,
        POSITION_TRANCHES_DEFINITION,
        POSITION_PRICE_LADDER_DEFINITION,
        MAX_DRAWDOWN_DEFINITION,
        PB_ROE_DEFINITION,
        NORMALIZED_PE_DEFINITION,
        HARMONIC_PB_DEFINITION,
        NAV_PREMIUM_DEFINITION,
        INDEX_PERCENTILE_DEFINITION,
        GORDON_DEFINITION,
        PEG_DEFINITION,
        PEV_DEFINITION,
        GROWTH_SCENARIO_DEFINITION,
        DISTRESS_RECOVERY_DEFINITION,
        AH_PREMIUM_DEFINITION,
        RESIDUAL_PREMIUM_DEFINITION,
    )
}


def get_model(model_id: str) -> ModelDefinition:
    try:
        return MODEL_REGISTRY[model_id]
    except KeyError as exc:
        raise LookupError(f"unknown model: {model_id}") from exc


def models_for_path(path: str) -> list[ModelDefinition]:
    return [
        definition
        for definition in MODEL_REGISTRY.values()
        if path in definition.paths
    ]
