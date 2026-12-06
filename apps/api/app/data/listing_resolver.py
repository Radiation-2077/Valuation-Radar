from __future__ import annotations

from dataclasses import dataclass, replace

import httpx

SEARCH_URL = "https://searchapi.eastmoney.com/api/suggest/get"
COMPANY_URL = "https://emweb.securities.eastmoney.com/PC_HSF10/CompanySurvey/PageAjax"
SEARCH_TOKEN = "D43BF722C8E33BDC906FB84D85E326E8"
HEADERS = {"User-Agent": "Mozilla/5.0 ValuationRadar/0.1"}


class ListingResolutionError(ValueError):
    pass


@dataclass(frozen=True)
class ListingCandidate:
    name: str
    market: str
    code: str
    currency: str
    industry: str = ""
    quote_id: str = ""


def resolve_listing_by_name(
    name: str,
    asset_type: str,
    *,
    client: httpx.Client | None = None,
) -> list[ListingCandidate]:
    query = name.strip()
    if not query:
        raise ListingResolutionError("标的名称不能为空")
    owns_client = client is None
    resolved_client = client or httpx.Client(
        timeout=10,
        headers=HEADERS,
        follow_redirects=True,
    )
    try:
        response = resolved_client.get(
            SEARCH_URL,
            params={
                "input": query,
                "type": "14",
                "token": SEARCH_TOKEN,
                "count": "20",
            },
            headers=HEADERS,
        )
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        if owns_client:
            resolved_client.close()
        raise ListingResolutionError(
            f"无法按名称查询证券代码：{exc}"
        ) from exc

    table = payload.get("QuotationCodeTable")
    rows = table.get("Data") if isinstance(table, dict) else None
    if not isinstance(rows, list):
        raise ListingResolutionError("证券代码查询响应缺少结果列表")

    candidates: list[ListingCandidate] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        row_name = str(row.get("Name") or "").strip()
        code = str(row.get("Code") or "").strip().upper()
        classify = str(row.get("Classify") or "")
        if row_name != query or not code:
            continue
        if asset_type == "etf":
            if classify != "Fund":
                continue
            candidates.append(
                ListingCandidate(
                    name=row_name,
                    market="CN",
                    code=_normalize_code(code, "CN"),
                    currency="CNY",
                    quote_id=str(row.get("QuoteID") or ""),
                )
            )
        elif classify == "AStock":
            candidates.append(
                ListingCandidate(
                    name=row_name,
                    market="A",
                    code=_normalize_code(code, "A"),
                    currency="CNY",
                    quote_id=str(row.get("QuoteID") or ""),
                )
            )
        elif classify == "HK":
            candidates.append(
                ListingCandidate(
                    name=row_name,
                    market="H",
                    code=_normalize_code(code, "H"),
                    currency="HKD",
                    quote_id=str(row.get("QuoteID") or ""),
                )
            )
    unique = {
        (item.market, item.code): item
        for item in candidates
    }
    if not unique:
        if owns_client:
            resolved_client.close()
        kind = "ETF" if asset_type == "etf" else "A/H 股票"
        raise ListingResolutionError(
            f"未找到名称为“{query}”的唯一{kind}，请提供证券代码"
        )
    resolved = list(unique.values())
    industry = _resolve_industry(resolved_client, resolved)
    if owns_client:
        resolved_client.close()
    if industry:
        resolved = [replace(item, industry=industry) for item in resolved]
    return resolved


def _normalize_code(code: str, market: str) -> str:
    if market == "H":
        return f"{code.zfill(5)}.HK"
    suffix = (
        "SH"
        if code.startswith(("5", "6", "9"))
        else "BJ"
        if code.startswith(("4", "8"))
        else "SZ"
    )
    return f"{code}.{suffix}"


def _resolve_industry(
    client: httpx.Client,
    candidates: list[ListingCandidate],
) -> str:
    preferred = next(
        (item for item in candidates if item.market == "A"),
        next((item for item in candidates if item.market == "H"), None),
    )
    if preferred is None:
        return ""
    code, suffix = preferred.code.split(".", 1)
    company_code = f"{suffix}{code}"
    try:
        response = client.get(
            COMPANY_URL,
            params={"code": company_code},
            headers=HEADERS,
        )
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError):
        return ""
    rows = payload.get("jbzl")
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return ""
    row = rows[0]
    return str(row.get("EM2016") or row.get("INDUSTRYCSRC1") or "").strip()
