from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.data.artifacts import ArtifactStore
from app.data.packet.requirements import MetricRequirement
from app.models import FactObservation, Instrument, Listing, QuoteObservation, SourceSnapshot


@dataclass(frozen=True)
class QualityIssue:
    error_code: str
    message: str
    metric_code: str
    market: str | None = None
    fact_ids: tuple[int, ...] = ()


@dataclass(frozen=True)
class ResolvedMetric:
    requirement: MetricRequirement
    facts: tuple[FactObservation, ...] = ()
    quotes: dict[int, QuoteObservation] = field(default_factory=dict)


@dataclass(frozen=True)
class QualityReport:
    status: str
    resolved: dict[str, ResolvedMetric]
    issues: list[QualityIssue]
    warnings: list[str]
    omissions: list[dict[str, str]]
    selected_snapshot_ids: set[int]
    selected_attempt_ids: set[int]


def evaluate_quality(
    session: Session,
    *,
    instrument: Instrument,
    listings: list[Listing],
    requirements: tuple[MetricRequirement, ...],
    as_of: date,
    storage_root: Path,
) -> QualityReport:
    fact_codes = [
        requirement.metric_code
        for requirement in requirements
        if requirement.source_kind == "fact"
    ]
    facts = session.scalars(
        select(FactObservation).where(
            FactObservation.instrument_id == instrument.id,
            FactObservation.metric_code.in_(fact_codes),
            FactObservation.observed_at <= as_of,
            FactObservation.available_at <= as_of,
            FactObservation.quality_status != "superseded",
        )
    ).all()
    facts_by_code: dict[str, list[FactObservation]] = {}
    for fact in facts:
        facts_by_code.setdefault(fact.metric_code, []).append(fact)

    quotes = _latest_quotes(session, listings, as_of)
    resolved: dict[str, ResolvedMetric] = {}
    issues: list[QualityIssue] = []
    warnings: list[str] = []
    omissions: list[dict[str, str]] = []
    selected_snapshot_ids: set[int] = set()
    selected_attempt_ids: set[int] = set()

    for requirement in requirements:
        if requirement.source_kind == "quote":
            missing_markets = [
                listing.market
                for listing in listings
                if listing.id not in quotes
            ]
            for listing in listings:
                quote = quotes.get(listing.id)
                if quote is None:
                    continue
                age_days = max((as_of - quote.quote_date).days, 0)
                if age_days > requirement.max_age_days:
                    issues.append(
                        QualityIssue(
                            "stale_data",
                            f"{listing.market} 行情已过期 {age_days} 天",
                            requirement.metric_code,
                            listing.market,
                        )
                    )
                if (
                    quote.source_snapshot_id is None
                    or quote.source_attempt_id is None
                ):
                    issues.append(
                        QualityIssue(
                            "snapshot_integrity_error",
                            f"{listing.market} 行情缺少来源快照",
                            requirement.metric_code,
                            listing.market,
                        )
                    )
                else:
                    selected_snapshot_ids.add(quote.source_snapshot_id)
                    selected_attempt_ids.add(quote.source_attempt_id)
            if missing_markets:
                message = f"缺少行情市场：{', '.join(missing_markets)}"
                if requirement.optional:
                    warnings.append(message)
                    omissions.append(
                        {
                            "metric_code": requirement.metric_code,
                            "reason": message,
                        }
                    )
                else:
                    issues.append(
                        QualityIssue(
                            "missing_required_fact",
                            message,
                            requirement.metric_code,
                            ",".join(missing_markets),
                        )
                    )
            resolved[requirement.metric_code] = ResolvedMetric(
                requirement=requirement,
                quotes=dict(quotes),
            )
            continue

        candidates = facts_by_code.get(requirement.metric_code, [])
        if not candidates:
            message = f"缺少必需事实：{requirement.metric_code}"
            if requirement.optional:
                warnings.append(message)
                omissions.append(
                    {
                        "metric_code": requirement.metric_code,
                        "reason": message,
                    }
                )
            else:
                issues.append(
                    QualityIssue(
                        "missing_required_fact",
                        message,
                        requirement.metric_code,
                    )
                )
            resolved[requirement.metric_code] = ResolvedMetric(requirement)
            continue

        latest_period = max(fact.period_end for fact in candidates)
        latest_facts = [
            fact
            for fact in candidates
            if fact.period_end == latest_period
            and fact.period_type in requirement.period_types
        ]
        if any(
            fact.quality_status in {"verified", "crosschecked"}
            for fact in latest_facts
        ):
            latest_facts = [
                fact
                for fact in latest_facts
                if fact.quality_status != "single_source"
            ]
        if not latest_facts:
            message = (
                f"{requirement.metric_code} 的最新期间不符合口径要求"
            )
            if requirement.optional:
                warnings.append(f"可选指标未采用：{message}")
                omissions.append(
                    {
                        "metric_code": requirement.metric_code,
                        "reason": message,
                    }
                )
            else:
                issues.append(
                    QualityIssue(
                        "missing_required_fact",
                        message,
                        requirement.metric_code,
                    )
                )
            resolved[requirement.metric_code] = ResolvedMetric(requirement)
            continue
        age_days = max((as_of - latest_period).days, 0)
        if age_days > requirement.max_age_days:
            message = (
                f"{requirement.metric_code} 已过期 {age_days} 天"
            )
            if requirement.optional:
                warnings.append(f"可选指标未采用：{message}")
                omissions.append(
                    {
                        "metric_code": requirement.metric_code,
                        "reason": message,
                    }
                )
                resolved[requirement.metric_code] = ResolvedMetric(
                    requirement
                )
                continue
            issues.append(
                QualityIssue(
                    "stale_data",
                    message,
                    requirement.metric_code,
                )
            )
        for fact in latest_facts:
            if fact.unit != requirement.unit:
                issues.append(
                    QualityIssue(
                        "unit_mismatch",
                        f"{requirement.metric_code} 单位应为 {requirement.unit}",
                        requirement.metric_code,
                        fact_ids=(fact.id,),
                    )
                )
            if fact.quality_status == "conflicted":
                issues.append(
                    QualityIssue(
                        "source_conflict",
                        f"{requirement.metric_code} 存在来源冲突",
                        requirement.metric_code,
                        fact_ids=(fact.id,),
                    )
                )
            if (
                not requirement.allow_single_source
                and fact.quality_status not in {"verified", "crosschecked"}
            ):
                issues.append(
                    QualityIssue(
                        "crosscheck_missing",
                        f"{requirement.metric_code} 未通过跨源核验",
                        requirement.metric_code,
                        fact_ids=(fact.id,),
                    )
                )
            if fact.source_snapshot_id is None or fact.source_attempt_id is None:
                issues.append(
                    QualityIssue(
                        "snapshot_integrity_error",
                        f"{requirement.metric_code} 缺少来源引用",
                        requirement.metric_code,
                        fact_ids=(fact.id,),
                    )
                )
            else:
                selected_snapshot_ids.add(fact.source_snapshot_id)
                selected_attempt_ids.add(fact.source_attempt_id)
        distinct_snapshots = {
            fact.source_snapshot_id for fact in latest_facts
        }
        if len(distinct_snapshots) < requirement.min_sources:
            issues.append(
                QualityIssue(
                    "crosscheck_missing",
                    f"{requirement.metric_code} 需要至少 {requirement.min_sources} 个来源",
                    requirement.metric_code,
                    fact_ids=tuple(fact.id for fact in latest_facts),
                )
            )
        resolved[requirement.metric_code] = ResolvedMetric(
            requirement=requirement,
            facts=tuple(latest_facts),
        )

    _check_snapshots(
        session,
        selected_snapshot_ids,
        storage_root,
        issues,
    )
    return QualityReport(
        status="accepted" if not issues else "blocked",
        resolved=resolved,
        issues=_deduplicate_issues(issues),
        warnings=list(dict.fromkeys(warnings)),
            omissions=list(
                {
                    (item["metric_code"], item["reason"]): item
                    for item in omissions
                }.values()
            ),
        selected_snapshot_ids=selected_snapshot_ids,
        selected_attempt_ids=selected_attempt_ids,
    )


