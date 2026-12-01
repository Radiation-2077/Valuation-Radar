from __future__ import annotations

import json
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.data.artifacts import ArtifactStore
from app.data.attempts import AttemptRecorder
from app.data.collection import collect_quote_batch
from app.data.collectors.base import (
    HttpCapture,
    fetch_with_retries,
    redact_headers,
)
from app.data.errors import ErrorCode, ResponseTooLarge, SnapshotIntegrityError
from app.data.policies import RetryPolicy, SnapshotLimits
from app.data.snapshots import cleanup_source_snapshots
from app.db.base import Base
from app.models import (
    AdapterHealth,
    Instrument,
    Listing,
    QuoteObservation,
    SourceFetchAttempt,
    SourceSnapshot,
)
from app.providers.quotes import FallbackQuoteProvider
from app.providers.sina import SINA_HEADERS, SinaQuoteProvider
from app.providers.tencent import (
    ListingRef,
    QuoteBatch,
    QuoteData,
    TencentQuoteProvider,
)
from app.services.macro import load_common_macro_report
from app.services.refresh import refresh_market_data

OBSERVED_AT = datetime(2026, 11, 27, 8, 0, tzinfo=UTC).replace(tzinfo=None)


def session_for(tmp_path: Path) -> Session:
    engine = create_engine(f"sqlite:///{tmp_path / 'data.db'}")
    Base.metadata.create_all(engine)
    return Session(engine)


def capture(
    *,
    body: bytes | None,
    error_code: ErrorCode | None = None,
    validation_passed: bool = False,
    complete: bool = True,
    provider: str = "test",
) -> HttpCapture:
    return HttpCapture(
        provider=provider,
        adapter_id="test.quote",
        adapter_version="1.0.0",
        url="https://example.test/quote",
        method="GET",
        params={"symbol": "TEST"},
        headers_safe={"User-Agent": "test"},
        attempt_number=1,
        started_at=OBSERVED_AT,
        finished_at=OBSERVED_AT + timedelta(seconds=1),
        http_status=200,
        content_type="application/json",
        content_encoding="",
        body=body,
        body_complete=complete,
        error_code=error_code,
        error_message=error_code.value if error_code is not None else "",
        observed_at=date(2026, 11, 27),
        available_at=date(2026, 11, 27),
        validation_passed=validation_passed,
        metadata={"parser_version": "test.quote.1.0.0"},
    )


def test_artifact_store_is_content_addressed_and_verifiable(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path / "snapshots")
    first = store.store_bytes(b'{"ok":true}', max_bytes=100, suffix=".json")
    second = store.store_bytes(b'{"ok":true}', max_bytes=100, suffix=".json")

    assert first == second
    assert first.storage_path.endswith(".json")
    assert store.read_bytes(
        first.storage_path,
        expected_sha256=first.sha256,
        expected_bytes=first.bytes,
    ) == b'{"ok":true}'


def test_artifact_store_rejects_oversize_and_path_escape(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path / "snapshots")
    with pytest.raises(ResponseTooLarge):
        store.store_bytes(b"too large", max_bytes=3)
    with pytest.raises(SnapshotIntegrityError):
        store.read_bytes("../outside", expected_sha256="x")


def test_artifact_gc_preserves_explicit_references(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path / "snapshots")
    referenced = store.store_bytes(b"referenced", max_bytes=100)
    orphan = store.store_bytes(b"orphan", max_bytes=100)
    old_timestamp = (datetime.now(UTC) - timedelta(days=10)).timestamp()
    for artifact in (referenced, orphan):
        path = tmp_path / "snapshots" / artifact.storage_path
        os.utime(path, (old_timestamp, old_timestamp))

    removed = store.cleanup_unreferenced(
        {referenced.storage_path},
        older_than=datetime.now(UTC) - timedelta(days=1),
    )
    assert removed == 1
    assert (tmp_path / "snapshots" / referenced.storage_path).exists()
    assert not (tmp_path / "snapshots" / orphan.storage_path).exists()


def test_attempt_recorder_persists_snapshot_and_attempt(tmp_path: Path) -> None:
    with session_for(tmp_path) as session:
        recorder = AttemptRecorder(session, tmp_path, SnapshotLimits())
        attempt = recorder.record_capture(
            capture(body=b'{"price":10}', validation_passed=True),
            run_id="run:test",
            metric_group="quote",
        )
        session.commit()

        snapshot = session.get(SourceSnapshot, attempt.snapshot_id)
        assert snapshot is not None
        assert snapshot.validation_passed is True
        assert snapshot.content_complete is True
        assert snapshot.available_at_basis == "fetched_at"
        assert recorder.verify_snapshot(snapshot) == b'{"price":10}'
        assert session.scalar(select(SourceFetchAttempt).where(SourceFetchAttempt.id == attempt.id))


