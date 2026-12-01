from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from app.core.config import get_settings
from app.data.packet.builder import build_valuation_packet, write_packet_result
from app.db.session import SessionLocal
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


def _parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("date must use YYYY-MM-DD") from exc


if __name__ == "__main__":
    main()
