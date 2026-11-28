from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from app.data.collectors.base import (
    HttpCapture,
    decode_text,
    fetch_with_retries,
    looks_like_html,
)
from app.data.errors import ErrorCode
from app.data.policies import DEFAULT_QUOTE_LIMITS, DEFAULT_QUOTE_RETRY, RetryPolicy, SnapshotLimits

TENCENT_QUOTE_URL = "https://qt.gtimg.cn/q="
CHINA_TZ = ZoneInfo("Asia/Shanghai")
TENCENT_HEADERS = {
    "User-Agent": "Mozilla/5.0 ValuationRadar/0.1",
    "Accept": "*/*",
}


@dataclass(frozen=True)
class ListingRef:
    listing_id: int
    market: str
    code: str


@dataclass(frozen=True)
class QuoteData:
    listing_id: int
    observed_at: datetime
    quote_date: date
    price: float
    previous_close: float | None
    change_pct: float | None
    pe: float | None
    pb: float | None
    source_name: str
    raw: dict[str, Any]
    source: str = "tencent"


@dataclass
class QuoteBatch:
    quotes: list[QuoteData] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    captures: list[HttpCapture] = field(default_factory=list)


class TencentQuoteProvider:
    source = "tencent"

    def __init__(
        self,
        client: httpx.Client | None = None,
        batch_size: int = 20,
        limits: SnapshotLimits = DEFAULT_QUOTE_LIMITS,
        retry_policy: RetryPolicy = DEFAULT_QUOTE_RETRY,
    ) -> None:
        self.client = client or httpx.Client(
            timeout=20,
            headers=TENCENT_HEADERS,
        )
        self.batch_size = batch_size
        self.limits = limits
        self.retry_policy = retry_policy

    def fetch(self, listings: list[ListingRef]) -> QuoteBatch:
        batch = QuoteBatch()
        symbols = {
            listing.listing_id: tencent_symbol(listing.market, listing.code)
            for listing in listings
        }
        by_symbol = {symbol: listing_id for listing_id, symbol in symbols.items()}

        for start in range(0, len(listings), self.batch_size):
            chunk = list(symbols.values())[start : start + self.batch_size]
            captures = fetch_with_retries(
                self.client,
                url=f"{TENCENT_QUOTE_URL}{','.join(chunk)}",
                provider=self.source,
                adapter_id="tencent.quote",
                adapter_version="1.0.0",
                limits=self.limits,
                retry_policy=self.retry_policy,
                headers=TENCENT_HEADERS,
            )
            batch.captures.extend(captures)
            if len(captures) > 1 and captures[-1].error_code is None:
                batch.warnings.append(
                    f"腾讯行情在 {len(captures)} 次尝试后恢复"
                )
            capture = captures[-1]
            if capture.error_code is not None:
                batch.errors.append(
                    f"腾讯批量行情请求失败：{capture.error_message}"
                )
                continue

            if looks_like_html(capture.body):
                capture.mark_invalid(
                    ErrorCode.HTML_ERROR_PAGE,
                    "腾讯行情请求返回 HTML 页面",
                )
                batch.errors.append(capture.error_message)
                continue
            try:
                text = decode_text(capture.body, "gbk")
            except (LookupError, UnicodeDecodeError) as exc:
                capture.mark_invalid(
                    ErrorCode.CONTENT_DECODE_ERROR,
                    f"腾讯行情响应无法按 GBK 解码：{exc}",
                )
                batch.errors.append(capture.error_message)
                continue

            chunk_quotes: list[QuoteData] = []
            found: set[str] = set()
            for symbol, payload in parse_tencent_response(text):
                listing_id = by_symbol.get(symbol)
                if listing_id is None:
                    continue
                found.add(symbol)
                try:
                    chunk_quotes.append(parse_quote(listing_id, symbol, payload))
                except (IndexError, TypeError, ValueError) as exc:
                    capture.mark_invalid(
                        ErrorCode.RESPONSE_SCHEMA_CHANGED,
                        f"{symbol} 字段解析失败：{exc}",
                    )

            missing = [symbol for symbol in chunk if symbol not in found]
            if missing:
                capture.mark_invalid(
                    ErrorCode.INCOMPLETE_BATCH,
                    f"腾讯行情缺少请求符号：{', '.join(missing)}",
                )
            if not chunk_quotes and capture.error_code is None:
                capture.mark_invalid(
                    ErrorCode.RESPONSE_SCHEMA_CHANGED,
                    "腾讯行情响应没有可识别记录",
                )
            if capture.error_code is not None:
                batch.errors.append(capture.error_message)
                continue

            capture.validation_passed = True
            if chunk_quotes:
                latest_date = max(quote.quote_date for quote in chunk_quotes)
                capture.observed_at = latest_date
                capture.available_at = latest_date
                capture.available_at_basis = "fetched_at"
                capture.metadata["parser_version"] = "tencent.quote.1.0.0"
            batch.quotes.extend(chunk_quotes)
        return batch


def tencent_symbol(market: str, code: str) -> str:
    normalized_market = market.upper()
    normalized_code = code.upper()
    raw_code, _, suffix = normalized_code.partition(".")
    market = normalized_market or suffix
    if market == "H" or suffix == "HK":
        return f"hk{raw_code.zfill(5)}"
    if suffix == "SH":
        return f"sh{raw_code}"
    if suffix == "SZ":
        return f"sz{raw_code}"
    if suffix == "BJ":
        return f"bj{raw_code}"
    if raw_code.startswith(("5", "6", "9")):
        return f"sh{raw_code}"
    if raw_code.startswith(("0", "1", "2", "3")):
        return f"sz{raw_code}"
    return f"bj{raw_code}"


def parse_tencent_response(text: str) -> list[tuple[str, list[str]]]:
    parsed: list[tuple[str, list[str]]] = []
    for line in text.splitlines():
        if '="' not in line:
            continue
        variable, payload = line.split('="', 1)
        symbol = variable.removeprefix("v_").strip()
        values = payload.rstrip('";').split("~")
        if len(values) < 4 or not values[3]:
            continue
        parsed.append((symbol, values))
    return parsed


def parse_quote(listing_id: int, symbol: str, values: list[str]) -> QuoteData:
    is_hk = symbol.startswith("hk")
    observed_at = _parse_quote_time(values[30])
    pe_index = 57 if is_hk else 39
    pb_index = 58 if is_hk else 46
    return QuoteData(
        listing_id=listing_id,
        observed_at=observed_at,
        quote_date=observed_at.astimezone(CHINA_TZ).date(),
        price=_required_float(values[3]),
        previous_close=_optional_float(values[4]),
        change_pct=_optional_float(values[32]),
        pe=_indexed_float(values, pe_index),
        pb=_indexed_float(values, pb_index),
        source_name=values[1],
        raw={str(index): value for index, value in enumerate(values)},
    )


def _parse_quote_time(value: str) -> datetime:
    if "/" in value:
        parsed = datetime.strptime(value, "%Y/%m/%d %H:%M:%S").replace(tzinfo=CHINA_TZ)
    else:
        parsed = datetime.strptime(value, "%Y%m%d%H%M%S").replace(tzinfo=CHINA_TZ)
    return parsed.astimezone(UTC).replace(tzinfo=None)


def _required_float(value: str) -> float:
    number = float(value)
    if number <= 0:
        raise ValueError("价格必须为正数")
    return number


def _optional_float(value: str) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _indexed_float(values: list[str], index: int) -> float | None:
    if index >= len(values):
        return None
    return _optional_float(values[index])
