from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, time

import exchange_calendars
import pandas as pd

from app.llm.usage import TokenUsage


@dataclass(frozen=True)
class DeepSeekModelPrice:
    cache_hit_input_usd_per_million: float
    cache_miss_input_usd_per_million: float
    output_usd_per_million: float


@dataclass(frozen=True)
class AiCostEstimate:
    model: str
    period: str
    period_label: str
    amount_usd: float
    amount_cny: float
    usd_cny_rate: float
    fx_source: str
    cache_hit_input_usd_per_million: float
    cache_miss_input_usd_per_million: float
    output_usd_per_million: float


# Source: https://api-docs.deepseek.com/quick_start/pricing/
# DeepSeek quotes prices in USD per 1M tokens. Peak windows below are UTC.
DEEPSEEK_PRICES: dict[str, dict[str, DeepSeekModelPrice]] = {
    "deepseek-flash": {
        "off_peak": DeepSeekModelPrice(
            cache_hit_input_usd_per_million=0.003,
            cache_miss_input_usd_per_million=0.15,
            output_usd_per_million=0.6,
        ),
        "peak": DeepSeekModelPrice(
            cache_hit_input_usd_per_million=0.006,
            cache_miss_input_usd_per_million=0.3,
            output_usd_per_million=1.2,
        ),
    },
    "deepseek-v4-pro": {
        "off_peak": DeepSeekModelPrice(
            cache_hit_input_usd_per_million=0.022,
            cache_miss_input_usd_per_million=0.66,
            output_usd_per_million=1.98,
        ),
        "peak": DeepSeekModelPrice(
            cache_hit_input_usd_per_million=0.044,
            cache_miss_input_usd_per_million=1.32,
            output_usd_per_million=3.96,
        ),
    },
}

DEEPSEEK_MODEL_ALIASES = {
    "deepseek-v4-flash": "deepseek-flash",
    "deepseek-v4-flash-vision-exp": "deepseek-flash",
    "deepseek-v4.1-flash-1017": "deepseek-flash",
    "deepseek-v4-pro-0813": "deepseek-v4-pro",
}

UTC_PEAK_WINDOWS = (
    (time(1, 0), time(4, 0)),
    (time(6, 0), time(10, 0)),
)


def estimate_deepseek_cost(
    usage: TokenUsage,
    *,
    model: str,
    at: datetime | None,
    usd_cny_rate: float,
    fx_source: str,
) -> AiCostEstimate | None:
    normalized_model = _normalize_model(model)
    period = _billing_period(at or datetime.now(UTC))
    price = DEEPSEEK_PRICES.get(normalized_model, {}).get(period)
    if price is None or usd_cny_rate <= 0:
        return None

    cached_input = max(0, usage.cached_input_tokens)
    cache_miss_input = max(0, usage.input_tokens - cached_input)
    amount_usd = (
        cached_input * price.cache_hit_input_usd_per_million
        + cache_miss_input * price.cache_miss_input_usd_per_million
        + max(0, usage.output_tokens) * price.output_usd_per_million
    ) / 1_000_000
    return AiCostEstimate(
        model=normalized_model,
        period=period,
        period_label="高峰时段" if period == "peak" else "低谷时段",
        amount_usd=round(amount_usd, 8),
        amount_cny=round(amount_usd * usd_cny_rate, 8),
        usd_cny_rate=usd_cny_rate,
        fx_source=fx_source,
        cache_hit_input_usd_per_million=price.cache_hit_input_usd_per_million,
        cache_miss_input_usd_per_million=price.cache_miss_input_usd_per_million,
        output_usd_per_million=price.output_usd_per_million,
    )


def _normalize_model(model: str) -> str:
    normalized = model.strip().lower()
    return DEEPSEEK_MODEL_ALIASES.get(normalized, normalized)


def _billing_period(at: datetime) -> str:
    utc_at = at.replace(tzinfo=UTC) if at.tzinfo is None else at.astimezone(UTC)
    if utc_at.weekday() >= 5:
        return "off_peak"
    in_peak_window = any(
        start <= utc_at.time().replace(tzinfo=None) < end
        for start, end in UTC_PEAK_WINDOWS
    )
    if not in_peak_window:
        return "off_peak"
    is_trading_day = exchange_calendars.get_calendar("XSHG").is_session(
        pd.Timestamp(utc_at.date().isoformat())
    )
    return "peak" if is_trading_day else "off_peak"
