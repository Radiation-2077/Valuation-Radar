from __future__ import annotations

import argparse
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.core.config import get_settings
from app.data.packet.builder import build_valuation_packet, write_packet_result
from app.db.session import SessionLocal
from app.llm.context import (
    ContextBudgetExceeded,
    LLMNotRequired,
    build_judgment_context,
    write_context_bundle,
)
from app.llm.evidence import (
    EvidenceLookupError,
    get_fact,
    get_metric,
    get_snapshot_snippet,
)
from app.llm.executor import CodexJudgmentExecutor
from app.llm.service import JudgmentTaskBlocked, run_judgment_task
from app.models import JobRun, ValuationRun
from app.services.backtest import BacktestConfig, UniversePoint, run_backtest
from app.services.importer import import_legacy_cards
from app.services.pipeline import run_new_valuation, run_shadow_audit
from app.services.revaluation import ValuationBlocked
from app.services.reviews import approve_review
from app.services.run_diagnostics import explain_blocked_run
from app.valuation.card_builder import (
    assemble_card,
    build_card_validation_report,
)
from app.valuation.contracts import ModelInputs
from app.valuation.engine import execute_models_cached, sha256_json
from app.valuation.publication import canonical_json_bytes
from app.valuation.registry import REGISTRY_VERSION, get_model
from app.valuation.replay import (
    diff_publication_bundles,
    read_context_budget,
    replay_publication,
    verify_trace,
)


def main() -> None:
    parser = argparse.ArgumentParser(prog="valuation-api")
    subparsers = parser.add_subparsers(dest="command", required=True)
    _add_legacy_commands(subparsers)
    _add_evidence_command(subparsers)
    valuation_parser = subparsers.add_parser(
        "valuation",
        help="可追溯估值流水线命令",
    )
    valuation_subparsers = valuation_parser.add_subparsers(
        dest="valuation_command",
        required=True,
    )
    _add_valuation_commands(valuation_subparsers)
    args = parser.parse_args()

    if args.command == "import-legacy":
        _run_import_legacy(args)
    elif args.command == "prepare-valuation":
        _run_prepare(args)
    elif args.command == "evidence":
        _run_evidence(args)
    elif args.command == "valuation":
        _dispatch_valuation(args)
    else:
        raise SystemExit(f"unknown command: {args.command}")


