from __future__ import annotations

import hashlib
import json
import math
from bisect import bisect_right
from contextlib import ExitStack
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

import httpx
from sqlalchemy.orm import Session

from app.data.attempts import AttemptRecorder
from app.data.collectors.base import HttpCapture, fetch_with_retries
from app.data.errors import ErrorCode
from app.data.facts import FactDraft, FactStore
from app.data.policies import RetryPolicy, SnapshotLimits
from app.models import FactObservation

TENCENT_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/kline/kline"
HK_F10_BPS_URL = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
FRANKFURTER_HISTORY_URL = "https://api.frankfurter.dev/v1"
EASTMONEY_BPS_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
HK_PB_MONTHS = 60
HK_PB_MIN_SAMPLE_MONTHS = 24
HK_PRICE_MAX_AGE_DAYS = 7
HK_FX_MAX_GAP_DAYS = 7


@dataclass(frozen=True)
class HkPbHistoryResult:
    status: str
    facts: list[FactObservation]
    attempt_ids: list[int]
    snapshot_ids: list[int]
    error_code: str | None = None
    message: str | None = None
    sample_size: int = 0
    latest_percentile: float | None = None


@dataclass(frozen=True)
class _PricePoint:
    observed_at: date
    close_hkd: float


@dataclass(frozen=True)
class _BpsPoint:
    period_end: date
    available_at: date
    value_cny: float


@dataclass(frozen=True)
class _DerivedPoint:
    observed_at: date
    close_hkd: float
    fx_date: date
    hkd_cny: float
    bps: _BpsPoint
    pb: float
    percentile: float


