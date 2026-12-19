from __future__ import annotations

import csv
import io
import math
import re
import time
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.data.attempts import AttemptRecorder
from app.data.collectors.base import HttpCapture
from app.data.errors import ErrorCode, is_retryable
from app.data.packet.requirements import MACRO_MAX_AGE_DAYS
from app.data.policies import RetryPolicy, SnapshotLimits
from app.models import MacroObservation

CHINA_BOND_YC_DEF_ID = "2c9081e50a2f9606010a3068cae70001"


@dataclass(frozen=True)
class MacroSourceIssue:
    source: str
    error_code: str
    message: str


@dataclass(frozen=True)
class MacroRefreshResult:
    observations: list[MacroObservation]
    attempt_ids: list[int]
    issues: list[MacroSourceIssue] = field(default_factory=list)
    reused_keys: list[str] = field(default_factory=list)


def refresh_macro_observations(
    session: Session,
    *,
    storage_root: Path,
    run_id: str,
    as_of: date,
    limits: SnapshotLimits,
    retry_policy: RetryPolicy | None = None,
    client: httpx.Client | None = None,
    sleeper: Callable[[float], None] = time.sleep,
) -> MacroRefreshResult:
    observations: list[MacroObservation] = []
    attempt_ids: list[int] = []
    issues: list[MacroSourceIssue] = []
    reused_keys: list[str] = []
    policy = retry_policy or RetryPolicy()
    fetchers = (
        ("china_bond", ("rf_cny",), _fetch_china_10y),
        ("fred", ("rf_usd",), _fetch_fred_us10),
        ("frankfurter", ("usd_cny", "hkd_cny"), _fetch_fx),
    )
    with ExitStack() as stack:
        http = client or stack.enter_context(
            httpx.Client(timeout=20.0, follow_redirects=True)
        )
        recorder = AttemptRecorder(session, storage_root, limits)
        for source, source_keys, fetcher in fetchers:
            fetches = _fetch_with_retries(
                http,
                fetcher=fetcher,
                as_of=as_of,
                max_age_days=MACRO_MAX_AGE_DAYS,
                retry_policy=policy,
                sleeper=sleeper,
            )
            for attempt_number, fetch in enumerate(fetches, start=1):
                capture = _capture_fetch(fetch, attempt_number=attempt_number)
                attempt = recorder.record_capture(
                    capture,
                    run_id=run_id,
                    metric_group="macro",
                )
                attempt_ids.append(attempt.id)
                if attempt_number != len(fetches):
                    continue
                if capture.error_code is not None:
                    reused = _fresh_cached_observations(
                        session,
                        keys=source_keys,
                        as_of=as_of,
                    )
                    if reused is not None:
                        observations.extend(reused)
                        reused_keys.extend(source_keys)
                    issues.append(
                        MacroSourceIssue(
                            source=source,
                            error_code=capture.error_code.value,
                            message=(
                                capture.error_message
                                or "macro source returned no usable data"
                            ),
                        )
                    )
                    continue
                if fetch.body is None:
                    reused = _fresh_cached_observations(
                        session,
                        keys=source_keys,
                        as_of=as_of,
                    )
                    if reused is not None:
                        observations.extend(reused)
                        reused_keys.extend(source_keys)
                    issues.append(
                        MacroSourceIssue(
                            source=source,
                            error_code=ErrorCode.EMPTY_RESPONSE.value,
                            message="macro source returned no body",
                        )
                    )
                    continue
                for key, value, unit in fetch.items:
                    existing = session.scalar(
                        select(MacroObservation).where(
                            MacroObservation.key == key,
                            MacroObservation.source == fetch.source,
                            MacroObservation.as_of == fetch.observed_at,
                        )
                    )
                    if existing is not None:
                        observations.append(existing)
                        continue
                    row = MacroObservation(
                        key=key,
                        as_of=fetch.observed_at,
                        observed_at=fetch.finished_at,
                        value=value,
                        unit=unit,
                        source=fetch.source,
                        raw={
                            "url": fetch.url,
                            "source_date": fetch.observed_at.isoformat(),
                            "attempt_id": attempt.id,
                            "snapshot_id": attempt.snapshot_id,
                        },
                    )
                    session.add(row)
                    observations.append(row)
    session.flush()
    return MacroRefreshResult(
        observations=observations,
        attempt_ids=attempt_ids,
        issues=issues,
        reused_keys=reused_keys,
    )


