from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from app.domain.asset_classification import classify_asset_path

MACRO_MAX_AGE_DAYS = 10
BUSINESS_EVIDENCE_MAX_AGE_DAYS = 550


@dataclass(frozen=True)
class MetricRequirement:
    metric_code: str
    unit: str
    source_kind: str = "fact"
    max_age_days: int = 550
    min_sources: int = 1
    allow_single_source: bool = True
    period_types: tuple[str, ...] = ("annual", "ytd")
    optional: bool = False


QUOTE_REQUIREMENT = MetricRequirement(
    metric_code="quote.price",
    unit="",
    source_kind="quote",
    max_age_days=7,
)

CARD_METRIC_REQUIREMENTS = (
    MetricRequirement(
        metric_code="valuation.pe_ttm",
        unit="x",
        max_age_days=31,
        period_types=("point_in_time",),
        optional=True,
    ),
    MetricRequirement(
        metric_code="valuation.pb_percentile",
        unit="%",
        max_age_days=31,
        period_types=("point_in_time",),
        optional=True,
    ),
    MetricRequirement(
        metric_code="dividend.yield_after_tax",
        unit="%",
        max_age_days=550,
        period_types=("point_in_time",),
        optional=True,
    ),
    MetricRequirement(
        metric_code="dividend.yield_reported",
        unit="%",
        max_age_days=550,
        period_types=("point_in_time",),
        optional=True,
    ),
    MetricRequirement(
        metric_code="dividend.cash_per_share_pretax",
        unit="CNY/share",
        max_age_days=550,
        period_types=("point_in_time",),
        optional=True,
    ),
    MetricRequirement(
        metric_code="dividend.cash_per_share_ttm",
        unit="CNY/share",
        max_age_days=550,
        period_types=("ttm",),
        optional=True,
    ),
    MetricRequirement(
        metric_code="eps_ttm_basic",
        unit="CNY/share",
        max_age_days=550,
        period_types=("ttm",),
        optional=True,
    ),
    MetricRequirement(
        metric_code="eps_ttm_deduct_basic",
        unit="CNY/share",
        max_age_days=550,
        period_types=("ttm",),
        optional=True,
    ),
    MetricRequirement(
        metric_code="net_profit_ttm",
        unit="CNY",
        max_age_days=550,
        period_types=("ttm",),
        optional=True,
    ),
    MetricRequirement(
        metric_code="roe_ttm",
        unit="%",
        max_age_days=550,
        period_types=("ttm",),
        optional=True,
    ),
    MetricRequirement(
        metric_code="eps_deduct_basic",
        unit="CNY/share",
        optional=True,
    ),
    MetricRequirement(
        metric_code="eps_basic",
        unit="CNY/share",
        optional=True,
    ),
) + tuple(
    MetricRequirement(
        metric_code=f"valuation.{market.lower()}.{metric}",
        unit=unit,
        max_age_days=31,
        period_types=("point_in_time",),
        optional=True,
    )
    for market in ("A", "H", "US", "CN")
    for metric, unit in (
        ("pe_ttm", "x"),
        ("pb_mrq", "x"),
        ("pb_percentile", "%"),
    )
)

FORECAST_METRIC_REQUIREMENTS = (
    *(
        MetricRequirement(
            metric_code=f"consensus.eps_forecast_{index}",
            unit="CNY/share",
            max_age_days=550,
            period_types=("annual",),
            optional=True,
        )
        for index in range(1, 4)
    ),
    MetricRequirement(
        metric_code="consensus.eps_growth_next_fy",
        unit="%",
        max_age_days=550,
        period_types=("annual",),
        optional=True,
    ),
    MetricRequirement(
        metric_code="consensus.eps_cagr_3y",
        unit="%",
        max_age_days=550,
        period_types=("annual",),
        optional=True,
    ),
)

BUSINESS_METRIC_REQUIREMENTS = (
    MetricRequirement(
        metric_code="company.profile",
        unit="text",
        max_age_days=BUSINESS_EVIDENCE_MAX_AGE_DAYS,
        period_types=("point_in_time",),
        optional=True,
    ),
    MetricRequirement(
        metric_code="business.main_business",
        unit="text",
        max_age_days=BUSINESS_EVIDENCE_MAX_AGE_DAYS,
        period_types=("point_in_time",),
        optional=True,
    ),
    MetricRequirement(
        metric_code="business.competitive_advantage",
        unit="text",
        max_age_days=BUSINESS_EVIDENCE_MAX_AGE_DAYS,
        period_types=("point_in_time",),
        optional=True,
    ),
    MetricRequirement(
        metric_code="business.segment_mix",
        unit="text",
        max_age_days=BUSINESS_EVIDENCE_MAX_AGE_DAYS,
        period_types=("ytd", "annual"),
        optional=True,
    ),
    MetricRequirement(
        metric_code="business.industry_background",
        unit="text",
        max_age_days=BUSINESS_EVIDENCE_MAX_AGE_DAYS,
        period_types=("point_in_time",),
        optional=True,
    ),
    MetricRequirement(
        metric_code="company.business_scope",
        unit="text",
        max_age_days=BUSINESS_EVIDENCE_MAX_AGE_DAYS,
        period_types=("point_in_time",),
        optional=True,
    ),
    MetricRequirement(
        metric_code="company.industry",
        unit="text",
        max_age_days=BUSINESS_EVIDENCE_MAX_AGE_DAYS,
        period_types=("point_in_time",),
        optional=True,
    ),
)
REQUIRED_BUSINESS_METRIC_CODES = {
    "company.profile",
    "business.main_business",
    "business.competitive_advantage",
}

