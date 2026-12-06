from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from app.data.collectors.bank_disclosures import BankDisclosureReport
from app.data.facts import FactDraft

BANK_DISCLOSURE_PARSER_VERSION = "eastmoney.bank_disclosures.1.0.0"


@dataclass(frozen=True)
class ParsedMetric:
    metric_code: str
    value: float
    unit: str
    currency: str = "CNY"
    basis: str = "reported"
    metadata: dict[str, Any] | None = None


def normalize_bank_disclosure_reports(
    reports: list[BankDisclosureReport],
    *,
    instrument_id: int,
    snapshot_attempt_by_kind: dict[str, tuple[int, int]],
) -> list[FactDraft]:
    drafts: list[FactDraft] = []
    for report in reports:
        reference = snapshot_attempt_by_kind.get(report.kind)
        if reference is None:
            continue
        snapshot_id, attempt_id = reference
        metrics = _parse_report(report)
        for metric in metrics:
            drafts.append(
                _draft(
                    metric=metric,
                    report=report,
                    instrument_id=instrument_id,
                    snapshot_id=snapshot_id,
                    attempt_id=attempt_id,
                )
            )
    return drafts


def _parse_report(report: BankDisclosureReport) -> list[ParsedMetric]:
    if report.kind == "quarter":
        return _parse_quarter(report)
    if report.kind == "interim":
        return _parse_interim(report)
    if report.kind == "annual_summary":
        return _parse_annual_summary(report)
    return []


def _parse_quarter(report: BankDisclosureReport) -> list[ParsedMetric]:
    text = _compact(report.text)
    metrics: list[ParsedMetric] = []
    for metric_code, pattern, unit in (
        (
            "special_mention_ratio",
            r"关注贷款率(\d+(?:\.\d+)?)%",
            "%",
        ),
        (
            "overdue_loan_ratio",
            r"逾期贷款率(\d+(?:\.\d+)?)%",
            "%",
        ),
        (
            "credit_cost",
            r"信用成本[（(]年化[）)](\d+(?:\.\d+)?)%",
            "%",
        ),
        (
            "demand_deposit_ratio",
            r"活期存款占比(\d+(?:\.\d+)?)%",
            "%",
        ),
        (
            "liquidity_coverage_ratio",
            r"流动性覆盖率时点值为(\d+(?:\.\d+)?)%",
            "%",
        ),
        (
            "capital_leverage_ratio",
            r"杠杆率(\d+(?:\.\d+)?)%",
            "%",
        ),
    ):
        value = _match_number(text, pattern)
        if value is not None:
            metrics.append(
                ParsedMetric(
                    metric_code=metric_code,
                    value=value,
                    unit=unit,
                    metadata={"pattern": pattern},
                )
            )

    retail_customers = _match_number(
        text,
        r"零售客户数(\d+(?:\.\d+)?)亿户",
    )
    if retail_customers is not None:
        metrics.append(
            ParsedMetric(
                metric_code="retail_customer_count",
                value=retail_customers * 100_000_000,
                unit="customers",
                metadata={"published_value": retail_customers, "scale": "亿户"},
            )
        )

    retail_aum = _match_number(
        text,
        r"管理零售客户总资产[（(]AUM[）)]余额([\d,]+(?:\.\d+)?)亿元",
    )
    if retail_aum is not None:
        metrics.append(
            ParsedMetric(
                metric_code="retail_aum",
                value=retail_aum * 100_000_000,
                unit="CNY",
                metadata={"published_value": retail_aum, "scale": "亿元"},
            )
        )
    return metrics