def _fresh_cached_observations(
    session: Session,
    *,
    keys: tuple[str, ...],
    as_of: date,
) -> list[MacroObservation] | None:
    cutoff = datetime.combine(as_of, datetime.max.time())
    stale_before = as_of - timedelta(days=MACRO_MAX_AGE_DAYS)
    rows = session.scalars(
        select(MacroObservation)
        .where(
            MacroObservation.key.in_(keys),
            MacroObservation.as_of <= as_of,
            MacroObservation.as_of >= stale_before,
            MacroObservation.observed_at <= cutoff,
        )
        .order_by(
            MacroObservation.observed_at.desc(),
            MacroObservation.id.desc(),
        )
    ).all()
    latest: dict[str, MacroObservation] = {}
    for row in rows:
        latest.setdefault(row.key, row)
    if any(key not in latest for key in keys):
        return None
    return [latest[key] for key in keys]


@dataclass(frozen=True)
class _Fetch:
    provider: str
    adapter_id: str
    source: str
    url: str
    method: str
    params: dict[str, Any]
    started_at: datetime
    finished_at: datetime
    http_status: int | None
    content_type: str
    content_encoding: str
    observed_at: date
    available_at: date
    body: bytes | None
    items: list[tuple[str, float, str]]
    error_code: ErrorCode | None = None
    message: str = ""


def _fetch_with_retries(
    client: httpx.Client,
    *,
    fetcher: Callable[..., _Fetch],
    as_of: date,
    max_age_days: int,
    retry_policy: RetryPolicy,
    sleeper: Callable[[float], None],
) -> list[_Fetch]:
    fetches: list[_Fetch] = []
    for attempt_number in range(1, retry_policy.max_attempts + 1):
        fetch = fetcher(
            client,
            as_of=as_of,
            max_age_days=max_age_days,
        )
        fetches.append(fetch)
        if fetch.error_code is None:
            break
        if not is_retryable(fetch.error_code):
            break
        if attempt_number < retry_policy.max_attempts:
            sleeper(retry_policy.backoff_seconds[attempt_number - 1])
    return fetches


def _capture_fetch(fetch: _Fetch, *, attempt_number: int) -> HttpCapture:
    return HttpCapture(
        provider=fetch.provider,
        adapter_id=fetch.adapter_id,
        adapter_version="1.0.0",
        url=fetch.url,
        method=fetch.method,
        params=fetch.params,
        headers_safe={"User-Agent": "ValuationRadar/0.1"},
        attempt_number=attempt_number,
        started_at=fetch.started_at,
        finished_at=fetch.finished_at,
        http_status=fetch.http_status,
        content_type=fetch.content_type,
        content_encoding=fetch.content_encoding,
        body=fetch.body,
        body_complete=True,
        error_code=fetch.error_code,
        error_message=fetch.message,
        observed_at=fetch.observed_at,
        available_at=fetch.available_at,
        available_at_basis="source_publication",
        validation_passed=fetch.error_code is None,
        metadata={
            "parser_version": f"{fetch.adapter_id}.1.0.0",
            "metric_group": "macro",
        },
    )


def _fetch_china_10y(
    client: httpx.Client,
    *,
    as_of: date,
    max_age_days: int,
) -> _Fetch:
    started = datetime.now(UTC).replace(tzinfo=None)
    url = "https://yield.chinabond.com.cn/cbweb-mn/yc/ycDetail"
    params = {
        "ycDefIds": CHINA_BOND_YC_DEF_ID,
        "zblx": "txy",
        "workTime": "",
        "dxbj": "",
        "qxlx": "",
        "yqqxN": "",
        "yqqxK": "",
        "wrjxCBFlag": "0",
        "locale": "zh_CN",
    }
    try:
        response = client.post(url, params=params)
    except httpx.TimeoutException as exc:
        return _exception_fetch(
            "china_bond",
            "china_bond.yield",
            "china_bond.cn10y",
            url,
            "POST",
            params,
            started,
            ErrorCode.SOURCE_TIMEOUT,
            str(exc) or "ChinaBond request timed out",
        )
    except httpx.HTTPError as exc:
        return _exception_fetch(
            "china_bond",
            "china_bond.yield",
            "china_bond.cn10y",
            url,
            "POST",
            params,
            started,
            ErrorCode.NETWORK_UNAVAILABLE,
            str(exc) or "ChinaBond request failed",
        )
    finished = datetime.now(UTC).replace(tzinfo=None)
    http_error = _http_error_code(response.status_code)
    if http_error is not None:
        return _response_error(
            "china_bond",
            "china_bond.yield",
            "china_bond.cn10y",
            url,
            "POST",
            params,
            started,
            finished,
            response,
            http_error,
            f"ChinaBond returned HTTP {response.status_code}",
        )
    text = response.content.decode("utf-8", errors="replace")
    match = re.search(
        r"<td>\s*10\.0y\s*</td>\s*<td>\s*([0-9]+(?:\.[0-9]+)?)\s*</td>",
        text,
        flags=re.IGNORECASE,
    )
    if match is None:
        return _response_error(
            "china_bond",
            "china_bond.yield",
            "china_bond.cn10y",
            url,
            "POST",
            params,
            started,
            finished,
            response,
            ErrorCode.RESPONSE_SCHEMA_CHANGED,
            "ChinaBond 10Y yield was not found in the response",
        )
    value = float(match.group(1))
    if not _valid_rate(value):
        return _response_error(
            "china_bond",
            "china_bond.yield",
            "china_bond.cn10y",
            url,
            "POST",
            params,
            started,
            finished,
            response,
            ErrorCode.RESPONSE_SCHEMA_CHANGED,
            f"ChinaBond 10Y yield is outside the accepted range: {value}",
        )
    observed = _china_bond_observed_date(text) or _recent_weekdays(
        as_of,
        max_age_days,
        limit=1,
    )[0]
    if observed > as_of or (as_of - observed).days > max_age_days:
        return _response_error(
            "china_bond",
            "china_bond.yield",
            "china_bond.cn10y",
            url,
            "POST",
            params,
            started,
            finished,
            response,
            ErrorCode.STALE_DATA,
            f"ChinaBond latest yield is dated {observed.isoformat()}",
        )
    return _success_fetch(
        provider="china_bond",
        adapter_id="china_bond.yield",
        source="china_bond.cn10y",
        url=url,
        method="POST",
        params=params,
        started=started,
        finished=finished,
        response=response,
        observed=observed,
        items=[("rf_cny", value, "%")],
    )


