from __future__ import annotations

import math
from decimal import Decimal


def ttm_flow(
    *,
    previous_annual: float,
    previous_ytd: float,
    current_ytd: float,
) -> float:
    return previous_annual - previous_ytd + current_ytd


def weighted_average(values: list[tuple[float, float]]) -> float:
    if not values:
        raise ValueError("weighted_average requires at least one value")
    total_weight = sum(weight for _, weight in values)
    if total_weight <= 0:
        raise ValueError("weights must sum to a positive number")
    if any(weight < 0 for _, weight in values):
        raise ValueError("weights cannot be negative")
    return sum(value * weight for value, weight in values) / total_weight


def percentile(values: list[float], position: float) -> float:
    if not values:
        raise ValueError("percentile requires at least one value")
    if not 0 <= position <= 1:
        raise ValueError("percentile position must be between 0 and 1")
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    index = position * (len(ordered) - 1)
    low = math.floor(index)
    high = math.ceil(index)
    if low == high:
        return ordered[low]
    fraction = index - low
    return ordered[low] + (ordered[high] - ordered[low]) * fraction


def cagr(*, start: float, end: float, years: float) -> float:
    if start <= 0 or end <= 0:
        raise ValueError("CAGR requires positive start and end values")
    if years <= 0:
        raise ValueError("CAGR period must be positive")
    return (end / start) ** (1 / years) - 1


def safety_margin(*, fair_value: float, current_price: float) -> float:
    if fair_value <= 0:
        raise ValueError("fair_value must be positive")
    return (fair_value - current_price) / fair_value


def price_to_book(*, current_price: float, book_value_per_share: float) -> float:
    if book_value_per_share <= 0:
        raise ValueError("book value per share must be positive")
    return current_price / book_value_per_share


def ratio(numerator: float, denominator: float) -> float:
    if denominator == 0:
        raise ValueError("denominator cannot be zero")
    return numerator / denominator


def decimal_value(value: float, places: int = 6) -> float:
    return float(Decimal(str(value)).quantize(Decimal(1).scaleb(-places)))