def test_attempt_recorder_keeps_invalid_body_but_no_accepted_fact(tmp_path: Path) -> None:
    with session_for(tmp_path) as session:
        recorder = AttemptRecorder(session, tmp_path, SnapshotLimits())
        attempt = recorder.record_capture(
            capture(
                body=b"<html>challenge</html>",
                error_code=ErrorCode.HTML_ERROR_PAGE,
                validation_passed=False,
            ),
            run_id="run:test",
            metric_group="quote",
        )
        session.commit()

        snapshot = session.get(SourceSnapshot, attempt.snapshot_id)
        assert snapshot is not None
        assert snapshot.validation_passed is False
        assert snapshot.validation_errors_json
        assert attempt.error_code == "html_error_page"


def test_attempt_recorder_does_not_fabricate_empty_snapshot(tmp_path: Path) -> None:
    with session_for(tmp_path) as session:
        recorder = AttemptRecorder(session, tmp_path, SnapshotLimits())
        attempt = recorder.record_capture(
            capture(body=None, error_code=ErrorCode.SOURCE_TIMEOUT),
            run_id="run:test",
            metric_group="quote",
        )
        session.commit()

        assert attempt.snapshot_id is None
        assert attempt.outcome == "transport_error"


def test_database_rollback_leaves_recoverable_orphan_not_usable_fact(
    tmp_path: Path,
) -> None:
    with session_for(tmp_path) as session:
        recorder = AttemptRecorder(session, tmp_path, SnapshotLimits())
        recorder.record_capture(
            capture(body=b"orphan-after-rollback", validation_passed=True),
            run_id="run:rollback",
            metric_group="quote",
        )
        session.rollback()
        assert session.scalar(select(func.count()).select_from(SourceSnapshot)) == 0
        assert session.scalar(select(func.count()).select_from(SourceFetchAttempt)) == 0

        files = list((tmp_path / "source_snapshots").rglob("*"))
        assert any(path.is_file() for path in files)
        removed = recorder.store.cleanup_unreferenced(
            set(),
            older_than=datetime.now(UTC) + timedelta(seconds=1),
        )
        assert removed == 1


def test_attempt_recorder_enforces_total_run_snapshot_budget(tmp_path: Path) -> None:
    limits = SnapshotLimits(
        max_response_bytes=10,
        max_decompressed_bytes=10,
        max_total_run_snapshot_bytes=5,
        snapshot_snippet_bytes=5,
        snapshot_retention_days=30,
    )
    with session_for(tmp_path) as session:
        recorder = AttemptRecorder(session, tmp_path, limits)
        first = recorder.record_capture(
            capture(body=b"1234", validation_passed=True),
            run_id="run:test",
            metric_group="quote",
        )
        second = recorder.record_capture(
            capture(body=b"5678", validation_passed=True),
            run_id="run:test",
            metric_group="quote",
        )
        session.commit()
        assert first.snapshot_id is not None
        assert second.snapshot_id is None
        assert second.error_code == "response_too_large"


def test_attempt_recorder_detects_snapshot_tampering(tmp_path: Path) -> None:
    with session_for(tmp_path) as session:
        recorder = AttemptRecorder(session, tmp_path, SnapshotLimits())
        attempt = recorder.record_capture(
            capture(body=b"immutable", validation_passed=True),
            run_id="run:test",
            metric_group="quote",
        )
        session.commit()
        snapshot = session.get(SourceSnapshot, attempt.snapshot_id)
        assert snapshot is not None
        path = tmp_path / "source_snapshots" / snapshot.storage_path
        path.write_bytes(b"tampered")
        with pytest.raises(SnapshotIntegrityError):
            recorder.verify_snapshot(snapshot)


