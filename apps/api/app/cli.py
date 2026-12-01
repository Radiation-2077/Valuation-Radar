from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from app.core.config import get_settings
from app.data.packet.builder import build_valuation_packet, write_packet_result
from app.db.session import SessionLocal
from app.llm.evidence import (
    EvidenceLookupError,
    get_fact,
    get_metric,
    get_snapshot_snippet,
)
from app.services.importer import import_legacy_cards


def main() -> None:
    parser = argparse.ArgumentParser(prog="valuation-api")
    subparsers = parser.add_subparsers(dest="command", required=True)
    import_parser = subparsers.add_parser("import-legacy", help="导入现有 JSON 数据卡")
    import_parser.add_argument("--data-dir", required=True)
    prepare_parser = subparsers.add_parser(
        "prepare-valuation",
        help="构建 quality-gated valuation packet",
    )
    prepare_parser.add_argument("--instrument-id", type=int, required=True)
    prepare_parser.add_argument("--as-of", type=_parse_date, required=True)
    prepare_parser.add_argument("--out", type=Path, required=True)
    prepare_parser.add_argument("--run-id", default=None)
    evidence_parser = subparsers.add_parser(
        "evidence",
        help="只读查询 packet 证据",
    )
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
    args = parser.parse_args()

    if args.command == "import-legacy":
        with SessionLocal() as session:
            summary = import_legacy_cards(
                session,
                data_dir=Path(args.data_dir),
            )
        print(json.dumps(summary.__dict__, ensure_ascii=False, indent=2))
    elif args.command == "prepare-valuation":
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
        print(
            json.dumps(
                {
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
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        if result.status != "accepted":
            raise SystemExit(2)
    elif args.command == "evidence":
        try:
            payload = _run_evidence_query(args)
        except EvidenceLookupError as exc:
            print(
                json.dumps(
                    {"status": "blocked", "error": str(exc)},
                    ensure_ascii=False,
                )
            )
            raise SystemExit(2) from exc
        print(json.dumps(payload, ensure_ascii=False, indent=2))


def _parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("date must use YYYY-MM-DD") from exc


def _run_evidence_query(args: argparse.Namespace) -> dict[str, object]:
    if args.evidence_command == "fact":
        with SessionLocal() as session:
            return get_fact(session, args.id)
    if args.evidence_command == "metric":
        packet = json.loads(args.packet.read_text(encoding="utf-8"))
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


if __name__ == "__main__":
    main()
