from __future__ import annotations

from dataclasses import dataclass, replace

import httpx

SEARCH_URL = "https://searchapi.eastmoney.com/api/suggest/get"
COMPANY_URL = "https://emweb.securities.eastmoney.com/PC_HSF10/CompanySurvey/PageAjax"
SEARCH_TOKEN = "D43BF722C8E33BDC906FB84D85E326E8"
HEADERS = {"User-Agent": "Mozilla/5.0 ValuationRadar/0.1"}
TEMPORARY_NAME_PREFIXES = ("XD", "XR", "DR")
COMPANY_NAME_FIELDS = (
    "SECURITY_NAME_ABBR",
    "STR_NAMEA",
    "STR_NAMEH",
    "EXPAND_NAME_ABBR",
)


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
        candidate = _candidate_from_row(row, asset_type)
        if candidate is None:
            continue
        if _security_names_match(query, candidate.name):
            candidates.append(
                replace(
                    candidate,
                    name=_normalize_security_name(candidate.name),
                )
            )
            continue
        if candidate.market not in {"A", "H"} or not _may_be_truncated(
            query,
            candidate.name,
        ):
            continue
        details = _company_details(resolved_client, candidate)
        if not _security_names_match(query, candidate.name, details):
            continue
        candidates.append(
            replace(
                candidate,
                name=(
                    _official_name(details, candidate.market)
                    or _normalize_security_name(candidate.name)
                ),
                industry=_industry_from_details(details),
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
    industry = next(
        (item.industry for item in resolved if item.industry),
        "",
    )
    if not industry:
        industry = _resolve_industry(resolved_client, resolved)
    if owns_client:
        resolved_client.close()
    if industry:
        resolved = [replace(item, industry=industry) for item in resolved]
    return resolved


def _candidate_from_row(
    row: dict[str, object],
    asset_type: str,
) -> ListingCandidate | None:
    row_name = str(row.get("Name") or "").strip()
    code = str(row.get("Code") or "").strip().upper()
    classify = str(row.get("Classify") or "")
    if not row_name or not code:
        return None
    if asset_type == "etf":
        if classify != "Fund":
            return None
        return ListingCandidate(
            name=row_name,
            market="CN",
            code=_normalize_code(code, "CN"),
            currency="CNY",
            quote_id=str(row.get("QuoteID") or ""),
        )
    if classify == "AStock":
        return ListingCandidate(
            name=row_name,
            market="A",
            code=_normalize_code(code, "A"),
            currency="CNY",
            quote_id=str(row.get("QuoteID") or ""),
        )
    if classify == "HK":
        return ListingCandidate(
            name=row_name,
            market="H",
            code=_normalize_code(code, "H"),
            currency="HKD",
            quote_id=str(row.get("QuoteID") or ""),
        )
    return None


def _normalize_security_name(name: str) -> str:
    normalized = "".join(name.strip().split())
    prefix_view = normalized.upper()
    for prefix in TEMPORARY_NAME_PREFIXES:
        if prefix_view.startswith(prefix) and len(normalized) > len(prefix):
            return normalized[len(prefix) :]
    return normalized


def _may_be_truncated(query: str, row_name: str) -> bool:
    normalized_query = _normalize_security_name(query)
    normalized_row = _normalize_security_name(row_name)
    return (
        len(normalized_row) >= 3
        and len(normalized_query) > len(normalized_row)
        and normalized_query.startswith(normalized_row)
    )


def _security_names_match(
    query: str,
    row_name: str,
    details: dict[str, str] | None = None,
) -> bool:
    normalized_query = _normalize_security_name(query)
    names = [row_name]
    if details:
        names.extend(
            details[field]
            for field in COMPANY_NAME_FIELDS
            if details.get(field)
        )
    return any(
        _normalize_security_name(candidate_name) == normalized_query
        for candidate_name in names
    )


def _official_name(details: dict[str, str], market: str) -> str:
    fields = (
        ("STR_NAMEH", "SECURITY_NAME_ABBR", "EXPAND_NAME_ABBR")
        if market == "H"
        else ("SECURITY_NAME_ABBR", "STR_NAMEA", "EXPAND_NAME_ABBR")
    )
    for field in fields:
        value = details.get(field)
        if value:
            return _normalize_security_name(value)
    return ""


def _company_details(
    client: httpx.Client,
    candidate: ListingCandidate,
) -> dict[str, str]:
    code, suffix = candidate.code.split(".", 1)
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
        return {}
    if not isinstance(payload, dict):
        return {}
    rows = payload.get("jbzl")
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return {}
    return {
        str(key): str(value).strip()
        for key, value in rows[0].items()
        if value is not None and str(value).strip()
    }


def _industry_from_details(details: dict[str, str]) -> str:
    return details.get("EM2016") or details.get("INDUSTRYCSRC1") or ""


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
    return _industry_from_details(_company_details(client, preferred))