def ingest_hk_pb_history(
    session: Session,
    *,
    storage_root: Path,
    instrument_id: int,
    security_code: str,
    bps_security_code: str,
    run_id: str,
    market: str,
    limits: SnapshotLimits,
    retry_policy: RetryPolicy,
    as_of: date,
    client: httpx.Client | None = None,
) -> HkPbHistoryResult:
    if market != "H":
        raise ValueError("H-share PB history requires market H")
    with ExitStack() as stack:
        http = client or stack.enter_context(
            httpx.Client(timeout=20.0, follow_redirects=True)
        )
        price_captures = fetch_with_retries(
            http,
            url=TENCENT_KLINE_URL,
            provider="tencent",
            adapter_id="tencent.hk_kline",
            adapter_version="1.0.0",
            limits=limits,
            retry_policy=retry_policy,
            params={
                "param": f"hk{security_code.lower()},month,,,{HK_PB_MONTHS}",
            },
        )
        tx_start = (
            as_of.replace(year=as_of.year - 5)
            if as_of.month != 2 or as_of.day != 29
            else date(as_of.year - 5, 2, 28)
        )
        fx_captures = fetch_with_retries(
            http,
            url=f"{FRANKFURTER_HISTORY_URL}/{tx_start.isoformat()}..{as_of.isoformat()}",
            provider="frankfurter",
            adapter_id="frankfurter.history",
            adapter_version="1.0.0",
            limits=limits,
            retry_policy=retry_policy,
            params={"from": "HKD", "to": "CNY"},
        )
        bps_captures = fetch_with_retries(
            http,
            url=HK_F10_BPS_URL,
            provider="eastmoney",
            adapter_id="eastmoney.hk_bps_history",
            adapter_version="1.0.0",
            limits=limits,
            retry_policy=retry_policy,
            params={
                "reportName": "RPT_HKF10_FN_MAININDICATOR",
                "columns": "SECUCODE,REPORT_DATE,BPS",
                "filter": (
                    f'(SECUCODE="{bps_security_code.zfill(5)}.HK")'
                ),
                "pageNumber": "1",
                "pageSize": "60",
                "sortColumns": "REPORT_DATE",
                "sortTypes": "-1",
                "source": "F10",
                "client": "PC",
            },
        )

        price_rows: list[_PricePoint] = []
        fx_rates: dict[date, float] = {}
        bps_rows: list[_BpsPoint] = []
        final_captures = (
            price_captures[-1],
            fx_captures[-1],
            bps_captures[-1],
        )
        if final_captures[0].error_code is None:
            try:
                price_rows = _parse_prices(
                    final_captures[0],
                    security_code=security_code,
                    as_of=as_of,
                )
                _mark_accepted(
                    final_captures[0],
                    observed_at=price_rows[-1].observed_at,
                    available_at=as_of,
                    parser_version="tencent.hk_kline.1.0.0",
                )
            except (KeyError, TypeError, ValueError) as exc:
                final_captures[0].mark_invalid(
                    ErrorCode.RESPONSE_SCHEMA_CHANGED,
                    f"invalid Tencent H-share kline payload: {exc}",
                )
        if final_captures[1].error_code is None:
            try:
                fx_rates = _parse_fx(final_captures[1], as_of=as_of)
                _mark_accepted(
                    final_captures[1],
                    observed_at=max(fx_rates),
                    available_at=max(fx_rates),
                    parser_version="frankfurter.history.1.0.0",
                )
            except (KeyError, TypeError, ValueError) as exc:
                final_captures[1].mark_invalid(
                    ErrorCode.RESPONSE_SCHEMA_CHANGED,
                    f"invalid Frankfurter history payload: {exc}",
                )
        if final_captures[2].error_code is None:
            try:
                bps_rows = _parse_hk_bps(final_captures[2], as_of=as_of)
                _mark_accepted(
                    final_captures[2],
                    observed_at=max(point.period_end for point in bps_rows),
                    available_at=max(point.available_at for point in bps_rows),
                    parser_version="eastmoney.hk_bps_history.1.0.0",
                )
            except (KeyError, TypeError, ValueError) as exc:
                final_captures[2].mark_invalid(
                    ErrorCode.RESPONSE_SCHEMA_CHANGED,
                    f"invalid Eastmoney BPS history payload: {exc}",
                )
        if price_rows and (as_of - price_rows[-1].observed_at).days > (
            HK_PRICE_MAX_AGE_DAYS
        ):
            final_captures[0].mark_invalid(
                ErrorCode.STALE_DATA,
                "latest H-share monthly close is outside the freshness policy",
            )

        all_captures = (*price_captures, *fx_captures, *bps_captures)
        recorder = AttemptRecorder(session, storage_root, limits)
        attempts = [
            recorder.record_capture(
                capture,
                run_id=run_id,
                metric_group="hk_pb_history",
                instrument_id=instrument_id,
                market="H",
            )
            for capture in all_captures
        ]
        attempt_ids = [attempt.id for attempt in attempts]
        snapshot_ids = [
            attempt.snapshot_id
            for attempt in attempts
            if attempt.snapshot_id is not None
        ]
        final_attempts = (
            attempts[len(price_captures) - 1],
            attempts[len(price_captures) + len(fx_captures) - 1],
            attempts[-1],
        )
        for capture in final_captures:
            if capture.error_code is not None:
                return HkPbHistoryResult(
                    status="blocked",
                    facts=[],
                    attempt_ids=attempt_ids,
                    snapshot_ids=snapshot_ids,
                    error_code=capture.error_code.value,
                    message=capture.error_message,
                )
        if any(attempt.snapshot_id is None for attempt in final_attempts):
            return HkPbHistoryResult(
                status="blocked",
                facts=[],
                attempt_ids=attempt_ids,
                snapshot_ids=snapshot_ids,
                error_code=ErrorCode.ADAPTER_OUTPUT_CONTRACT_ERROR.value,
                message="H-share PB inputs lack accepted source snapshots",
            )
        points = _derive_points(price_rows, fx_rates, bps_rows)
        if len(points) < HK_PB_MIN_SAMPLE_MONTHS:
            return HkPbHistoryResult(
                status="blocked",
                facts=[],
                attempt_ids=attempt_ids,
                snapshot_ids=snapshot_ids,
                error_code=ErrorCode.INCOMPLETE_BATCH.value,
                message=(
                    "insufficient H-share PB history: "
                    f"{len(points)} < {HK_PB_MIN_SAMPLE_MONTHS} monthly points"
                ),
                sample_size=len(points),
            )
        price_attempt, fx_attempt, bps_attempt = final_attempts
        assert price_attempt.snapshot_id is not None
        assert fx_attempt.snapshot_id is not None
        assert bps_attempt.snapshot_id is not None
        series_sha256 = _series_sha256(points)
        drafts = _fact_drafts(
            points=points,
            instrument_id=instrument_id,
            as_of=as_of,
            price_snapshot_id=price_attempt.snapshot_id,
            price_attempt_id=price_attempt.id,
            fx_snapshot_id=fx_attempt.snapshot_id,
            fx_attempt_id=fx_attempt.id,
            bps_snapshot_id=bps_attempt.snapshot_id,
            bps_attempt_id=bps_attempt.id,
            series_sha256=series_sha256,
        )
        facts = FactStore(session, storage_root).save_many(drafts)
        return HkPbHistoryResult(
            status="accepted",
            facts=facts,
            attempt_ids=attempt_ids,
            snapshot_ids=snapshot_ids,
            sample_size=len(points),
            latest_percentile=points[-1].percentile,
        )