AH_PREMIUM_REQUIREMENTS = (
    MetricRequirement(
        metric_code="ah.premium_current_pct",
        unit="%",
        max_age_days=31,
        period_types=("point_in_time",),
        optional=True,
    ),
    MetricRequirement(
        metric_code="ah.premium_median_pct",
        unit="%",
        max_age_days=31,
        period_types=("point_in_time",),
        optional=True,
    ),
    MetricRequirement(
        metric_code="ah.premium_p25_pct",
        unit="%",
        max_age_days=31,
        period_types=("point_in_time",),
        optional=True,
    ),
    MetricRequirement(
        metric_code="ah.premium_p75_pct",
        unit="%",
        max_age_days=31,
        period_types=("point_in_time",),
        optional=True,
    ),
    MetricRequirement(
        metric_code="ah.premium_percentile",
        unit="%",
        max_age_days=31,
        period_types=("point_in_time",),
        optional=True,
    ),
    MetricRequirement(
        metric_code="ah.premium_sample_size",
        unit="count",
        max_age_days=31,
        period_types=("point_in_time",),
        optional=True,
    ),
    MetricRequirement(
        metric_code="ah.premium_index",
        unit="index",
        max_age_days=31,
        period_types=("point_in_time",),
        optional=True,
    ),
    MetricRequirement(
        metric_code="ah.free_float_ratio_a",
        unit="%",
        max_age_days=31,
        period_types=("point_in_time",),
        optional=True,
    ),
    MetricRequirement(
        metric_code="ah.h_share_ratio",
        unit="%",
        max_age_days=31,
        period_types=("point_in_time",),
        optional=True,
    ),
)

BANK_METRIC_REQUIREMENTS = tuple(
    MetricRequirement(
        metric_code=metric_code,
        unit=unit,
        max_age_days=550,
        period_types=("annual", "ytd"),
        optional=True,
    )
    for metric_code, unit in (
        ("roa", "%"),
        ("capital_adequacy_ratio", "%"),
        ("core_tier_1_capital_ratio", "%"),
        ("npl_ratio", "%"),
        ("provision_coverage_ratio", "%"),
        ("loan_provision_ratio", "%"),
        ("special_mention_ratio", "%"),
        ("overdue_loan_ratio", "%"),
        ("credit_cost", "%"),
        ("net_interest_margin", "%"),
        ("net_interest_spread", "%"),
        ("rorwa", "%"),
        ("loan_to_deposit_ratio", "%"),
        ("deposit_cost", "%"),
        ("demand_deposit_ratio", "%"),
        ("total_assets", "CNY"),
        ("total_liabilities", "CNY"),
        ("total_deposits", "CNY"),
        ("gross_loans", "CNY"),
        ("loan_advances", "CNY"),
        ("non_performing_loans", "CNY"),
        ("overdue_loans", "CNY"),
        ("liquidity_coverage_ratio", "%"),
        ("net_stable_funding_ratio", "%"),
        ("capital_leverage_ratio", "%"),
        ("risk_weighted_assets", "CNY"),
        ("retail_customer_count", "customers"),
        ("retail_aum", "CNY"),
        ("msci_esg_rating_level", "rating"),
        ("cost_income_ratio", "%"),
        ("fee_commission_income_ratio", "%"),
        ("non_interest_income_ratio", "%"),
    )
)

INSURANCE_METRIC_REQUIREMENTS = tuple(
    MetricRequirement(
        metric_code=metric_code,
        unit=unit,
        max_age_days=550,
        period_types=("annual", "ytd"),
        optional=True,
    )
    for metric_code, unit in (
        ("solvency_adequacy_ratio", "%"),
        ("total_investment_yield", "%"),
        ("net_investment_yield", "%"),
        ("earned_premium", "CNY"),
        ("surrender_rate_life", "%"),
        ("new_business_value", "CNY"),
        ("new_business_margin", "%"),
        ("normalized_roe_3y", "%"),
    )
)

