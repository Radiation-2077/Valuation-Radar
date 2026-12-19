from __future__ import annotations

BROKER_KEYWORDS = ("证券", "券商", "资本市场")
BANK_KEYWORDS = ("银行",)
INSURANCE_KEYWORDS = (
    "保险",
    "人寿",
    "产险",
    "财险",
)
INSURANCE_EXACT_NAMES = (
    "中国平安",
    "中国太保",
    "中国人保",
    "中国财险",
)
GENERIC_FINANCIAL_KEYWORDS = ("金融服务",)
CYCLICAL_KEYWORDS = (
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


def classify_asset_path(
    *,
    asset_type: str,
    configured_path: str,
    industry: str,
    name: str,
) -> str:
    if asset_type.lower() == "etf":
        return "etf"
    descriptor = f"{industry} {name}"
    if any(keyword in descriptor for keyword in BROKER_KEYWORDS):
        return "financial"
    if any(
        keyword in descriptor
        for keyword in (
            *BANK_KEYWORDS,
            *INSURANCE_KEYWORDS,
            *GENERIC_FINANCIAL_KEYWORDS,
        )
    ):
        return "financial"
    if name.strip() in INSURANCE_EXACT_NAMES:
        return "financial"
    industry_text = industry.strip()
    if industry_text and any(
        keyword in industry_text
        for keyword in CYCLICAL_KEYWORDS
    ):
        return "cyclical"
    if industry_text:
        return "stable"
    if configured_path in {"financial", "stable", "cyclical", "etf"}:
        return configured_path
    return "stable"


def classify_asset_profile(
    *,
    path: str,
    industry: str,
    name: str,
) -> str:
    descriptor = f"{industry} {name}"
    if any(keyword in descriptor for keyword in BANK_KEYWORDS):
        return "bank"
    if any(keyword in descriptor for keyword in BROKER_KEYWORDS):
        return "broker"
    if (
        any(keyword in descriptor for keyword in INSURANCE_KEYWORDS)
        or name.strip() in INSURANCE_EXACT_NAMES
    ):
        return "insurance"
    if path == "cyclical":
        return "cyclical"
    if path == "financial":
        return "financial"
    return "stable"
