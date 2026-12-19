from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import quote
from urllib.request import urlopen

API_BASE = os.getenv("VALUATION_API_BASE", "http://127.0.0.1:8000").rstrip("/")
PROFILES = ("conservative", "balanced", "aggressive")
OUTPUT_DIR = Path(__file__).resolve().parents[1] / "public" / "data"


def fetch_json(path: str) -> dict[str, Any]:
    with urlopen(f"{API_BASE}{path}") as response:
        return json.load(response)


def sanitize(value: Any, *, key: str = "") -> Any:
    if isinstance(value, dict):
        return {
            item_key: sanitize(item_value, key=item_key)
            for item_key, item_value in value.items()
        }
    if isinstance(value, list):
        return [sanitize(item, key=key) for item in value]
    if isinstance(value, str):
        if key == "bundle_path" and value:
            return f"demo://bundle/{Path(value).name}"
        if value.startswith(("/home/", "/Users/", "C:\\")):
            return Path(value).name
    return value


def write_json(name: str, payload: Any) -> None:
    path = OUTPUT_DIR / name
    path.write_text(
        json.dumps(
            sanitize(payload),
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"wrote {path.relative_to(OUTPUT_DIR.parents[1])}")


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    rankings = {
        profile: fetch_json(f"/api/v1/rankings?profile={profile}")
        for profile in PROFILES
    }
    instruments = fetch_json("/api/v1/instruments")

    balanced = rankings["balanced"]
    ranked_items = [*balanced["main_board"], *balanced["etfs"]]
    valuation_ids = sorted(
        {
            int(item["valuation_market_id"])
            for item in ranked_items
            if item.get("valuation_market_id")
        }
    )
    valuations: dict[str, Any] = {}
    for valuation_id in valuation_ids:
        valuations[str(valuation_id)] = fetch_json(
            f"/api/v1/valuations/{valuation_id}?profile=balanced"
        )

    run_ids = sorted(
        {
            str(item["valuation_run_id"])
            for item in valuations.values()
            if item.get("valuation_run_id")
        }
    )
    runs = {
        run_id: fetch_json(
            f"/api/v1/valuation-runs/{quote(run_id, safe=':')}"
        )
        for run_id in run_ids
    }

    write_json("rankings.json", rankings)
    write_json("valuations.json", valuations)
    write_json("runs.json", runs)
    write_json("instruments.json", instruments)
    print(f"exported {len(valuations)} valuations and {len(runs)} runs")


if __name__ == "__main__":
    main()
