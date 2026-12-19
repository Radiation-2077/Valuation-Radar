from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.base import Base
from app.llm.asset_classification import classify_instrument
from app.llm.executor import JudgmentExecutorResult
from app.llm.usage import TokenUsage
from app.models import FactObservation, Instrument, JobRun


class _ClassificationExecutor:
    def __init__(self) -> None:
        self.calls = 0

    def run(
        self,
        *,
        cwd: Path,
        prompt: str,
        output_schema: Path,
        output_path: Path,
    ) -> JudgmentExecutorResult:
        del cwd, output_schema
        self.calls += 1
        payload = json.loads(prompt.split("classification_input=", 1)[1])
        evidence_ref = payload["evidence"][0]["ref"]
        output_path.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "path": "stable",
                    "profile": "stable",
                    "confidence": "high",
                    "reason": (
                        "汽车玻璃属于全球 OEM 配套的汽车零部件业务，"
                        "收入、利润和分红具有持续经营特征。"
                    ),
                    "evidence_refs": [evidence_ref],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return JudgmentExecutorResult(
            exit_code=0,
            stdout_path=output_path,
            stderr_path=output_path,
            output_path=output_path,
            usage=TokenUsage(
                input_tokens=120,
                cached_input_tokens=0,
                output_tokens=40,
            ),
        )


def test_ai_asset_classification_is_cached(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'classification.db'}")
    Base.metadata.create_all(engine)
    settings = Settings(storage_root=tmp_path / "storage")
    executor = _ClassificationExecutor()

    with Session(engine, autoflush=False) as session:
        instrument = Instrument(
            name="福耀玻璃",
            asset_type="stock",
            path="cyclical",
            industry="汽车零部件",
        )
        session.add(instrument)
        session.flush()
        job = JobRun(
            job_type="valuation_refresh",
            scope=f"instrument:{instrument.id}",
            status="running",
            phase="classifying",
            idempotency_key="classification-job",
        )
        session.add(job)
        session.add_all(
            [
                _fact(
                    instrument.id,
                    "company.profile",
                    text="公司为全球汽车玻璃 OEM 配套制造商。",
                ),
                _fact(
                    instrument.id,
                    "business.main_business",
                    text="主营汽车玻璃、浮法玻璃与汽车饰件。",
                ),
                _fact(
                    instrument.id,
                    "net_profit_parent",
                    number=7_500_000_000,
                ),
            ]
        )
        session.commit()

        first = classify_instrument(
            session,
            instrument=instrument,
            job_id=job.id,
            as_of=date(2026, 12, 19),
            settings=settings,
            run_id="run:classification:1",
            output_dir=tmp_path / "classification",
            executor=executor,
        )
        second = classify_instrument(
            session,
            instrument=instrument,
            job_id=job.id,
            as_of=date(2026, 12, 19),
            settings=settings,
            run_id="run:classification:2",
            output_dir=tmp_path / "classification",
            executor=executor,
        )

    assert first.source == "ai"
    assert first.path == "stable"
    assert first.profile == "stable"
    assert first.confidence == "high"
    assert second.source == "cache"
    assert second.path == "stable"
    assert executor.calls == 1


def _fact(
    instrument_id: int,
    metric_code: str,
    *,
    number: float | None = None,
    text: str | None = None,
) -> FactObservation:
    return FactObservation(
        fact_key=f"fact:{instrument_id}:{metric_code}",
        instrument_id=instrument_id,
        provider="test",
        adapter_id="test",
        metric_code=metric_code,
        period_start=None,
        period_end=date(2025, 12, 31),
        period_type="annual" if number is not None else "point_in_time",
        frequency="annual" if number is not None else "point_in_time",
        basis="reported",
        currency="CNY",
        unit="CNY" if number is not None else "text",
        numeric_value=number,
        text_value=text,
        observed_at=date(2025, 12, 31),
        available_at=date(2026, 3, 20),
        available_at_basis="notice_date",
        backtest_eligible=True,
        source_snapshot_id=1,
        source_attempt_id=None,
        source_locator="test",
        parser_version="test.1.0.0",
        quality_status="crosschecked",
    )