def test_snapshot_gc_keeps_explicit_references_and_removes_orphans(tmp_path: Path) -> None:
    with session_for(tmp_path) as session:
        recorder = AttemptRecorder(session, tmp_path, SnapshotLimits())
        referenced = recorder.record_capture(
            capture(body=b"referenced", validation_passed=True),
            run_id="run:referenced",
            metric_group="quote",
        )
        orphan = recorder.record_capture(
            capture(body=b"orphan", validation_passed=True),
            run_id="run:orphan",
            metric_group="quote",
        )
        session.commit()
        referenced_snapshot = session.get(SourceSnapshot, referenced.snapshot_id)
        orphan_snapshot = session.get(SourceSnapshot, orphan.snapshot_id)
        assert referenced_snapshot is not None
        assert orphan_snapshot is not None

        removed = cleanup_source_snapshots(
            session,
            tmp_path,
            referenced_paths={referenced_snapshot.storage_path},
            older_than=datetime.now(UTC) + timedelta(seconds=1),
        )
        session.commit()

        assert removed >= 1
        assert session.get(SourceSnapshot, referenced_snapshot.id) is not None
        assert session.get(SourceSnapshot, orphan_snapshot.id) is None
        assert (
            tmp_path / "source_snapshots" / referenced_snapshot.storage_path
        ).exists()
        assert not (
            tmp_path / "source_snapshots" / orphan_snapshot.storage_path
        ).exists()


def test_attempt_recorder_degrades_repeated_transient_failures(tmp_path: Path) -> None:
    with session_for(tmp_path) as session:
        recorder = AttemptRecorder(session, tmp_path, SnapshotLimits())
        for _ in range(3):
            recorder.record_capture(
                capture(body=None, error_code=ErrorCode.SOURCE_TIMEOUT),
                run_id="run:test",
                metric_group="quote",
            )
        session.flush()
        health = session.scalar(select(AdapterHealth))
        assert health is not None
        assert health.status == "degraded"
        assert health.consecutive_failures == 3
        assert health.cooldown_until is not None


def test_adapter_health_recovers_after_success(tmp_path: Path) -> None:
    with session_for(tmp_path) as session:
        recorder = AttemptRecorder(session, tmp_path, SnapshotLimits())
        for _ in range(2):
            recorder.record_capture(
                capture(body=None, error_code=ErrorCode.SOURCE_TIMEOUT),
                run_id="run:test",
                metric_group="quote",
            )
        recorder.record_capture(
            capture(body=b"{}", validation_passed=True),
            run_id="run:test",
            metric_group="quote",
        )
        session.flush()
        health = session.scalar(select(AdapterHealth))
        assert health is not None
        assert health.status == "healthy"
        assert health.consecutive_failures == 0
        assert health.last_success_at is not None


def test_http_retry_records_each_attempt() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503, content=b"unavailable")
        return httpx.Response(200, content=b"ok")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    captures = fetch_with_retries(
        client,
        url="https://example.test/data",
        provider="test",
        adapter_id="test.adapter",
        adapter_version="1.0.0",
        limits=SnapshotLimits(),
        retry_policy=RetryPolicy(max_attempts=2, backoff_seconds=(0,)),
        sleeper=lambda _: None,
    )

    assert [item.attempt_number for item in captures] == [1, 2]
    assert captures[0].error_code == ErrorCode.HTTP_5XX
    assert captures[1].error_code is None
    assert calls == 2


def test_http_response_limit_keeps_only_diagnostic_snippet() -> None:
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, content=b"0123456789")
        )
    )
    limits = SnapshotLimits(
        max_response_bytes=5,
        max_decompressed_bytes=5,
        max_total_run_snapshot_bytes=100,
        snapshot_snippet_bytes=3,
        snapshot_retention_days=1,
    )
    captures = fetch_with_retries(
        client,
        url="https://example.test/data",
        provider="test",
        adapter_id="test.adapter",
        adapter_version="1.0.0",
        limits=limits,
        retry_policy=RetryPolicy(max_attempts=1, backoff_seconds=(0,)),
    )

    assert captures[0].error_code == ErrorCode.RESPONSE_TOO_LARGE
    assert captures[0].body == b"012"
    assert captures[0].body_complete is False


def test_header_redaction_removes_credentials() -> None:
    safe = redact_headers(
        {
            "Authorization": "Bearer secret",
            "Cookie": "session=secret",
            "User-Agent": "test",
        }
    )
    assert safe["Authorization"] == "<redacted>"
    assert safe["Cookie"] == "<redacted>"
    assert safe["User-Agent"] == "test"


def test_tencent_provider_captures_raw_response() -> None:
    fields = [""] * 65
    fields[1] = "测试标的"
    fields[3] = "10.00"
    fields[4] = "9.90"
    fields[30] = "20261127150000"
    fields[32] = "1.01"
    fields[39] = "8.00"
    fields[46] = "1.20"
    body = f'v_sh600000="{"~".join(fields)}";\n'.encode("gbk")

    client = httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=body))
    )
    provider = TencentQuoteProvider(
        client=client,
        retry_policy=RetryPolicy(max_attempts=1, backoff_seconds=(0,)),
    )
    batch = provider.fetch([ListingRef(1, "A", "600000.SH")])

    assert not batch.errors
    assert batch.quotes[0].price == 10.0
    assert batch.captures[0].validation_passed is True
    assert batch.captures[0].body == body


