from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FinancialMetricPolicy:
    metric_code: str
    primary_adapters: tuple[str, ...]
    crosscheck_adapters: tuple[str, ...]
    max_relative_diff_pct: float
    conflict_action: str = "block"


FINANCIAL_METRIC_POLICIES = {
    policy.metric_code: policy
    for policy in (
        FinancialMetricPolicy(
            metric_code="revenue",
            primary_adapters=("eastmoney.financials.indicators",),
            crosscheck_adapters=("eastmoney.financials.income",),
            max_relative_diff_pct=0.5,
        ),
        FinancialMetricPolicy(
            metric_code="net_profit_parent",
            primary_adapters=("eastmoney.financials.indicators",),
            crosscheck_adapters=("eastmoney.financials.income",),
            max_relative_diff_pct=0.5,
        ),
    )
}

FINANCIAL_CROSSCHECK_TOLERANCE_PCT = {
    code: policy.max_relative_diff_pct
    for code, policy in FINANCIAL_METRIC_POLICIES.items()
}