def _china_bond_observed_date(text: str) -> date | None:
    match = re.search(
        r"workTime=([0-9]{4}-[0-9]{2}-[0-9]{2})",
        text,
    )
    if match is None:
        return None
    try:
        return date.fromisoformat(match.group(1))
    except ValueError:
        return None


def _recent_weekdays(as_of: date, max_age_days: int, limit: int = 5) -> list[date]:
    candidates: list[date] = []
    for offset in range(max_age_days + 1):
        candidate = as_of - timedelta(days=offset)
        if candidate.weekday() >= 5:
            continue
        candidates.append(candidate)
        if len(candidates) >= limit:
            break
    return candidates

def _fetch_fred_us10(
    client: httpx.Client,
    *,
    as_of: date,
    max_age_days: int,
) -> _Fetch:
    started = datetime.now(UTC).replace(tzinfo=None)
    url = "https://fred.stlouisfed.org/graph/fredgraph.csv"
    params = {
        "id": "DGS10",
        "cosd": (as_of - timedelta(days=14)).isoformat(),
        "coed": as_of.isoformat(),
    }
    try:
        response = client.get(url, params=params)
    except httpx.TimeoutException as exc:
        return _exception_fetch(
            "fred",
            "fred.series",
            "fred.dgs10",
            url,
            "GET",
            params,
            started,
            ErrorCode.SOURCE_TIMEOUT,
            str(exc) or "FRED request timed out",
        )
    except httpx.HTTPError as exc:
        return _exception_fetch(
            "fred",
            "fred.series",
            "fred.dgs10",
            url,
            "GET",
            params,
            started,
            ErrorCode.NETWORK_UNAVAILABLE,
            str(exc) or "FRED request failed",
        )
    finished = datetime.now(UTC).replace(tzinfo=None)
    http_error = _http_error_code(response.status_code)
    if http_error is not None:
        return _fetch_treasury_us10(
            client,
            as_of=as_of,
            max_age_days=max_age_days,
        )
    rows = list(csv.DictReader(io.StringIO(response.text)))
    observations: list[tuple[date, float]] = []
    for row in rows:
        raw_date = row.get("observation_date") or row.get("DATE")
        raw_value = row.get("DGS10")
        if not raw_date or raw_value is None:
            continue
        value_text = raw_value.strip()
        if not value_text or value_text == ".":
            continue
        try:
            observed = date.fromisoformat(raw_date)
            value = float(value_text)
        except ValueError:
            continue
        if observed > as_of or (as_of - observed).days > max_age_days:
            continue
        if _valid_rate(value):
            observations.append((observed, value))
    if not observations:
        return _response_error(
            "fred",
            "fred.series",
            "fred.dgs10",
            url,
            "GET",
            params,
            started,
            finished,
            response,
            ErrorCode.EMPTY_RESPONSE,
            "FRED DGS10 had no fresh numeric observation",
        )
    observed, value = max(observations, key=lambda item: item[0])
    return _success_fetch(
        provider="fred",
        adapter_id="fred.series",
        source="fred.dgs10",
        url=url,
        method="GET",
        params=params,
        started=started,
        finished=finished,
        response=response,
        observed=observed,
        items=[("rf_usd", value, "%")],
    )