def test_tencent_provider_marks_empty_response_invalid() -> None:
    client = httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=b""))
    )
    provider = TencentQuoteProvider(
        client=client,
        retry_policy=RetryPolicy(max_attempts=1, backoff_seconds=(0,)),
    )
    batch = provider.fetch([ListingRef(1, "A", "600000.SH")])

    assert not batch.quotes
    assert batch.errors
    assert batch.captures[0].error_code == ErrorCode.EMPTY_RESPONSE


def test_sina_provider_parses_price_and_time() -> None:
    values = [
        "测试标的",
        "10.00",
        "9.90",
        "10.10",
        "10.20",
        "9.80",
        "10.09",
        "10.10",
        "1000",
        "10100",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "2026-11-27",
        "15:00:00",
    ]
    body = f'var hq_str_sh600000="{",".join(values)}";\n'.encode("gb18030")
    client = httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=body))
    )
    provider = SinaQuoteProvider(
        client=client,
        retry_policy=RetryPolicy(max_attempts=1, backoff_seconds=(0,)),
    )
    batch = provider.fetch([ListingRef(1, "A", "600000.SH")])

    assert not batch.errors
    assert batch.quotes[0].price == 10.1
    assert batch.quotes[0].source == "sina"
    assert batch.captures[0].validation_passed is True


class EmptyPrimary:
    def fetch(self, listings: list[ListingRef]) -> QuoteBatch:
        return QuoteBatch(errors=["primary timeout"])


class FixedFallback:
    def fetch(self, listings: list[ListingRef]) -> QuoteBatch:
        return QuoteBatch(
            quotes=[
                QuoteData(
                    listing_id=listing.listing_id,
                    observed_at=OBSERVED_AT,
                    quote_date=date(2026, 11, 27),
                    price=10.0,
                    previous_close=9.9,
                    change_pct=1.01,
                    pe=None,
                    pb=None,
                    source_name="fallback",
                    raw={},
                    source="sina",
                )
                for listing in listings
            ]
        )


def test_fallback_quote_provider_recovers_missing_listing() -> None:
    batch = FallbackQuoteProvider(
        primary=EmptyPrimary(),
        fallback=FixedFallback(),
    ).fetch([ListingRef(1, "A", "600000.SH")])

    assert not batch.errors
    assert batch.warnings
    assert batch.quotes[0].source == "sina"


def test_quote_collection_marks_fallback_recovery_accepted(tmp_path: Path) -> None:
    with session_for(tmp_path) as session:
        result = collect_quote_batch(
            session,
            tmp_path,
            provider=FallbackQuoteProvider(
                primary=EmptyPrimary(),
                fallback=FixedFallback(),
            ),
            listings=[ListingRef(1, "A", "600000.SH")],
            run_id="run:fallback",
        )
        session.commit()

        assert result.status == "accepted"
        assert result.missing_listing_ids == []
        assert result.used_fallbacks[0]["used"] == "sina"
        assert result.blocking_errors == []


def test_quote_collection_marks_total_failure_blocked(tmp_path: Path) -> None:
    with session_for(tmp_path) as session:
        result = collect_quote_batch(
            session,
            tmp_path,
            provider=EmptyPrimary(),
            listings=[ListingRef(1, "A", "600000.SH")],
            run_id="run:blocked",
        )
        session.commit()

        assert result.status == "blocked"
        assert result.missing_listing_ids == [1]
        assert result.blocking_errors[0]["error_code"] == "incomplete_batch"


class CapturedQuoteProvider:
    def __init__(self, raw_body: bytes) -> None:
        self.raw_body = raw_body

    def fetch(self, listings: list[ListingRef]) -> QuoteBatch:
        return QuoteBatch(
            quotes=[
                QuoteData(
                    listing_id=listing.listing_id,
                    observed_at=OBSERVED_AT,
                    quote_date=date(2026, 11, 27),
                    price=10.0,
                    previous_close=9.9,
                    change_pct=1.01,
                    pe=8.0,
                    pb=1.2,
                    source_name="测试标的",
                    raw={},
                )
                for listing in listings
            ],
            captures=[
                capture(
                    body=self.raw_body,
                    validation_passed=True,
                    provider="tencent",
                )
            ],
        )


