from __future__ import annotations

import httpx

from app.data.collectors.eastmoney import EastmoneyJsonCollector, EastmoneyReportBatch
from app.data.policies import RetryPolicy, SnapshotLimits

DIVIDEND_REPORT = "RPT_SHAREBONUS_DET"


class EastmoneyDividendAdapter:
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

    def fetch(self, security_code: str) -> EastmoneyReportBatch:
        return self.collector.fetch_report(
            report_name=DIVIDEND_REPORT,
            security_code=security_code,
            sort_column="REPORT_DATE",
            adapter_id="eastmoney.dividends",
            required_fields=("REPORT_DATE", "NOTICE_DATE"),
        )