def _add_legacy_commands(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    import_parser = subparsers.add_parser("import-legacy", help="导入现有 JSON 数据卡")
    import_parser.add_argument("--data-dir", required=True)
    legacy_prepare = subparsers.add_parser(
        "prepare-valuation",
        help="构建 quality-gated valuation packet（兼容入口）",
    )
    _add_prepare_arguments(legacy_prepare)


def _add_evidence_command(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    evidence_parser = subparsers.add_parser("evidence", help="只读查询 packet 证据")
    evidence_subparsers = evidence_parser.add_subparsers(
        dest="evidence_command",
        required=True,
    )
    fact_parser = evidence_subparsers.add_parser("fact")
    fact_parser.add_argument("--id", required=True)
    metric_parser = evidence_subparsers.add_parser("metric")
    metric_parser.add_argument("--packet", type=Path, required=True)
    metric_parser.add_argument("--id", required=True)
    snippet_parser = evidence_subparsers.add_parser("snippet")
    snippet_parser.add_argument("--snapshot-id", required=True)
    snippet_parser.add_argument("--locator", required=True)
    snippet_parser.add_argument("--max-chars", type=int, default=4000)


def _add_valuation_commands(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    prepare = subparsers.add_parser("prepare", help="从事实层生成 valuation packet")
    _add_prepare_arguments(prepare)

    judge = subparsers.add_parser("judge", help="运行无网络 judgment LLM")
    judge.add_argument("--packet-summary", type=Path, required=True)
    judge.add_argument("--change-set", type=Path, required=True)
    judge.add_argument("--evidence", type=Path)
    judge.add_argument("--previous-judgment", type=Path)
    judge.add_argument("--out", type=Path, required=True)
    judge.add_argument("--max-input-tokens", type=int, default=8000)
    judge.add_argument(
        "--dry-run",
        action="store_true",
        help="只构造成本与上下文文件，不启动 Codex",
    )

    calculate = subparsers.add_parser(
        "calculate",
        help="按显式 model job 运行确定性计算",
    )
    calculate.add_argument("--jobs", type=Path, required=True)
    calculate.add_argument("--out", type=Path, required=True)
    calculate.add_argument("--run-id", required=True)
    calculate.add_argument("--cache-dir", type=Path)

    assemble = subparsers.add_parser("assemble", help="组装 schema 1.2 卡片")
    assemble.add_argument("--packet", type=Path, required=True)
    assemble.add_argument("--judgment", type=Path, required=True)
    assemble.add_argument("--model-results", type=Path, required=True)
    assemble.add_argument("--assembly-input", type=Path, required=True)
    assemble.add_argument("--out", type=Path, required=True)

    replay = subparsers.add_parser("replay", help="离线重放 publication bundle")
    _add_bundle_selector(replay)
    replay.add_argument("--out", type=Path)

    verify = subparsers.add_parser("verify-trace", help="校验模型 trace 和输入引用")
    _add_bundle_selector(verify)
    verify.add_argument("--out", type=Path)

    changes = subparsers.add_parser("changes", help="比较两次已发布 run")
    changes.add_argument("--from-run")
    changes.add_argument("--to-run")
    changes.add_argument("--from-bundle", type=Path)
    changes.add_argument("--to-bundle", type=Path)
    changes.add_argument("--out", type=Path)

    budget = subparsers.add_parser("budget", help="汇总上下文预算和 token usage")
    _add_bundle_selector(budget)

    blocked = subparsers.add_parser(
        "explain-blocked",
        help="只读说明 blocked/failed run",
    )
    blocked.add_argument("--run-id", required=True)
    blocked.add_argument("--out", type=Path)

    backtest = subparsers.add_parser(
        "backtest",
        help="运行使用历史证券池的 point-in-time 投资回测",
    )
    backtest.add_argument("--universe", type=Path, required=True)
    backtest.add_argument("--start", type=_parse_date, required=True)
    backtest.add_argument("--end", type=_parse_date, required=True)
    backtest.add_argument("--rebalance-days", type=int, default=30)
    backtest.add_argument("--holding-days", type=int, default=90)
    backtest.add_argument("--transaction-cost-bps", type=float, default=10)
    backtest.add_argument("--benchmark-listing-id", type=int, required=True)
    backtest.add_argument("--max-positions", type=int, default=10)
    backtest.add_argument("--out", type=Path)

    shadow = subparsers.add_parser(
        "shadow",
        help="独立运行新链路影子审计，不创建候选或修改排名",
    )
    shadow.add_argument("--instrument-id", type=int, required=True)
    shadow.add_argument("--llm", action="store_true")
    shadow.add_argument("--force-judgment", action="store_true")
    shadow.add_argument("--supplemental", action="store_true")
    shadow.add_argument("--out", type=Path)

    new = subparsers.add_parser(
        "new",
        help="运行确定性估值链并生成待复核候选",
    )
    new.add_argument("--instrument-id", type=int, required=True)
    new.add_argument("--llm", action="store_true")
    new.add_argument("--force-judgment", action="store_true")
    new.add_argument("--supplemental", action="store_true")
    new.add_argument("--approve", action="store_true")
    new.add_argument("--out", type=Path)


def _add_prepare_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--instrument-id", type=int, required=True)
    parser.add_argument("--as-of", type=_parse_date, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--run-id")


def _add_bundle_selector(parser: argparse.ArgumentParser) -> None:
    selector = parser.add_mutually_exclusive_group(required=True)
    selector.add_argument("--run-id")
    selector.add_argument("--bundle", type=Path)


def _dispatch_valuation(args: argparse.Namespace) -> None:
    if args.valuation_command == "prepare":
        _run_prepare(args)
    elif args.valuation_command == "judge":
        _run_judge(args)
    elif args.valuation_command == "calculate":
        _run_calculate(args)
    elif args.valuation_command == "assemble":
        _run_assemble(args)
    elif args.valuation_command == "replay":
        _run_replay(args)
    elif args.valuation_command == "verify-trace":
        _run_verify_trace(args)
    elif args.valuation_command == "changes":
        _run_changes(args)
    elif args.valuation_command == "budget":
        _run_budget(args)
    elif args.valuation_command == "explain-blocked":
        _run_explain_blocked(args)
    elif args.valuation_command == "backtest":
        _run_backtest(args)
    elif args.valuation_command == "shadow":
        _run_shadow(args)
    elif args.valuation_command == "new":
        _run_new(args)
    else:
        raise SystemExit(f"unknown valuation command: {args.valuation_command}")


def _run_import_legacy(args: argparse.Namespace) -> None:
    with SessionLocal() as session:
        summary = import_legacy_cards(
            session,
            data_dir=Path(args.data_dir),
        )
    _print_json(summary.__dict__)


def _run_prepare(args: argparse.Namespace) -> None:
    run_id = args.run_id or (
        f"prepare:{args.instrument_id}:{args.as_of.isoformat()}"
    )
    settings = get_settings()
    with SessionLocal() as session:
        result = build_valuation_packet(
            session,
            instrument_id=args.instrument_id,
            as_of=args.as_of,
            run_id=run_id,
            storage_root=settings.storage_root,
        )
        files = write_packet_result(result, args.out)
    payload = {
        "status": result.status,
        "run_id": run_id,
        "packet_sha256": (
            result.packet["packet_sha256"]
            if result.packet is not None
            else None
        ),
        "summary_sha256": (
            result.summary["summary_sha256"]
            if result.summary is not None
            else None
        ),
        "files": [str(path) for path in files],
        "blocking_errors": result.collection_result["blocking_errors"],
    }
    _print_json(payload, out=getattr(args, "out", None), filename="prepare_report.json")
    if result.status != "accepted":
        raise SystemExit(2)


def _run_judge(args: argparse.Namespace) -> None:
    settings = get_settings()
    bundle = build_judgment_context(
        packet_summary=_load_json(args.packet_summary),
        pre_model_change_set=_load_json(args.change_set),
        previous_judgment=(
            _load_json(args.previous_judgment)
            if args.previous_judgment
            else None
        ),
        evidence_by_ref=(
            _load_json(args.evidence) if args.evidence else None
        ),
        max_input_tokens=args.max_input_tokens,
    )
    if args.dry_run:
        files = write_context_bundle(bundle, args.out)
        _print_json(
            {
                "status": "context_ready",
                "estimated_input_tokens": bundle.manifest[
                    "estimated_input_tokens"
                ],
                "max_input_tokens": bundle.manifest["max_input_tokens"],
                "files": [str(path) for path in files],
            }
        )
        return
    result = run_judgment_task(
        context=bundle,
        base_judgment=(
            _load_json(args.previous_judgment)
            if args.previous_judgment
            else None
        ),
        output_dir=args.out,
        executor=CodexJudgmentExecutor(
            binary=settings.codex_binary,
            timeout_seconds=settings.codex_timeout_seconds,
            model=settings.codex_model,
        ),
        model_name="codex",
        model_version=settings.codex_model or "",
    )
    _print_json(
        {
            "status": result.status,
            "output_hash": result.output_hash,
            "input_tokens": result.token_usage.input_tokens,
            "cached_input_tokens": result.token_usage.cached_input_tokens,
            "output_tokens": result.token_usage.output_tokens,
            "files": [str(path) for path in result.files],
        }
    )


def _run_calculate(args: argparse.Namespace) -> None:
    plan = _load_json(args.jobs)
    raw_jobs = plan.get("jobs")
    if not isinstance(raw_jobs, list) or not raw_jobs:
        raise SystemExit("jobs file must contain a non-empty jobs array")
    jobs = []
    for index, item in enumerate(raw_jobs):
        if not isinstance(item, dict):
            raise SystemExit(f"jobs[{index}] must be an object")
        try:
            definition = get_model(str(item["model_id"]))
        except (KeyError, LookupError) as exc:
            raise SystemExit(f"jobs[{index}] uses an unknown model") from exc
        values = item.get("values", {})
        refs = item.get("refs", {})
        parameters = item.get("parameters", {})
        if not all(
            isinstance(value, dict)
            for value in (values, refs, parameters)
        ):
            raise SystemExit(f"jobs[{index}] values/refs/parameters must be objects")
        jobs.append(
            (
                definition,
                ModelInputs(
                    values=dict(values),
                    refs=dict(refs),
                    parameters=dict(parameters),
                ),
            )
        )
    cache: dict[str, dict[str, Any]] = {}
    if args.cache_dir is not None:
        cache = _load_model_cache(args.cache_dir / "model_cache.json")
    results, trace, stats = execute_models_cached(
        run_id=args.run_id,
        jobs=jobs,
        registry_version=REGISTRY_VERSION,
        cache=cache,
    )
    args.out.mkdir(parents=True, exist_ok=True)
    _write_json(args.out / "model_results.json", results)
    _write_json(args.out / "calculation_trace.json", trace)
    if args.cache_dir is not None:
        _write_model_cache(args.cache_dir / "model_cache.json", cache)
    _print_json(
        {
            "status": "completed",
            "run_id": args.run_id,
            "computed": list(stats.computed),
            "reused": list(stats.reused),
            "files": [
                str(args.out / "model_results.json"),
                str(args.out / "calculation_trace.json"),
            ],
        }
    )


def _run_assemble(args: argparse.Namespace) -> None:
    packet = _load_json(args.packet)
    judgment = _load_json(args.judgment)
    model_results = _load_json(args.model_results)
    if not isinstance(model_results, list):
        raise SystemExit("model-results must be a JSON array")
    assembly_input = _load_json(args.assembly_input)
    card = assemble_card(
        packet=packet,
        judgment=judgment,
        model_results=model_results,
        market_sources=assembly_input["market_sources"],
        macro_refs=assembly_input["macro_refs"],
        generated_at=assembly_input["generated_at"],
        reusable_sections=assembly_input["reusable_sections"],
    )
    validation = build_card_validation_report(
        run_id=str(packet["run_id"]),
        card=card,
        packet=packet,
        judgment=judgment,
        model_results=model_results,
    )
    args.out.mkdir(parents=True, exist_ok=True)
    _write_json(args.out / "card.json", card)
    _write_json(args.out / "validation_report.json", validation)
    _print_json(
        {
            "status": validation["status"],
            "run_id": packet["run_id"],
            "card_sha256": sha256_json(card),
            "files": [
                str(args.out / "card.json"),
                str(args.out / "validation_report.json"),
            ],
        }
    )


def _run_replay(args: argparse.Namespace) -> None:
    bundle = _resolve_selected_bundle(args)
    result = replay_publication(bundle, output_dir=args.out)
    _print_json(result.report)


def _run_verify_trace(args: argparse.Namespace) -> None:
    report = verify_trace(_resolve_selected_bundle(args))
    if args.out is not None:
        _write_json(args.out, report)
    _print_json(report)
    if report["status"] != "passed":
        raise SystemExit(2)


def _run_changes(args: argparse.Namespace) -> None:
    if args.from_bundle or args.to_bundle:
        if not args.from_bundle or not args.to_bundle:
            raise SystemExit("--from-bundle and --to-bundle must be used together")
        previous = args.from_bundle
        current = args.to_bundle
    else:
        if not args.from_run or not args.to_run:
            raise SystemExit("provide --from-run/--to-run or bundle paths")
        previous = _bundle_for_run(args.from_run)
        current = _bundle_for_run(args.to_run)
    report = diff_publication_bundles(previous, current)
    if args.out is not None:
        _write_json(args.out, report)
    _print_json(report)


def _run_budget(args: argparse.Namespace) -> None:
    _print_json(read_context_budget(_resolve_selected_bundle(args)))


def _run_explain_blocked(args: argparse.Namespace) -> None:
    settings = get_settings()
    with SessionLocal() as session:
        report = explain_blocked_run(
            session,
            run_id=args.run_id,
            storage_root=settings.storage_root,
        )
    if args.out is not None:
        _write_json(args.out, report)
    _print_json(report)


def _run_backtest(args: argparse.Namespace) -> None:
    raw_universe = _load_json(args.universe)
    if not isinstance(raw_universe, list) or not raw_universe:
        raise SystemExit("universe must be a non-empty JSON array")
    universe = []
    for index, item in enumerate(raw_universe):
        if not isinstance(item, dict):
            raise SystemExit(f"universe[{index}] must be an object")
        try:
            snapshot_date = date.fromisoformat(str(item["as_of"]))
            instrument_ids = tuple(int(value) for value in item["instrument_ids"])
        except (KeyError, TypeError, ValueError) as exc:
            raise SystemExit(
                f"universe[{index}] requires as_of and instrument_ids"
            ) from exc
        universe.append(
            UniversePoint(
                as_of=snapshot_date,
                instrument_ids=instrument_ids,
            )
        )
    config = BacktestConfig(
        start_date=args.start,
        end_date=args.end,
        rebalance_every_days=args.rebalance_days,
        holding_days=args.holding_days,
        transaction_cost_bps=args.transaction_cost_bps,
        benchmark_listing_id=args.benchmark_listing_id,
        max_positions=args.max_positions,
        universe=tuple(universe),
    )
    settings = get_settings()
    with SessionLocal() as session:
        report = run_backtest(
            session,
            storage_root=settings.storage_root,
            config=config,
        )
    if args.out is not None:
        _write_json(args.out, report)
    _print_json(report)


def _run_shadow(args: argparse.Namespace) -> None:
    settings = get_settings().model_copy(
        update={
            "valuation_pipeline_mode": "shadow",
            "shadow_llm_enabled": args.llm,
            "shadow_force_judgment": args.force_judgment,
            "shadow_supplemental_refresh_enabled": args.supplemental,
        }
    )
    now = datetime.now(UTC).replace(tzinfo=None).isoformat()
    with SessionLocal() as session:
        job = JobRun(
            job_type="valuation_refresh",
            trigger="manual",
            scope=f"instrument:{args.instrument_id}",
            status="running",
            phase="shadow",
            idempotency_key=f"shadow:{args.instrument_id}:{now}",
            details={"instrument_id": args.instrument_id},
        )
        session.add(job)
        session.commit()
        report = run_shadow_audit(
            session,
            job,
            settings,
            primary_report_id=None,
            primary_error=None,
        )
        job.status = (
            "succeeded"
            if report.get("status")
            in {"card_completed", "model_completed", "awaiting_judgment"}
            else "blocked"
            if report.get("status") in {"blocked", "card_blocked"}
            else "failed"
        )
        job.phase = "shadow_audit"
        job.details = {
            **(job.details or {}),
            "pipeline_mode": "shadow",
            "shadow_pipeline": report,
        }
        job.finished_at = datetime.now(UTC).replace(tzinfo=None)
        session.commit()
    payload = {
        "job_id": job.id,
        **report,
    }
    if args.out is not None:
        _write_json(args.out, payload)
    _print_json(payload)
    if payload.get("status") not in {
        "card_completed",
        "model_completed",
        "awaiting_judgment",
    }:
        raise SystemExit(2)


def _run_new(args: argparse.Namespace) -> None:
    settings = get_settings().model_copy(
        update={
            "valuation_pipeline_mode": "new",
            "shadow_llm_enabled": args.llm,
            "shadow_force_judgment": args.force_judgment,
            "shadow_supplemental_refresh_enabled": args.supplemental,
        }
    )
    now = datetime.now(UTC).replace(tzinfo=None).isoformat()
    with SessionLocal() as session:
        job = JobRun(
            job_type="valuation_refresh",
            trigger="manual",
            scope=f"instrument:{args.instrument_id}",
            status="running",
            phase="new",
            idempotency_key=f"new:{args.instrument_id}:{now}",
            details={"instrument_id": args.instrument_id},
        )
        session.add(job)
        session.commit()
        try:
            report = run_new_valuation(
                session,
                job,
                settings,
                data_policy=(
                    "refresh_evidence"
                    if args.supplemental
                    else "stored_snapshot"
                ),
            )
        except ValuationBlocked as exc:
            job.status = "blocked"
            job.phase = "blocked"
            job.error = str(exc)
            job.error_code = exc.error_code
            job.error_json = {
                "error_code": exc.error_code,
                "message": str(exc),
                **exc.details,
            }
            job.finished_at = datetime.now(UTC).replace(tzinfo=None)
            session.commit()
            payload = {
                "job_id": job.id,
                "status": "blocked",
                "error_code": exc.error_code,
                "message": str(exc),
                **exc.details,
            }
            if args.out is not None:
                _write_json(args.out, payload)
            _print_json(payload)
            raise SystemExit(2) from None

        approved = False
        if args.approve:
            report = approve_review(
                session,
                report.id,
                storage_root=settings.storage_root,
            )
            approved = True
            job.status = "succeeded"
            job.phase = "review_approved"
        else:
            job.status = "succeeded"
            job.phase = "awaiting_review"
        job.finished_at = datetime.now(UTC).replace(tzinfo=None)
        session.commit()
        valuation_run = (
            session.get(ValuationRun, report.valuation_run_id)
            if report.valuation_run_id is not None
            else None
        )
        payload = {
            "job_id": job.id,
            "status": report.status,
            "approved": approved,
            "report_id": report.id,
            "instrument_id": report.instrument_id,
            "instrument_name": report.instrument.name,
            "analysis_date": report.analysis_date.isoformat(),
            "valuation_run_id": report.valuation_run_id,
            "bundle_path": valuation_run.bundle_path if valuation_run else None,
            "bundle_sha256": valuation_run.bundle_sha256 if valuation_run else None,
            "ranking_modified": approved,
        }
    if args.out is not None:
        _write_json(args.out, payload)
    _print_json(payload)


def _resolve_selected_bundle(args: argparse.Namespace) -> Path:
    if args.bundle is not None:
        return args.bundle
    return _bundle_for_run(args.run_id)


def _bundle_for_run(run_id: str) -> Path:
    settings = get_settings()
    with SessionLocal() as session:
        run = session.scalar(
            select(ValuationRun).where(ValuationRun.run_id == run_id)
        )
        if run is None or not run.bundle_path:
            raise SystemExit(f"run has no publication bundle: {run_id}")
        candidate = (settings.storage_root / run.bundle_path).resolve()
    root = settings.storage_root.resolve()
    if candidate != root and root not in candidate.parents:
        raise SystemExit("run bundle path escapes storage root")
    return candidate


def _run_evidence(args: argparse.Namespace) -> None:
    try:
        payload = _run_evidence_query(args)
    except EvidenceLookupError as exc:
        _print_json({"status": "blocked", "error": str(exc)})
        raise SystemExit(2) from exc
    _print_json(payload)


def _run_evidence_query(args: argparse.Namespace) -> dict[str, object]:
    if args.evidence_command == "fact":
        with SessionLocal() as session:
            return get_fact(session, args.id)
    if args.evidence_command == "metric":
        packet = _load_json(args.packet)
        return get_metric(packet, args.id)
    if args.evidence_command == "snippet":
        if args.max_chars < 1 or args.max_chars > 4000:
            raise EvidenceLookupError("--max-chars must be between 1 and 4000")
        settings = get_settings()
        with SessionLocal() as session:
            return get_snapshot_snippet(
                session,
                storage_root=settings.storage_root,
                snapshot_ref=args.snapshot_id,
                locator=args.locator,
                max_chars=args.max_chars,
            )
    raise EvidenceLookupError(f"unknown evidence command: {args.evidence_command}")


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"cannot read JSON file {path}: {exc}") from exc


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(canonical_json_bytes(payload))


def _print_json(
    payload: Any,
    *,
    out: Path | None = None,
    filename: str | None = None,
) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    print(text)
    if out is not None and filename is not None:
        _write_json(out / filename, payload)


def _load_model_cache(path: Path) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    payload = _load_json(path)
    if not isinstance(payload, dict):
        raise SystemExit("model cache must be a JSON object")
    return {
        str(key): value
        for key, value in payload.items()
        if isinstance(value, dict)
    }


def _write_model_cache(
    path: Path,
    cache: dict[str, dict[str, Any]],
) -> None:
    _write_json(path, cache)


def _parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("date must use YYYY-MM-DD") from exc


if __name__ == "__main__":
    try:
        main()
    except (ContextBudgetExceeded, LLMNotRequired, JudgmentTaskBlocked) as exc:
        _print_json({"status": "blocked", "error": str(exc)})
        raise SystemExit(2) from exc