def _parse_interim(report: BankDisclosureReport) -> list[ParsedMetric]:
    text = _compact(report.text)
    metrics: list[ParsedMetric] = []
    deposit_cost = _deposit_cost(text)
    if deposit_cost is not None:
        metrics.append(
            ParsedMetric(
                metric_code="deposit_cost",
                value=deposit_cost,
                unit="%",
                metadata={"table": "customer_deposit_average_cost"},
            )
        )
    nsfr = _match_number(
        text,
        r"净稳定资金比例季末时点值为(\d+(?:\.\d+)?)%",
    )
    if nsfr is not None:
        metrics.append(
            ParsedMetric(
                metric_code="net_stable_funding_ratio",
                value=nsfr,
                unit="%",
            )
        )

        risk_assets = _risk_weighted_assets(text)
    if risk_assets is not None:
        current, prior = risk_assets
        metrics.append(
            ParsedMetric(
                metric_code="risk_weighted_assets",
                value=current,
                unit="CNY",
                metadata={"prior_period_value": prior},
            )
        )
        net_profit = _match_number(
            text,
            (
                r"归属于本行股东的净利润"
                r"(\d{1,3}(?:,\d{3})+)"
            ),
        )
        if net_profit is not None and current + prior > 0:
            metrics.append(
                ParsedMetric(
                    metric_code="rorwa",
                    value=(
                        net_profit
                        * 1_000_000
                        * 2
                        / ((current + prior) / 2)
                        * 100
                    ),
                    unit="%",
                    basis="derived",
                    metadata={
                        "formula": (
                            "annualized_parent_net_profit / "
                            "average_risk_weighted_assets"
                        ),
                        "parent_net_profit_half_year": net_profit * 1_000_000,
                        "risk_weighted_assets": current,
                        "prior_risk_weighted_assets": prior,
                    },
                )
            )
    return metrics


def _parse_annual_summary(report: BankDisclosureReport) -> list[ParsedMetric]:
    text = _compact(report.text)
    match = re.search(r"明晟ESG评级[^。；]{0,30}?(AAA|AA|A)", text)
    if match is None:
        return []
    level = {"AAA": 3.0, "AA": 2.0, "A": 1.0}[match.group(1)]
    return [
        ParsedMetric(
            metric_code="msci_esg_rating_level",
            value=level,
            unit="rating",
            currency="N/A",
            basis="derived",
            metadata={
                "rating": match.group(1),
                "mapping": {"A": 1, "AA": 2, "AAA": 3},
            },
        )
    ]


def _deposit_cost(text: str) -> float | None:
    match = re.search(
        (
            r"合计(\d{1,3}(?:,\d{3})+)"
            r"(\d{1,3}(?:,\d{3})+)"
            r"(\d+\.\d{2})"
        ),
        text,
    )
    return float(match.group(3)) if match is not None else None


def _risk_weighted_assets(text: str) -> tuple[float, float] | None:
    match = re.search(
        (
            r"风险加权资产[（(]高级法下考虑资本底线要求[）)]"
            r"(\d{1,3}(?:,\d{3})+)"
            r"(\d{1,3}(?:,\d{3})+)"
        ),
        text,
    )
    if match is None:
        return None
    return (
        float(match.group(1).replace(",", "")) * 1_000_000,
        float(match.group(2).replace(",", "")) * 1_000_000,
    )
    return None


def _draft(
    *,
    metric: ParsedMetric,
    report: BankDisclosureReport,
    instrument_id: int,
    snapshot_id: int,
    attempt_id: int,
) -> FactDraft:
    metadata = {
        "title": report.title,
        "article_code": report.article_code,
        "pdf_url": report.pdf_url,
        "report_kind": report.kind,
        **(metric.metadata or {}),
    }
    return FactDraft(
        instrument_id=instrument_id,
        provider="eastmoney",
        adapter_id=f"eastmoney.bank_disclosures.{report.kind}",
        metric_code=metric.metric_code,
        period_start=date(report.period_end.year, 1, 1),
        period_end=report.period_end,
        period_type=(
            "annual"
            if report.kind == "annual_summary"
            else "ytd"
        ),
        frequency="annual" if report.kind == "annual_summary" else "quarterly",
        basis=metric.basis,
        currency=metric.currency,
        unit=metric.unit,
        numeric_value=metric.value,
        text_value=None,
        observed_at=report.period_end,
        available_at=report.notice_date,
        available_at_basis="notice_date",
        backtest_eligible=True,
        source_snapshot_id=snapshot_id,
        source_attempt_id=attempt_id,
        source_locator=f"text.{metric.metric_code}",
        parser_version=BANK_DISCLOSURE_PARSER_VERSION,
        quality_status="single_source",
        metadata=metadata,
    )


def _compact(value: str) -> str:
    return re.sub(r"\s+", "", value)


def _match_number(text: str, pattern: str) -> float | None:
    match = re.search(pattern, text)
    if match is None:
        return None
    return float(match.group(1).replace(",", ""))
