from datetime import date
from types import SimpleNamespace

import pytest

from app.data.hk_fundamentals import (
    _business_drafts,
    _financial_drafts,
    _income_drafts,
)


def test_hk_financial_rows_are_normalized_to_cny_facts() -> None:
    drafts = _financial_drafts(
        [
            {
                "REPORT_DATE": "2026-09-30 00:00:00",
                "OPERATE_INCOME": 608_579_000_000,
                "HOLDER_PROFIT": 177_727_000_000,
                "NETCASH_OPERATE": 156_713_000_000,
                "TOTAL_ASSETS": 2_346_717_000_000,
                "TOTAL_LIABILITIES": 1_048_773_000_000,
                "TOTAL_PARENT_EQUITY": 1_211_581_000_000,
                "BASIC_EPS": 19.697,
                "BPS": 133.279,
                "ROE_AVG": 15.025,
                "ROA": 8.105,
                "DPS_HKD": 5.3,
            }
        ],
        instrument_id=10,
        source_snapshot_id=22,
        source_attempt_id=33,
        fallback_available_at=date(2026, 12, 7),
        hkd_cny=0.9,
    )

    by_code = {draft.metric_code: draft for draft in drafts}
    assert by_code["revenue"].numeric_value == 608_579_000_000
    assert by_code["net_profit_parent"].numeric_value == 177_727_000_000
    assert by_code["operating_cash_flow"].numeric_value == 156_713_000_000
    assert by_code["book_value_per_share"].numeric_value == 133.279
    assert by_code["dividend.cash_per_share_pretax"].numeric_value == pytest.approx(
        4.77
    )
    assert by_code["revenue"].currency == "CNY"
    assert by_code["revenue"].metadata["market"] == "H"
    assert by_code["revenue"].source_snapshot_id == 22


def test_hk_business_rows_provide_required_company_facts() -> None:
    attempt = SimpleNamespace(id=44, snapshot_id=55)
    drafts = _business_drafts(
        profile_rows=[
            {
                "ORG_PROFILE": "公司提供互联网平台、游戏、广告与金融科技服务。",
                "BELONG_INDUSTRY": "软件服务",
            }
        ],
        review_rows=[
            {
                "BUSINESS_REVIEW": "核心业务保持增长，云服务和广告收入提升。",
            }
        ],
        outlook_rows=[
            {
                "FUTURE_EXPECT": "持续投入人工智能和全球化业务。",
            }
        ],
        instrument_id=10,
        profile_attempt=attempt,
        review_attempt=attempt,
        outlook_attempt=attempt,
        as_of=date(2026, 12, 7),
    )

    by_code = {draft.metric_code: draft for draft in drafts}
    assert by_code["company.profile"].text_value.startswith("公司提供")
    assert "BUSINESS_REVIEW" in by_code["business.main_business"].source_locator
    assert "FUTURE_EXPECT" in (
        by_code["business.competitive_advantage"].source_locator
    )


def test_hk_income_rows_provide_financial_crosscheck_sources() -> None:
    drafts = _income_drafts(
        [
            {
                "REPORT_DATE": "2026-09-30 00:00:00",
                "STD_ITEM_CODE": "004001999",
                "ITEM_NAME": "营运收入",
                "AMOUNT": 608_579_000_000,
            },
            {
                "REPORT_DATE": "2026-09-30 00:00:00",
                "STD_ITEM_CODE": "004025002",
                "ITEM_NAME": "股东应占溢利",
                "AMOUNT": 177_727_000_000,
            },
            {
                "REPORT_DATE": "2026-09-30 00:00:00",
                "STD_ITEM_CODE": "004027002",
                "ITEM_NAME": "每股基本盈利",
                "AMOUNT": 19.697,
            },
        ],
        instrument_id=10,
        source_snapshot_id=66,
        source_attempt_id=77,
        fallback_available_at=date(2026, 12, 7),
    )

    by_code = {draft.metric_code: draft for draft in drafts}
    assert by_code["revenue"].numeric_value == 608_579_000_000
    assert by_code["net_profit_parent"].numeric_value == 177_727_000_000
    assert by_code["eps_basic"].adapter_id == "eastmoney.hk_financials.income"
