from __future__ import annotations

from dataclasses import dataclass

import httpx

from app.data.collectors.eastmoney import EastmoneyJsonCollector, EastmoneyReportBatch
from app.data.policies import RetryPolicy, SnapshotLimits

INDICATORS_REPORT = "RPT_F10_FINANCE_MAINFINADATA"
INCOME_REPORT = "RPT_DMSK_FN_INCOME"
BALANCE_REPORT = "RPT_DMSK_FN_BALANCE"


@dataclass(frozen=True)
class FinancialReportSet:
    indicators: EastmoneyReportBatch
    income: EastmoneyReportBatch
    balance: EastmoneyReportBatch

    @property
    def reports(self) -> tuple[EastmoneyReportBatch, ...]:
        return (self.indicators, self.income, self.balance)


class EastmoneyFinancialAdapter:
    adapter_version = "1.0.0"

    def __init__(
        self,
        *,
        client: httpx.Client | None = None,
        limits: SnapshotLimits,
        retry_policy: RetryPolicy,
    ) -> None:
        self.collector = EastmoneyJsonCollector(
            client=client,
            limits=limits,
            retry_policy=retry_policy,
        )

    def fetch(self, security_code: str) -> FinancialReportSet:
        indicators = self.collector.fetch_report(
            report_name=INDICATORS_REPORT,
            security_code=security_code,
            sort_column="REPORT_DATE",
            adapter_id="eastmoney.financials.indicators",
            required_fields=("REPORT_DATE", "NOTICE_DATE"),
            page_size=20,
        )
        income = self.collector.fetch_report(
            report_name=INCOME_REPORT,
            security_code=security_code,
            sort_column="REPORT_DATE",
            adapter_id="eastmoney.financials.income",
            required_fields=("REPORT_DATE", "NOTICE_DATE"),
            page_size=20,
        )
        balance = self.collector.fetch_report(
            report_name=BALANCE_REPORT,
            security_code=security_code,
            sort_column="REPORT_DATE",
            adapter_id="eastmoney.financials.balance",
            required_fields=("REPORT_DATE", "NOTICE_DATE"),
            page_size=20,
        )
        return FinancialReportSet(
            indicators=indicators,
            income=income,
            balance=balance,
        )

