from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.api.v1.router import _ai_run_debug_out
from app.llm.usage import TokenUsage
from app.models import AiRun
from app.services.ai_pricing import estimate_deepseek_cost


def test_deepseek_flash_peak_cost_uses_cache_and_output_rates() -> None:
    estimate = estimate_deepseek_cost(
        TokenUsage(
            input_tokens=1_000_000,
            cached_input_tokens=400_000,
            output_tokens=100_000,
            reasoning_output_tokens=50_000,
        ),
        model="deepseek-flash",
        at=datetime(2026, 12, 8, 2, 0, tzinfo=UTC),
        usd_cny_rate=7.1,
        fx_source="test",
    )

    assert estimate is not None
    assert estimate.period == "peak"
    assert estimate.amount_usd == pytest.approx(0.3024)
    assert estimate.amount_cny == pytest.approx(2.14704)
    assert estimate.cache_hit_input_usd_per_million == 0.006
    assert estimate.cache_miss_input_usd_per_million == 0.3
    assert estimate.output_usd_per_million == 1.2


def test_deepseek_flash_off_peak_is_half_of_peak() -> None:
    estimate = estimate_deepseek_cost(
        TokenUsage(
            input_tokens=1_000_000,
            cached_input_tokens=400_000,
            output_tokens=100_000,
        ),
        model="deepseek-flash",
        at=datetime(2026, 12, 8, 5, 0, tzinfo=UTC),
        usd_cny_rate=7.1,
        fx_source="test",
    )

    assert estimate is not None
    assert estimate.period == "off_peak"
    assert estimate.amount_usd == pytest.approx(0.1512)


def test_unknown_model_has_no_price_estimate() -> None:
    estimate = estimate_deepseek_cost(
        TokenUsage(
            input_tokens=1_000,
            cached_input_tokens=0,
            output_tokens=100,
        ),
        model="test-model",
        at=datetime(2026, 12, 8, 5, 0, tzinfo=UTC),
        usd_cny_rate=7.1,
        fx_source="test",
    )

    assert estimate is None


def test_weekend_peak_clock_is_billed_off_peak() -> None:
    estimate = estimate_deepseek_cost(
        TokenUsage(
            input_tokens=1_000,
            cached_input_tokens=0,
            output_tokens=100,
        ),
        model="deepseek-flash",
        at=datetime(2026, 12, 6, 2, 0, tzinfo=UTC),
        usd_cny_rate=7.1,
        fx_source="test",
    )

    assert estimate is not None
    assert estimate.period == "off_peak"


def test_ai_run_debug_payload_contains_token_and_cny_cost(
    tmp_path: Path,
) -> None:
    run = AiRun(
        id=1,
        job_id=1,
        instrument_id=2,
        status="completed",
        cli_version="codex-test",
        model="deepseek-flash",
        model_name="deepseek-flash",
        prompt_path="",
        output_path="",
        stderr="",
        input_tokens=1_000_000,
        cached_input_tokens=400_000,
        output_tokens=100_000,
        metadata_json={"reasoning_output_tokens": 50_000},
        started_at=datetime(2026, 12, 8, 2, 0),
        finished_at=datetime(2026, 12, 8, 2, 1),
    )

    payload = _ai_run_debug_out(
        run,
        tmp_path,
        usd_cny_rate=7.1,
        fx_source="test",
    )

    assert payload.token_usage is not None
    assert payload.token_usage.reasoning_output_tokens == 50_000
    assert payload.cost_estimate is not None
    assert payload.cost_estimate.period == "peak"
    assert payload.cost_estimate.amount_cny == pytest.approx(2.14704)
