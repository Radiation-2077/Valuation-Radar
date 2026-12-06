from __future__ import annotations

from dataclasses import dataclass

MACRO_MAX_AGE_DAYS = 10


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

AH_PREMIUM_REQUIREMENTS = (
    MetricRequirement(
        metric_code="ah.premium_current_pct",
        unit="%",
        max_age_days=31,
        period_types=("point_in_time",),
    ),
    MetricRequirement(
        metric_code="ah.premium_median_pct",
        unit="%",
        max_age_days=31,
        period_types=("point_in_time",),
    ),
    MetricRequirement(
        metric_code="ah.premium_p25_pct",
        unit="%",
        max_age_days=31,
        period_types=("point_in_time",),
    ),
    MetricRequirement(
        metric_code="ah.premium_p75_pct",
        unit="%",
        max_age_days=31,
        period_types=("point_in_time",),
    ),
    MetricRequirement(
        metric_code="ah.premium_percentile",
        unit="%",
        max_age_days=31,
        period_types=("point_in_time",),
    ),
    MetricRequirement(
        metric_code="ah.premium_sample_size",
        unit="count",
        max_age_days=31,
        period_types=("point_in_time",),
    ),
    MetricRequirement(
        metric_code="ah.premium_index",
        unit="index",
        max_age_days=31,
        period_types=("point_in_time",),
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
        *CARD_METRIC_REQUIREMENTS,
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
        *CARD_METRIC_REQUIREMENTS,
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
    asset_type = str(getattr(instrument, "asset_type", "") or "")
    if asset_type.lower() == "etf":
        return "etf"
    industry = str(getattr(instrument, "industry", "") or "")
    configured_path = str(getattr(instrument, "path", "") or "")
    financial_keywords = (
        "银行",
        "保险",
        "证券",
        "资本市场",
        "金融服务",
    )
    if any(keyword in industry for keyword in financial_keywords):
        return "financial"
    cyclical_keywords = (
        "煤炭",
        "石油",
        "化工",
        "钢铁",
        "有色",
        "金属",
        "建材",
        "水泥",
        "玻璃",
        "航运",
        "港口",
        "航空",
        "房地产",
        "养殖",
        "农产品",
        "造纸",
        "工程机械",
    )
    if any(keyword in industry for keyword in cyclical_keywords):
        return "cyclical"
    if configured_path in PATH_REQUIREMENTS:
        return configured_path
    return "stable"


def requirements_for(path: str) -> tuple[MetricRequirement, ...]:
    try:
        requirements = PATH_REQUIREMENTS[path]
    except KeyError as exc:
        raise ValueError(f"unsupported valuation path: {path}") from exc
    unique: dict[str, MetricRequirement] = {}
    for requirement in requirements:
        unique.setdefault(requirement.metric_code, requirement)
    return tuple(unique.values())
