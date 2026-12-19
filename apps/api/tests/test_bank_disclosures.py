from __future__ import annotations

import json
from datetime import date

import httpx
import pytest

from app.data.collectors.bank_disclosures import (
    ANNOUNCEMENT_URL,
    BankDisclosureReport,
    EastmoneyBankDisclosureAdapter,
)
from app.data.normalizers.bank_disclosures import (
    normalize_bank_disclosure_reports,
)
from app.data.policies import RetryPolicy, SnapshotLimits

LIMITS = SnapshotLimits(
    max_response_bytes=3_500_000,
    max_decompressed_bytes=3_500_000,
    max_total_run_snapshot_bytes=8_388_608,
    snapshot_snippet_bytes=8192,
    snapshot_retention_days=365,
)
RETRY = RetryPolicy(max_attempts=1, backoff_seconds=(0,))

QUARTER_TEXT = """
截至报告期末，本集团关注贷款率1.59%，逾期贷款率1.32%。
2026年1-9月，本集团信用成本（年化）0.72%。
本集团客户存款中，活期存款占比48.76%。
本集团2026年第三季度末流动性覆盖率时点值为201.23%。
杠杆率8.23%。
本公司零售客户数2.36亿户，管理零售客户总资产（AUM）余额187,079.31亿元。
"""

INTERIM_TEXT = """
归属于本行股东的净利润 76,445 74,930 2.02
风险加权资产（高级法下考虑资本底线要求） 7,928,939 7,540,202 5.16
平均余额 利息支出 成本率%
合计 9,871,075 47,387 0.97 9,202,500 107,869 1.17
本集团2026年第二季度净稳定资金比例季末时点值为141.95%。
"""

INTERIM_WITHOUT_NSFR_TEXT = """
归属于本行股东的净利润 76,445 74,930 2.02
风险加权资产（高级法下考虑资本底线要求） 7,928,939 7,540,202 5.16
"""

ANNUAL_SUMMARY_TEXT = """
本公司连续两年获评明晟ESG评级最高等级“AAA”级。
"""


def test_bank_disclosure_normalizer_extracts_reported_bank_metrics() -> None:
    reports = [
        _report("quarter", date(2026, 9, 30), QUARTER_TEXT),
        _report("interim", date(2026, 6, 30), INTERIM_TEXT),
        _report("annual_summary", date(2025, 12, 31), ANNUAL_SUMMARY_TEXT),
    ]
    drafts = normalize_bank_disclosure_reports(
        reports,
        instrument_id=2,
        snapshot_attempt_by_kind={
            "quarter": (11, 21),
            "interim": (12, 22),
            "annual_summary": (13, 23),
        },
    )
    values = {draft.metric_code: draft for draft in drafts}

    assert values["special_mention_ratio"].numeric_value == 1.59
    assert values["overdue_loan_ratio"].numeric_value == 1.32
    assert values["credit_cost"].numeric_value == 0.72
    assert values["demand_deposit_ratio"].numeric_value == 48.76
    assert values["liquidity_coverage_ratio"].numeric_value == 201.23
    assert values["capital_leverage_ratio"].numeric_value == 8.23
    assert values["deposit_cost"].numeric_value == 0.97
    assert values["net_stable_funding_ratio"].numeric_value == 141.95
    assert values["risk_weighted_assets"].numeric_value == 7_928_939_000_000
    assert values["rorwa"].numeric_value == pytest.approx(
        152_890_000_000 / 7_734_570_500_000 * 100
    )
    assert values["retail_customer_count"].numeric_value == 236_000_000
    assert values["retail_aum"].numeric_value == 18_707_931_000_000
    assert values["msci_esg_rating_level"].numeric_value == 3
    assert values["rorwa"].basis == "derived"
    assert all(draft.source_snapshot_id > 0 for draft in drafts)


def test_bank_disclosure_interim_without_nsfr_still_extracts_risk_assets() -> None:
    reports = [
        _report("interim", date(2026, 6, 30), INTERIM_WITHOUT_NSFR_TEXT),
    ]
    drafts = normalize_bank_disclosure_reports(
        reports,
        instrument_id=2,
        snapshot_attempt_by_kind={"interim": (12, 22)},
    )
    values = {draft.metric_code: draft for draft in drafts}

    assert values["risk_weighted_assets"].numeric_value == 7_928_939_000_000
    assert values["rorwa"].numeric_value == pytest.approx(
        152_890_000_000 / 7_734_570_500_000 * 100
    )
    assert "net_stable_funding_ratio" not in values


def test_bank_disclosure_adapter_selects_latest_reports_and_pdf_text() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url).startswith(ANNOUNCEMENT_URL):
            payload = {
                "data": {
                    "list": [
                        _announcement(
                            "招商银行2026年第三季度报告",
                            "Q3",
                            "2026-10-31",
                        ),
                        _announcement(
                            "招商银行2026年半年度报告",
                            "H1",
                            "2026-08-29",
                        ),
                        _announcement(
                            "招商银行2026年半年度报告摘要",
                            "H1S",
                            "2026-08-29",
                        ),
                        _announcement(
                            "招商银行2025年度报告摘要",
                            "AS",
                            "2026-03-28",
                        ),
                    ]
                },
            }
            return _json_response(payload)
        return httpx.Response(
            200,
            content=b"%PDF-1.7",
            headers={"content-type": "application/pdf"},
        )

    adapter = EastmoneyBankDisclosureAdapter(
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        limits=LIMITS,
        retry_policy=RETRY,
        extract_pdf_text=lambda _body: (
            QUARTER_TEXT * 10 + INTERIM_TEXT * 10 + ANNUAL_SUMMARY_TEXT * 10
        ),
    )

    result = adapter.fetch("600036")

    assert [report.kind for report in result.reports] == [
        "quarter",
        "interim",
        "annual_summary",
    ]
    assert all(report.pdf_capture.validation_passed for report in result.reports)
    assert result.reports[0].period_end == date(2026, 9, 30)
    assert result.reports[1].title.endswith("半年度报告")


def _report(kind: str, period_end: date, text: str) -> BankDisclosureReport:
    return BankDisclosureReport(
        kind=kind,
        year=period_end.year,
        title=f"{kind} report",
        article_code=f"AN-{kind}",
        notice_date=date(period_end.year, period_end.month, period_end.day),
        period_end=period_end,
        pdf_url=f"https://pdf.example/{kind}.pdf",
        text=text,
        captures=(),
    )


def _announcement(title: str, article_code: str, notice_date: str) -> dict[str, str]:
    return {
        "title": title,
        "art_code": article_code,
        "notice_date": f"{notice_date} 00:00:00",
    }


def _json_response(payload: object) -> httpx.Response:
    return httpx.Response(
        200,
        content=json.dumps(payload, ensure_ascii=False).encode(),
        headers={"content-type": "application/json; charset=utf-8"},
    )