PATH_REQUIREMENTS: dict[str, tuple[MetricRequirement, ...]] = {
    "financial": (
        QUOTE_REQUIREMENT,
        MetricRequirement(
            metric_code="revenue",
            unit="CNY",
            min_sources=2,
            allow_single_source=False,
        ),
        MetricRequirement(
            metric_code="net_profit_parent",
            unit="CNY",
            min_sources=2,
            allow_single_source=False,
        ),
        MetricRequirement(
            metric_code="roe_weighted",
            unit="%",
        ),
        MetricRequirement(
            metric_code="book_value_per_share",
            unit="CNY/share",
        ),
        MetricRequirement(
            metric_code="equity_parent",
            unit="CNY",
            optional=True,
        ),
        MetricRequirement(
            metric_code="operating_cash_flow_ttm",
            unit="CNY",
            optional=True,
            period_types=("ttm",),
        ),
        *BANK_METRIC_REQUIREMENTS,
        *INSURANCE_METRIC_REQUIREMENTS,
        *CARD_METRIC_REQUIREMENTS,
    ),
    "stable": (
        QUOTE_REQUIREMENT,
        MetricRequirement("revenue", "CNY", min_sources=2, allow_single_source=False),
        MetricRequirement(
            "net_profit_parent",
            "CNY",
            min_sources=2,
            allow_single_source=False,
        ),
        MetricRequirement("operating_cash_flow", "CNY"),
        MetricRequirement("total_assets", "CNY"),
        MetricRequirement("total_liabilities", "CNY"),
        MetricRequirement("roe_weighted", "%"),
        MetricRequirement("eps_basic", "CNY/share"),
        MetricRequirement("book_value_per_share", "CNY/share"),
        MetricRequirement("equity_parent", "CNY", optional=True),
        MetricRequirement(
            "revenue_ttm",
            "CNY",
            optional=True,
            period_types=("ttm",),
        ),
        MetricRequirement(
            "operating_cash_flow_ttm",
            "CNY",
            optional=True,
            period_types=("ttm",),
        ),
        *CARD_METRIC_REQUIREMENTS,
        *FORECAST_METRIC_REQUIREMENTS,
    ),
    "cyclical": (
        QUOTE_REQUIREMENT,
        MetricRequirement("revenue", "CNY", min_sources=2, allow_single_source=False),
        MetricRequirement(
            "net_profit_parent",
            "CNY",
            min_sources=2,
            allow_single_source=False,
        ),
        MetricRequirement("total_assets", "CNY"),
        MetricRequirement("total_liabilities", "CNY"),
        MetricRequirement("book_value_per_share", "CNY/share"),
        MetricRequirement("equity_parent", "CNY", optional=True),
        MetricRequirement(
            "revenue_ttm",
            "CNY",
            optional=True,
            period_types=("ttm",),
        ),
        MetricRequirement(
            "operating_cash_flow_ttm",
            "CNY",
            optional=True,
            period_types=("ttm",),
        ),
        MetricRequirement(
            "normalized_roe_3y",
            "%",
            max_age_days=550,
            period_types=("annual",),
            optional=True,
        ),
        MetricRequirement(
            "normalized_eps_cycle",
            "CNY/share",
            max_age_days=550,
            period_types=("annual",),
            optional=True,
        ),
        MetricRequirement(
            "roa",
            "%",
            max_age_days=550,
            period_types=("annual", "ytd", "ttm"),
            optional=True,
        ),
        MetricRequirement(
            "fee_commission_income_ratio",
            "%",
            max_age_days=550,
            period_types=("annual", "ytd"),
            optional=True,
        ),
        MetricRequirement(
            "non_interest_income_ratio",
            "%",
            max_age_days=550,
            period_types=("annual", "ytd"),
            optional=True,
        ),
        *CARD_METRIC_REQUIREMENTS,
        *FORECAST_METRIC_REQUIREMENTS,
    ),
    "etf": (
        MetricRequirement("quote.price", "", source_kind="quote", max_age_days=7),
        MetricRequirement(
            "valuation.pb_mrq",
            "x",
            max_age_days=10,
            period_types=("point_in_time",),
        ),
        *CARD_METRIC_REQUIREMENTS,
    ),
}


def classify_path(instrument: object) -> str:
    return classify_asset_path(
        asset_type=str(getattr(instrument, "asset_type", "") or ""),
        configured_path=str(getattr(instrument, "path", "") or ""),
        industry=str(getattr(instrument, "industry", "") or ""),
        name=str(getattr(instrument, "name", "") or ""),
    )


def requirements_for(path: str) -> tuple[MetricRequirement, ...]:
    try:
        requirements = PATH_REQUIREMENTS[path]
    except KeyError as exc:
        raise ValueError(f"unsupported valuation path: {path}") from exc
    unique: dict[str, MetricRequirement] = {}
    for requirement in requirements:
        unique.setdefault(requirement.metric_code, requirement)
    if path != "etf":
        for requirement in BUSINESS_METRIC_REQUIREMENTS:
            unique.setdefault(requirement.metric_code, requirement)
    return tuple(unique.values())


def missing_business_metrics(packet: dict[str, object]) -> list[str]:
    facts = packet.get("facts")
    as_of_value = packet.get("as_of")
    try:
        as_of = date.fromisoformat(str(as_of_value))
    except ValueError:
        as_of = date.today()
    available = set()
    if isinstance(facts, list):
        for fact in facts:
            if not isinstance(fact, dict):
                continue
            try:
                period_end = date.fromisoformat(str(fact.get("period_end")))
            except ValueError:
                continue
            if (as_of - period_end).days <= BUSINESS_EVIDENCE_MAX_AGE_DAYS:
                available.add(str(fact.get("metric_code") or ""))
    return sorted(REQUIRED_BUSINESS_METRIC_CODES - available)
