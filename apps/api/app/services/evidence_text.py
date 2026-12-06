from __future__ import annotations

import re
from typing import Any

from sqlalchemy.orm import Session

from app.models import (
    FactObservation,
    Listing,
    MacroObservation,
    QuoteObservation,
)

INTERNAL_REF_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"(?:fact|macro|quote|attempt|snap|model|assumption|parameter):"
    r"[A-Za-z0-9_.@:/-]+"
)

METRIC_LABELS = {
    "revenue": "营业收入",
    "net_profit_parent": "归母净利润",
    "net_profit_deduct_parent": "扣非归母净利润",
    "operating_cash_flow": "经营现金流",
    "equity_parent": "归母净资产",
    "total_assets": "总资产",
    "total_liabilities": "总负债",
    "eps_basic": "基本每股收益",
    "eps_deduct_basic": "扣非每股收益",
    "book_value_per_share": "每股净资产",
    "roe_weighted": "加权 ROE",
    "roe_ttm": "TTM ROE",
    "roa": "总资产收益率",
    "capital_adequacy_ratio": "资本充足率",
    "core_tier_1_capital_ratio": "核心一级资本充足率",
    "npl_ratio": "不良贷款率",
    "provision_coverage_ratio": "拨备覆盖率",
    "loan_provision_ratio": "贷款拨备率",
    "special_mention_ratio": "关注类贷款占比",
    "overdue_loan_ratio": "逾期贷款率",
    "credit_cost": "信用成本",
    "net_interest_margin": "净息差",
    "solvency_adequacy_ratio": "综合偿付能力充足率",
    "total_investment_yield": "总投资收益率",
    "net_investment_yield": "净投资收益率",
    "earned_premium": "已赚保费",
    "surrender_rate_life": "寿险退保率",
    "new_business_value": "新业务价值",
    "new_business_margin": "新业务价值率",
    "normalized_roe_3y": "近三年正常化 ROE",
    "net_interest_spread": "净利差",
    "rorwa": "风险加权资产收益率",
    "loan_to_deposit_ratio": "贷存比",
    "deposit_cost": "存款成本率",
    "demand_deposit_ratio": "活期存款占比",
    "total_deposits": "存款总额",
    "gross_loans": "贷款总额",
    "loan_advances": "贷款及垫款",
    "non_performing_loans": "不良贷款余额",
    "overdue_loans": "逾期贷款余额",
    "liquidity_coverage_ratio": "流动性覆盖率",
    "net_stable_funding_ratio": "净稳定资金比例",
    "net_funding_ratio": "净稳定资金比例",
    "capital_leverage_ratio": "杠杆率",
    "risk_weighted_assets": "风险加权资产",
    "fee_commission_income_ratio": "手续费收入占比",
    "non_interest_income_ratio": "非息收入占比",
    "cost_income_ratio": "成本收入比",
    "retail_customer_count": "零售客户数",
    "retail_aum": "零售 AUM",
    "msci_esg_rating_level": "MSCI ESG 评级",
    "dividend.cash_per_share_ttm": "TTM 每股现金分红",
    "dividend.cash_total_ttm": "TTM 现金分红",
    "cash_flow.operating_ttm": "TTM 经营现金流",
    "valuation.a.pe_ttm": "A 股 PE（TTM）",
    "valuation.a.pb_mrq": "A 股 PB（MRQ）",
    "valuation.a.pb_percentile": "A 股 PB 历史分位",
    "valuation.h.pe_ttm": "H 股 PE（TTM）",
    "valuation.h.pb_mrq": "H 股 PB（MRQ）",
    "valuation.h.pb_percentile": "H 股 PB 历史分位",
    "macro.rf_cny": "中国 10 年期国债收益率",
    "macro.rf_usd": "美国 10 年期国债收益率",
    "macro.usd_cny": "美元兑人民币汇率",
    "macro.hkd_cny": "港元兑人民币汇率",
}

MACRO_LABELS = {
    "rf_cny": "中国 10 年期国债收益率",
    "rf_usd": "美国 10 年期国债收益率",
    "usd_cny": "美元兑人民币汇率",
    "hkd_cny": "港元兑人民币汇率",
}

SKIP_REFERENCE_KEYS = {
    "attempt_ids",
    "bundle_path",
    "evidence_refs",
    "fact_id",
    "fact_key",
    "input_refs",
    "metadata",
    "paths",
    "raw",
    "refs",
    "run_id",
    "selected_refs",
    "snapshot_id",
    "source_attempt_id",
    "source_snapshot_id",
    "valuation_run_id",
}