def _fetch_treasury_us10(
    client: httpx.Client,
    *,
    as_of: date,
    max_age_days: int,
) -> _Fetch:
    started = datetime.now(UTC).replace(tzinfo=None)
    url = (
        "https://home.treasury.gov/resource-center/data-chart-center/"
        "interest-rates/daily-treasury-rates.csv/"
        f"{as_of.year}/all"
    )
    params = {
        "type": "daily_treasury_yield_curve",
        "field_tdr_date_value": str(as_of.year),
        "page": "",
        "_format": "csv",
    }
    try:
        response = client.get(url, params=params)
    except httpx.TimeoutException as exc:
        return _exception_fetch(
            "us_treasury",
            "us_treasury.yield",
            "us_treasury.dgs10",
            url,
            "GET",
            params,
            started,
            ErrorCode.SOURCE_TIMEOUT,
            str(exc) or "US Treasury request timed out",
        )
    except httpx.HTTPError as exc:
        return _exception_fetch(
            "us_treasury",
            "us_treasury.yield",
            "us_treasury.dgs10",
            url,
            "GET",
            params,
            started,
            ErrorCode.NETWORK_UNAVAILABLE,
            str(exc) or "US Treasury request failed",
        )
    finished = datetime.now(UTC).replace(tzinfo=None)
    http_error = _http_error_code(response.status_code)
    if http_error is not None:
        return _response_error(
            "us_treasury",
            "us_treasury.yield",
            "us_treasury.dgs10",
            url,
            "GET",
            params,
            started,
            finished,
            response,
            http_error,
            f"US Treasury returned HTTP {response.status_code}",
        )
    observations: list[tuple[date, float]] = []
    for row in csv.DictReader(io.StringIO(response.text)):
        raw_date = str(row.get("Date") or "").strip()
        raw_value = str(row.get("10 Yr") or "").strip()
        if not raw_date or not raw_value:
            continue
        try:
            observed = datetime.strptime(raw_date, "%m/%d/%Y").date()
            value = float(raw_value)
        except ValueError:
            continue
        if observed > as_of or (as_of - observed).days > max_age_days:
            continue
        if _valid_rate(value):
            observations.append((observed, value))
    if not observations:
        return _response_error(
            "us_treasury",
            "us_treasury.yield",
            "us_treasury.dgs10",
            url,
            "GET",
            params,
            started,
            finished,
            response,
            ErrorCode.EMPTY_RESPONSE,
            "US Treasury 10Y had no fresh numeric observation",
        )
    observed, value = max(observations, key=lambda item: item[0])
    return _success_fetch(
        provider="us_treasury",
        adapter_id="us_treasury.yield",
        source="us_treasury.dgs10",
        url=url,
        method="GET",
        params=params,
        started=started,
        finished=finished,
        response=response,
        observed=observed,
        items=[("rf_usd", value, "%")],
    )


