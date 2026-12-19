from __future__ import annotations

ANALYSIS_MODEL_ASSUMPTIONS: dict[str, tuple[str, ...]] = {
    "pb_roe": (),
    "pev_sensitivity": ("pev_low", "pev_mid", "pev_high"),
    "normalized_earnings_pe": (
        "fair_pe_low",
        "fair_pe_mid",
        "fair_pe_high",
    ),
    "gordon_reverse": (),
    "peg": ("growth_pct", "target_peg"),
    "growth_scenario": (
        "fair_ps_low",
        "fair_ps_mid",
        "fair_ps_high",
    ),
    "distress_recovery": (
        "survival_probability_low",
        "survival_probability_mid",
        "survival_probability_high",
        "going_concern_pb",
        "liquidation_recovery_pct",
    ),
}

ANALYSIS_MODEL_IDS = frozenset(ANALYSIS_MODEL_ASSUMPTIONS)
