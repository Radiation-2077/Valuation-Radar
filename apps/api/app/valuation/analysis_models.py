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
}

ANALYSIS_MODEL_IDS = frozenset(ANALYSIS_MODEL_ASSUMPTIONS)