def _fetch_fx(
    client: httpx.Client,
    *,
    as_of: date,
    max_age_days: int,
) -> _Fetch:
    started = datetime.now(UTC).replace(tzinfo=None)
    url = f"https://api.frankfurter.dev/v1/{as_of.isoformat()}"
    params = {"from": "USD", "to": "CNY,HKD"}
    try:
        response = client.get(url, params=params)
    except httpx.TimeoutException as exc:
        return _exception_fetch(
            "frankfurter",
            "frankfurter.fx",
            "frankfurter.fx",
            url,
            "GET",
            params,
            started,
            ErrorCode.SOURCE_TIMEOUT,
            str(exc) or "Frankfurter request timed out",
        )
    except httpx.HTTPError as exc:
        return _exception_fetch(
            "frankfurter",
            "frankfurter.fx",
            "frankfurter.fx",
            url,
            "GET",
            params,
            started,
            ErrorCode.NETWORK_UNAVAILABLE,
            str(exc) or "Frankfurter request failed",
        )
    finished = datetime.now(UTC).replace(tzinfo=None)
    http_error = _http_error_code(response.status_code)
    if http_error is not None:
        return _response_error(
            "frankfurter",
            "frankfurter.fx",
            "frankfurter.fx",
            url,
            "GET",
            params,
            started,
            finished,
            response,
            http_error,
            f"Frankfurter returned HTTP {response.status_code}",
        )
    try:
        payload = response.json()
        observed = date.fromisoformat(str(payload["date"]))
        rates = payload["rates"]
        usd_cny = rates["CNY"]
        usd_hkd = rates["HKD"]
    except (KeyError, TypeError, ValueError):
        return _response_error(
            "frankfurter",
            "frankfurter.fx",
            "frankfurter.fx",
            url,
            "GET",
            params,
            started,
            finished,
            response,
            ErrorCode.RESPONSE_SCHEMA_CHANGED,
            "Frankfurter payload is missing a valid date or FX rate",
        )
    if not _valid_fx(usd_cny) or not _valid_fx(usd_hkd):
        return _response_error(
            "frankfurter",
            "frankfurter.fx",
            "frankfurter.fx",
            url,
            "GET",
            params,
            started,
            finished,
            response,
            ErrorCode.RESPONSE_SCHEMA_CHANGED,
            "Frankfurter returned an FX rate outside the accepted range",
        )
    if observed > as_of:
        return _response_error(
            "frankfurter",
            "frankfurter.fx",
            "frankfurter.fx",
            url,
            "GET",
            params,
            started,
            finished,
            response,
            ErrorCode.INVALID_OBSERVATION_TIME,
            f"Frankfurter observation date {observed} is in the future",
        )
    if (as_of - observed).days > max_age_days:
        return _response_error(
            "frankfurter",
            "frankfurter.fx",
            "frankfurter.fx",
            url,
            "GET",
            params,
            started,
            finished,
            response,
            ErrorCode.STALE_DATA,
            f"Frankfurter observation date {observed} is stale",
        )
    return _success_fetch(
        provider="frankfurter",
        adapter_id="frankfurter.fx",
        source="frankfurter.fx",
        url=url,
        method="GET",
        params=params,
        started=started,
        finished=finished,
        response=response,
        observed=observed,
        items=[
            ("usd_cny", float(usd_cny), "CNY/USD"),
            ("hkd_cny", float(usd_cny) / float(usd_hkd), "CNY/HKD"),
        ],
    )


def _success_fetch(
    *,
    provider: str,
    adapter_id: str,
    source: str,
    url: str,
    method: str,
    params: dict[str, Any],
    started: datetime,
    finished: datetime,
    response: httpx.Response,
    observed: date,
    items: list[tuple[str, float, str]],
) -> _Fetch:
    return _Fetch(
        provider=provider,
        adapter_id=adapter_id,
        source=source,
        url=url,
        method=method,
        params=params,
        started_at=started,
        finished_at=finished,
        http_status=response.status_code,
        content_type=response.headers.get("content-type", ""),
        content_encoding=response.headers.get("content-encoding", ""),
        observed_at=observed,
        available_at=observed,
        body=response.content,
        items=items,
    )


def _response_error(
    provider: str,
    adapter_id: str,
    source: str,
    url: str,
    method: str,
    params: dict[str, Any],
    started: datetime,
    finished: datetime,
    response: httpx.Response,
    code: ErrorCode,
    message: str,
) -> _Fetch:
    return _Fetch(
        provider=provider,
        adapter_id=adapter_id,
        source=source,
        url=url,
        method=method,
        params=params,
        started_at=started,
        finished_at=finished,
        http_status=response.status_code,
        content_type=response.headers.get("content-type", ""),
        content_encoding=response.headers.get("content-encoding", ""),
        observed_at=finished.date(),
        available_at=finished.date(),
        body=response.content,
        items=[],
        error_code=code,
        message=message,
    )


def _exception_fetch(
    provider: str,
    adapter_id: str,
    source: str,
    url: str,
    method: str,
    params: dict[str, Any],
    started: datetime,
    code: ErrorCode,
    message: str,
) -> _Fetch:
    finished = datetime.now(UTC).replace(tzinfo=None)
    return _Fetch(
        provider=provider,
        adapter_id=adapter_id,
        source=source,
        url=url,
        method=method,
        params=params,
        started_at=started,
        finished_at=finished,
        http_status=None,
        content_type="",
        content_encoding="",
        observed_at=finished.date(),
        available_at=finished.date(),
        body=None,
        items=[],
        error_code=code,
        message=message,
    )


def _http_error_code(status: int) -> ErrorCode | None:
    if status == 429:
        return ErrorCode.RATE_LIMITED
    if 400 <= status < 500:
        return ErrorCode.HTTP_4XX
    if status >= 500:
        return ErrorCode.HTTP_5XX
    if status < 200 or status >= 300:
        return ErrorCode.ADAPTER_OUTPUT_CONTRACT_ERROR
    return None


def _valid_rate(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and 0 < float(value) < 30
    )


def _valid_fx(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and 0 < float(value) < 100
    )