class EvidenceTextFormatter:
    def __init__(self, session: Session) -> None:
        self.session = session
        self._cache: dict[str, str | None] = {}

    def text(self, value: str) -> str:
        if not value:
            return value

        def replace(match: re.Match[str]) -> str:
            return self._description(match.group(0)) or ""

        result = INTERNAL_REF_PATTERN.sub(replace, value)
        result = result.replace("证据:", "依据：").replace("证据：", "依据：")
        result = re.sub(r"依据[:：]\s*[、,，；;]\s*", "依据：", result)
        result = re.sub(r"[（(]\s*依据[:：]?\s*[）)]", "", result)
        result = re.sub(r"([、,，；;])\s*([）)])", r"\2", result)
        result = re.sub(r"([（(])\s*[、,，；;]\s*", r"\1", result)
        result = re.sub(r"[（(]\s*[）)]", "", result)
        result = re.sub(r"依据[:：]\s*$", "", result)
        return re.sub(r"[ \t]{2,}", " ", result).strip()

    def payload(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.payload(item) for item in value]
        if isinstance(value, dict):
            return {
                key: (
                    item
                    if key in SKIP_REFERENCE_KEYS
                    else self.payload(item)
                )
                for key, item in value.items()
            }
        return value

    def _description(self, ref: str) -> str | None:
        if ref not in self._cache:
            self._cache[ref] = self._resolve(ref)
        return self._cache[ref]

    def _resolve(self, ref: str) -> str | None:
        if ref.startswith("fact:"):
            raw_id = ref.removeprefix("fact:")
            if not raw_id.isdigit():
                return None
            fact = self.session.get(FactObservation, int(raw_id))
            return self._fact_description(fact) if fact is not None else None
        if ref.startswith("macro:"):
            raw_id = ref.removeprefix("macro:")
            if not raw_id.isdigit():
                return None
            macro = self.session.get(MacroObservation, int(raw_id))
            return self._macro_description(macro) if macro is not None else None
        if ref.startswith("quote:"):
            parts = ref.split(":")
            if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
                return None
            quote = self.session.get(QuoteObservation, int(parts[2]))
            if quote is None or quote.listing_id != int(parts[1]):
                return None
            listing = self.session.get(Listing, quote.listing_id)
            market = str(listing.market) if listing is not None else ""
            currency = str(listing.currency) if listing is not None else ""
            prefix = f"{market} 股最新价" if market else "最新价"
            return f"{prefix} {_amount(quote.price, currency)}"
        return None

    def _fact_description(self, fact: FactObservation) -> str:
        label = METRIC_LABELS.get(
            str(fact.metric_code),
            _metric_fallback(str(fact.metric_code)),
        )
        value = _fact_value(fact)
        return f"{label} {value}" if value else label

    def _macro_description(self, macro: MacroObservation) -> str:
        label = MACRO_LABELS.get(str(macro.key), str(macro.key))
        value = _number_value(float(macro.value), str(macro.unit))
        return f"{label} {value}"


def _fact_value(fact: FactObservation) -> str:
    if fact.numeric_value is not None:
        if fact.metric_code == "msci_esg_rating_level":
            rating = {3.0: "AAA", 2.0: "AA", 1.0: "A"}.get(
                float(fact.numeric_value),
                f"{float(fact.numeric_value):.0f}",
            )
            return rating
        return _number_value(float(fact.numeric_value), str(fact.unit))
    return str(fact.text_value or "")


def _number_value(value: float, unit: str) -> str:
    if unit == "%":
        return f"{_trim_number(value)}%"
    if unit == "x":
        return f"{_trim_number(value)} 倍"
    if unit == "CNY/share":
        return f"{_trim_number(value)} 元/股"
    if unit == "customers":
        if value >= 100_000_000:
            return f"{_trim_number(value / 100_000_000)} 亿户"
        if value >= 10_000:
            return f"{_trim_number(value / 10_000)} 万户"
        return f"{_trim_number(value)} 户"
    if unit == "CNY":
        return _amount(value, "CNY")
    return _trim_number(value)


def _amount(value: float, currency: str) -> str:
    suffix = "元" if currency in {"CNY", ""} else currency
    if abs(value) >= 1_000_000_000_000:
        return f"{_trim_number(value / 1_000_000_000_000)} 万亿{suffix}"
    if abs(value) >= 100_000_000:
        return f"{_trim_number(value / 100_000_000)} 亿{suffix}"
    return f"{_trim_number(value)} {suffix}"


def _trim_number(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _metric_fallback(metric_code: str) -> str:
    parts = metric_code.split(".")
    label = " ".join(item.replace("_", " ") for item in parts if item)
    return label or "相关指标"
