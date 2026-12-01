from __future__ import annotations

import httpx

from app.data.collectors.eastmoney import EastmoneyJsonCollector, EastmoneyReportBatch
from app.data.policies import RetryPolicy, SnapshotLimits

VALUATION_HISTORY_REPORT = "RPT_VALUEANALYSIS_DET"


class EastmoneyValuationHistoryAdapter:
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

    def fetch(self, security_code: str, page_size: int = 20) -> EastmoneyReportBatch:
        return self.collector.fetch_report(
            report_name=VALUATION_HISTORY_REPORT,
            security_code=security_code,
            sort_column="TRADE_DATE",
            adapter_id="eastmoney.valuation_history",
            page_size=page_size,
            required_fields=("TRADE_DATE",),
        )