def _latest_quotes(
    session: Session,
    listings: list[Listing],
    as_of: date,
) -> dict[int, QuoteObservation]:
    listing_ids = [listing.id for listing in listings]
    if not listing_ids:
        return {}
    cutoff = datetime.combine(as_of, time.max)
    rows = session.scalars(
        select(QuoteObservation)
        .where(
            QuoteObservation.listing_id.in_(listing_ids),
            QuoteObservation.observed_at <= cutoff,
        )
        .order_by(
            QuoteObservation.observed_at.desc(),
            QuoteObservation.id.desc(),
        )
    ).all()
    source_priority = {"tencent": 0, "sina": 1}
    latest: dict[int, QuoteObservation] = {}
    for quote in rows:
        current = latest.get(quote.listing_id)
        if current is None:
            latest[quote.listing_id] = quote
            continue
        if quote.observed_at != current.observed_at:
            continue
        if source_priority.get(quote.source, 99) < source_priority.get(current.source, 99):
            latest[quote.listing_id] = quote
    return latest


def _check_snapshots(
    session: Session,
    snapshot_ids: set[int],
    storage_root: Path,
    issues: list[QualityIssue],
) -> None:
    if not snapshot_ids:
        return
    store = ArtifactStore(storage_root / "source_snapshots")
    snapshots = session.scalars(
        select(SourceSnapshot).where(SourceSnapshot.id.in_(snapshot_ids))
    ).all()
    by_id = {snapshot.id: snapshot for snapshot in snapshots}
    for snapshot_id in snapshot_ids:
        snapshot = by_id.get(snapshot_id)
        if snapshot is None or not snapshot.validation_passed or not snapshot.content_complete:
            issues.append(
                QualityIssue(
                    "snapshot_integrity_error",
                    f"来源快照 {snapshot_id} 不可用",
                    "source_snapshot",
                )
            )
            continue
        try:
            store.read_bytes(
                snapshot.storage_path,
                expected_sha256=snapshot.content_sha256,
                expected_bytes=snapshot.content_bytes,
            )
        except Exception:
            issues.append(
                QualityIssue(
                    "snapshot_integrity_error",
                    f"来源快照 {snapshot_id} 文件校验失败",
                    "source_snapshot",
                )
            )


def _deduplicate_issues(issues: list[QualityIssue]) -> list[QualityIssue]:
    unique: dict[tuple[str, str, str | None, tuple[int, ...]], QualityIssue] = {}
    for issue in issues:
        key = (
            issue.error_code,
            issue.metric_code,
            issue.market,
            issue.fact_ids,
        )
        unique.setdefault(key, issue)
    return list(unique.values())