def _parse_prices(
    capture: HttpCapture,
    *,
    security_code: str,
    as_of: date,
) -> list[_PricePoint]:
    payload = json.loads(_capture_text(capture))
    data = payload["data"]
    symbol = f"hk{security_code.lower()}"
    rows = data[symbol]["month"]
    if not isinstance(rows, list):
        raise TypeError("month rows must be a list")
    points: dict[date, _PricePoint] = {}
    for row in rows:
        if not isinstance(row, list) or len(row) < 3:
            raise ValueError("month row is malformed")
        observed = date.fromisoformat(str(row[0]))
        close = float(row[2])
        if observed > as_of or not _positive_finite(close):
            continue
        points[observed] = _PricePoint(observed_at=observed, close_hkd=close)
    ordered = [points[key] for key in sorted(points)]
    if not ordered:
        raise ValueError("no fresh H-share monthly closes")
    return ordered[-HK_PB_MONTHS:]


def _parse_fx(capture: HttpCapture, *, as_of: date) -> dict[date, float]:
    payload = json.loads(_capture_text(capture))
    raw_rates = payload["rates"]
    if not isinstance(raw_rates, dict):
        raise TypeError("rates must be an object")
    rates: dict[date, float] = {}
    for raw_date, values in raw_rates.items():
        observed = date.fromisoformat(str(raw_date))
        if observed > as_of or not isinstance(values, dict):
            continue
        rate = values.get("CNY")
        if (
            isinstance(rate, (int, float))
            and not isinstance(rate, bool)
            and _positive_finite(rate)
        ):
            rates[observed] = float(rate)
    if not rates:
        raise ValueError("no usable HKD/CNY observations")
    return rates


def _parse_bps(capture: HttpCapture, *, as_of: date) -> list[_BpsPoint]:
    payload = json.loads(_capture_text(capture))
    if payload.get("success") is not True:
        raise ValueError("Eastmoney response envelope is not successful")
    rows = payload["result"]["data"]
    if not isinstance(rows, list) or not rows:
        raise ValueError("Eastmoney returned no BPS rows")
    by_notice_date: dict[date, _BpsPoint] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("BPS row is not an object")
        period_end = date.fromisoformat(str(row["REPORT_DATE"])[:10])
        available_at = date.fromisoformat(str(row["NOTICE_DATE"])[:10])
        bps = float(row["BPS"])
        if available_at < period_end:
            raise ValueError("BPS notice date precedes report period")
        if available_at > as_of or period_end > as_of or not _positive_finite(bps):
            continue
        current = by_notice_date.get(available_at)
        if current is None or period_end > current.period_end:
            by_notice_date[available_at] = _BpsPoint(
                period_end=period_end,
                available_at=available_at,
                value_cny=bps,
            )
    ordered = [by_notice_date[key] for key in sorted(by_notice_date)]
    if not ordered:
        raise ValueError("no fresh BPS observations")
    return ordered