def test_refresh_persists_attempts_and_deduplicates_snapshot_content(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'refresh-data.db'}")
    Base.metadata.create_all(engine)
    settings = Settings(
        storage_root=tmp_path / "storage",
        legacy_common_dir=tmp_path / "missing-common",
    )
    with Session(engine) as session:
        instrument = Instrument(name="测试标的")
        instrument.listings = [Listing(market="A", code="600000.SH", currency="CNY")]
        session.add(instrument)
        session.commit()

        provider = CapturedQuoteProvider(b'{"price":10}')
        first = refresh_market_data(session, settings, provider=provider, run_id="run:first")
        second = refresh_market_data(session, settings, provider=provider, run_id="run:second")
        session.commit()

        assert first.attempt_ids
        assert second.attempt_ids
        assert session.scalar(select(func.count()).select_from(SourceSnapshot)) == 1
        assert session.scalar(select(func.count()).select_from(SourceFetchAttempt)) == 2
        snapshot_files = list((settings.storage_root / "source_snapshots").rglob("*.json"))
        assert len(snapshot_files) == 1
        quote = session.scalar(select(QuoteObservation))
        assert quote is not None
        assert quote.source_snapshot_id is not None
        assert quote.source_attempt_id is not None


def test_common_macro_ttl_rejects_stale_and_invalid_cache(tmp_path: Path) -> None:
    common_dir = tmp_path / "common"
    common_dir.mkdir()
    now = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
    fresh = {
        "key": "treasury_10y",
        "updated_at": "2026-11-28T10:00:00+08:00",
        "ttl_hours": 24,
        "unit": "%",
        "source": "test",
        "items": {"CN10Y": {"value": 1.8, "as_of": "2026-11-27", "source": "test"}},
    }
    stale = {
        "key": "fx_rates",
        "updated_at": "2026-11-20T10:00:00+08:00",
        "ttl_hours": 12,
        "unit": "CNY",
        "source": "test",
        "items": {"USDCNY": {"value": 7.0, "as_of": "2026-11-20", "source": "test"}},
    }
    (common_dir / "treasury_10y.json").write_text(json.dumps(fresh), encoding="utf-8")
    (common_dir / "fx_rates.json").write_text(json.dumps(stale), encoding="utf-8")
    (common_dir / "broken.json").write_text("{", encoding="utf-8")

    with session_for(tmp_path) as session:
        report = load_common_macro_report(session, common_dir, now=now)
        assert report.imported == 1
        assert report.skipped_stale == 1
        assert report.skipped_invalid == 1
        assert len(report.captures) == 3
        by_provider_id = {capture.metadata["source_path"]: capture for capture in report.captures}
        assert by_provider_id[str(common_dir / "treasury_10y.json")].validation_passed is True
        assert (
            by_provider_id[str(common_dir / "fx_rates.json")].error_code
            == ErrorCode.STALE_DATA
        )
        assert (
            by_provider_id[str(common_dir / "broken.json")].error_code
            == ErrorCode.RESPONSE_SCHEMA_CHANGED
        )


def test_refresh_persists_stale_macro_cache_as_invalid_snapshot(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'macro-refresh.db'}")
    Base.metadata.create_all(engine)
    common_dir = tmp_path / "common"
    common_dir.mkdir()
    stale = {
        "key": "fx_rates",
        "updated_at": "2026-01-01T00:00:00+08:00",
        "ttl_hours": 1,
        "unit": "CNY",
        "source": "test",
        "items": {"USDCNY": {"value": 7.0, "as_of": "2026-01-01", "source": "test"}},
    }
    (common_dir / "fx_rates.json").write_text(json.dumps(stale), encoding="utf-8")
    settings = Settings(
        storage_root=tmp_path / "storage",
        legacy_common_dir=common_dir,
    )
    with Session(engine) as session:
        instrument = Instrument(name="测试标的")
        instrument.listings = [Listing(market="A", code="600000.SH", currency="CNY")]
        session.add(instrument)
        session.commit()

        summary = refresh_market_data(
            session,
            settings,
            provider=CapturedQuoteProvider(b"{}"),
            run_id="run:macro",
        )
        session.commit()

        macro_attempt = session.scalar(
            select(SourceFetchAttempt).where(
                SourceFetchAttempt.run_id == "run:macro",
                SourceFetchAttempt.metric_group == "macro",
            )
        )
        assert macro_attempt is not None
        assert macro_attempt.error_code == "stale_data"
        assert summary.macro_warnings
        assert summary.attempt_ids


def test_sina_headers_are_safe_for_capture() -> None:
    assert "referer" in {key.lower() for key in SINA_HEADERS}
