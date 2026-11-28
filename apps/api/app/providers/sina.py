from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import httpx

from app.data.collectors.base import (
    decode_text,
    fetch_with_retries,
    looks_like_html,
)
from app.data.errors import ErrorCode
from app.data.policies import DEFAULT_QUOTE_LIMITS, DEFAULT_QUOTE_RETRY, RetryPolicy, SnapshotLimits
from app.providers.tencent import ListingRef, QuoteBatch, QuoteData, tencent_symbol

SINA_QUOTE_URL = "https://hq.sinajs.cn/list="
CHINA_TZ = ZoneInfo("Asia/Shanghai")
SINA_HEADERS = {
    "User-Agent": "Mozilla/5.0 ValuationRadar/0.1",
    "Referer": "https://finance.sina.com.cn",
}


class SinaQuoteProvider:
    source = "sina"

    def __init__(
        self,
        client: httpx.Client | None = None,
        batch_size: int = 20,
        limits: SnapshotLimits = DEFAULT_QUOTE_LIMITS,
        retry_policy: RetryPolicy = DEFAULT_QUOTE_RETRY,
    ) -> None:
        self.client = client or httpx.Client(timeout=20, headers=SINA_HEADERS)
        self.batch_size = batch_size
        self.limits = limits
        self.retry_policy = retry_policy

    def fetch(self, listings: list[ListingRef]) -> QuoteBatch:
        batch = QuoteBatch()
        supported: dict[str, int] = {}
        for listing in listings:
            symbol = sina_symbol(listing)
            if symbol is None:
                batch.errors.append(
                    f"{listing.market}:{listing.code} 暂不支持新浪行情备用源"
                )
                continue
            supported[symbol] = listing.listing_id

        symbols = list(supported)
        for start in range(0, len(symbols), self.batch_size):
            chunk = symbols[start : start + self.batch_size]
            captures = fetch_with_retries(
                self.client,
                url=f"{SINA_QUOTE_URL}{','.join(chunk)}",
                provider=self.source,
                adapter_id="sina.quote",
                adapter_version="1.0.0",
                limits=self.limits,
                retry_policy=self.retry_policy,
                headers=SINA_HEADERS,
            )
            batch.captures.extend(captures)
            capture = captures[-1]
            if len(captures) > 1 and capture.error_code is None:
                batch.warnings.append(
                    f"新浪行情在 {len(captures)} 次尝试后恢复"
                )
            if capture.error_code is not None:
                batch.errors.append(f"新浪批量行情请求失败：{capture.error_message}")
                continue
            if looks_like_html(capture.body):
                capture.mark_invalid(
                    ErrorCode.HTML_ERROR_PAGE,
                    "新浪行情请求返回 HTML 页面",
                )
                batch.errors.append(capture.error_message)
                continue
            try:
                text = decode_text(capture.body, "gb18030")
            except (LookupError, UnicodeDecodeError) as exc:
                capture.mark_invalid(
                    ErrorCode.CONTENT_DECODE_ERROR,
                    f"新浪行情响应无法按 GB18030 解码：{exc}",
                )
                batch.errors.append(capture.error_message)
                continue

            parsed = parse_sina_response(text)
            chunk_quotes: list[QuoteData] = []
            found: set[str] = set()
            for symbol, values in parsed:
                listing_id = supported.get(symbol)
                if listing_id is None:
                    continue
                found.add(symbol)
                try:
                    chunk_quotes.append(parse_sina_quote(listing_id, values))
                except (IndexError, TypeError, ValueError) as exc:
                    capture.mark_invalid(
                        ErrorCode.RESPONSE_SCHEMA_CHANGED,
                        f"{symbol} 字段解析失败：{exc}",
                    )
            missing = [symbol for symbol in chunk if symbol not in found]
            if missing:
                capture.mark_invalid(
                    ErrorCode.INCOMPLETE_BATCH,
                    f"新浪行情缺少请求符号：{', '.join(missing)}",
                )
            if not chunk_quotes and capture.error_code is None:
                capture.mark_invalid(
                    ErrorCode.RESPONSE_SCHEMA_CHANGED,
                    "新浪行情响应没有可识别记录",
                )
            if capture.error_code is not None:
                batch.errors.append(capture.error_message)
                continue

            capture.validation_passed = True
            capture.observed_at = max(quote.quote_date for quote in chunk_quotes)
            capture.available_at = capture.observed_at
            capture.available_at_basis = "fetched_at"
            capture.metadata["parser_version"] = "sina.quote.1.0.0"
            batch.quotes.extend(chunk_quotes)
        return batch


def sina_symbol(listing: ListingRef) -> str | None:
    if listing.market.upper() == "H" or listing.code.upper().endswith(".HK"):
        return None
    return tencent_symbol(listing.market, listing.code)


def parse_sina_response(text: str) -> list[tuple[str, list[str]]]:
    parsed: list[tuple[str, list[str]]] = []
    for line in text.splitlines():
        if 'hq_str_' not in line or '="' not in line:
            continue
        variable, payload = line.split('="', 1)
        symbol = variable.split("hq_str_", 1)[1].strip()
        values = payload.rstrip('";').split(",")
        if len(values) < 32 or not values[3]:
            continue
        parsed.append((symbol, values))
    return parsed


def parse_sina_quote(listing_id: int, values: list[str]) -> QuoteData:
    price = _required_float(values[3])
    previous_close = _optional_float(values[2])
    quote_date = datetime.strptime(values[30], "%Y-%m-%d").date()
    quote_time = datetime.strptime(values[31], "%H:%M:%S").time()
    observed_at = datetime.combine(
        quote_date,
        quote_time,
        tzinfo=CHINA_TZ,
    ).astimezone(UTC).replace(tzinfo=None)
    change_pct = (
        (price - previous_close) / previous_close * 100
        if previous_close is not None and previous_close > 0
        else None
    )
    return QuoteData(
        listing_id=listing_id,
        observed_at=observed_at,
        quote_date=quote_date,
        price=price,
        previous_close=previous_close,
        change_pct=change_pct,
        pe=None,
        pb=None,
        source_name=values[0],
        raw={str(index): value for index, value in enumerate(values)},
        source="sina",
    )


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

