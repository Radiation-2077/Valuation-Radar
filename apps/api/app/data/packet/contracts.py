from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

PROJECT_ROOT = Path(__file__).resolve().parents[5]
SCHEMA_DIR = PROJECT_ROOT / "schemas" / "valuation"


class PacketContractError(ValueError):
    pass


@lru_cache
def _validator(schema_name: str) -> Draft202012Validator:
    schema = json.loads(
        (SCHEMA_DIR / f"{schema_name}.json").read_text(encoding="utf-8")
    )
    return Draft202012Validator(schema, format_checker=FormatChecker())


def validate_contract(schema_name: str, payload: dict[str, Any]) -> None:
    error = next(iter(_validator(schema_name).iter_errors(payload)), None)
    if error is None:
        return
    location = ".".join(str(item) for item in error.absolute_path)
    prefix = f"{location}: " if location else ""
    raise PacketContractError(f"{schema_name}: {prefix}{error.message}")