def _parse_hk_bps(capture: HttpCapture, *, as_of: date) -> list[_BpsPoint]:
    payload = json.loads(_capture_text(capture))
    if payload.get("success") is not True:
        raise ValueError("Eastmoney HK F10 response envelope is not successful")
    result = payload.get("result") if isinstance(payload, dict) else None
    rows = result.get("data") if isinstance(result, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ValueError("HK F10 returned no BPS rows")
    by_period: dict[date, _BpsPoint] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("HK BPS row is not an object")
        period_end = date.fromisoformat(str(row["REPORT_DATE"])[:10])
        bps = float(row["BPS"])
        if period_end > as_of or not _positive_finite(bps):
            continue
        by_period[period_end] = _BpsPoint(
            period_end=period_end,
            available_at=period_end,
            value_cny=bps,
        )
    ordered = [by_period[key] for key in sorted(by_period)]
    if not ordered:
        raise ValueError("no usable HK BPS observations")
    return ordered


def _derive_points(
    prices: list[_PricePoint],
    fx_rates: dict[date, float],
    bps_rows: list[_BpsPoint],
) -> list[_DerivedPoint]:
    fx_dates = sorted(fx_rates)
    bps_dates = [point.available_at for point in bps_rows]
    points: list[_DerivedPoint] = []
    pbs: list[float] = []
    for price in prices:
        fx_index = bisect_right(fx_dates, price.observed_at) - 1
        bps_index = bisect_right(bps_dates, price.observed_at) - 1
        if fx_index < 0 or bps_index < 0:
            continue
        fx_date = fx_dates[fx_index]
        if (price.observed_at - fx_date).days > HK_FX_MAX_GAP_DAYS:
            continue
        rate = fx_rates[fx_date]
        bps = bps_rows[bps_index]
        pb = price.close_hkd * rate / bps.value_cny
        if not _positive_finite(pb):
            continue
        pbs.append(pb)
        percentile = sum(value <= pb for value in pbs) / len(pbs) * 100
        points.append(
            _DerivedPoint(
                observed_at=price.observed_at,
                close_hkd=price.close_hkd,
                fx_date=fx_date,
                hkd_cny=rate,
                bps=bps,
                pb=pb,
                percentile=percentile,
            )
        )
    return points


def _fact_drafts(
    *,
    points: list[_DerivedPoint],
    instrument_id: int,
    as_of: date,
    price_snapshot_id: int,
    price_attempt_id: int,
    fx_snapshot_id: int,
    fx_attempt_id: int,
    bps_snapshot_id: int,
    bps_attempt_id: int,
    series_sha256: str,
) -> list[FactDraft]:
    drafts: list[FactDraft] = []
    for index, point in enumerate(points):
        base = FactDraft(
            instrument_id=instrument_id,
            provider="derived",
            adapter_id="derived.hk_pb_history",
            metric_code="valuation.h.pb_mrq",
            period_start=None,
            period_end=point.observed_at,
            period_type="point_in_time",
            frequency="monthly",
            basis="derived",
            currency="HKD",
            unit="x",
            numeric_value=point.pb,
            text_value=None,
            observed_at=point.observed_at,
            available_at=as_of,
            available_at_basis="inferred",
            backtest_eligible=False,
            source_snapshot_id=price_snapshot_id,
            source_attempt_id=price_attempt_id,
            source_locator=f"derived.monthly[{index}].pb",
            parser_version="derived.hk_pb_history.1.0.0",
            quality_status="single_source",
            metadata={
                "method": "monthly_close_times_hkd_cny_div_notice_visible_bps",
                "sample_size": len(points),
                "series_sha256": series_sha256,
                "close_hkd": point.close_hkd,
                "hkd_cny": point.hkd_cny,
                "fx_date": point.fx_date.isoformat(),
                "fx_snapshot_id": fx_snapshot_id,
                "fx_attempt_id": fx_attempt_id,
                "bps_period_end": point.bps.period_end.isoformat(),
                "bps_notice_date": point.bps.available_at.isoformat(),
                "bps_cny": point.bps.value_cny,
                "bps_snapshot_id": bps_snapshot_id,
                "bps_attempt_id": bps_attempt_id,
            },
        )
        drafts.append(
            replace(
                base,
                metric_code="valuation.h.pb_percentile",
                unit="%",
                numeric_value=point.percentile,
                source_locator=f"derived.monthly[{index}].percentile",
            )
        )
        drafts.append(base)
    return drafts


def _mark_accepted(
    capture: HttpCapture,
    *,
    observed_at: date,
    available_at: date,
    parser_version: str,
) -> None:
    capture.observed_at = observed_at
    capture.available_at = available_at
    capture.available_at_basis = "source_publication"
    capture.validation_passed = True
    capture.metadata["parser_version"] = parser_version


def _capture_text(capture: HttpCapture) -> str:
    if capture.body is None:
        raise ValueError("response body is missing")
    return capture.body.decode("utf-8", errors="strict")


def _series_sha256(points: list[_DerivedPoint]) -> str:
    payload = [
        {
            "date": point.observed_at.isoformat(),
            "close_hkd": point.close_hkd,
            "hkd_cny": point.hkd_cny,
            "bps_cny": point.bps.value_cny,
            "bps_notice_date": point.bps.available_at.isoformat(),
            "pb": point.pb,
            "percentile": point.percentile,
        }
        for point in points
    ]
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _positive_finite(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and float(value) > 0
    )
