from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import httpx

from app.data.collectors.base import (
    HttpCapture,
    fetch_with_retries,
    looks_like_html,
)
from app.data.collectors.eastmoney import EastmoneyJsonCollector, EastmoneyReportBatch
from app.data.errors import ErrorCode
from app.data.policies import RetryPolicy, SnapshotLimits

EASTMONEY_OPERATIONS_URL = (
    "https://emweb.securities.eastmoney.com/PC_HSF10/"
    "OperationsRequired/PageAjax"
)
EASTMONEY_SURVEY_URL = (
    "https://emweb.securities.eastmoney.com/PC_HSF10/"
    "CompanySurvey/PageAjax"
)
EASTMONEY_MAINOP_REPORT = "RPT_F10_FN_MAINOP"
EASTMONEY_HEADERS = {"User-Agent": "Mozilla/5.0 ValuationRadar/0.1"}


@dataclass(frozen=True)
class BusinessPageBatch:
    kind: str
    adapter_id: str
    captures: tuple[HttpCapture, ...]
    payload: dict[str, Any]

    @property
    def capture(self) -> HttpCapture:
        return self.captures[-1]


@dataclass(frozen=True)
class EastmoneyBusinessReportSet:
    operations: BusinessPageBatch
    survey: BusinessPageBatch
    mainop: EastmoneyReportBatch

    @property
    def reports(self) -> tuple[
        BusinessPageBatch | EastmoneyReportBatch,
        ...,
    ]:
        return (self.operations, self.survey, self.mainop)


class EastmoneyBusinessAdapter:
    adapter_version = "1.0.0"

    def __init__(
        self,
        *,
        client: httpx.Client | None = None,
        limits: SnapshotLimits,
        retry_policy: RetryPolicy,
    ) -> None:
        self.client = client or httpx.Client(
            timeout=20,
            headers=EASTMONEY_HEADERS,
        )
        self.limits = limits
        self.retry_policy = retry_policy

    def fetch(self, security_code: str) -> EastmoneyBusinessReportSet:
        code = _eastmoney_security_id(security_code)
        operations = self._fetch_page(
            kind="operations",
            url=EASTMONEY_OPERATIONS_URL,
            adapter_id="eastmoney.business.operations",
            code=code,
            required_key="hxtc",
        )
        _require_operations_content(operations)
        survey = self._fetch_page(
            kind="survey",
            url=EASTMONEY_SURVEY_URL,
            adapter_id="eastmoney.business.survey",
            code=code,
            required_key="jbzl",
        )
        _require_survey_content(survey)
        mainop = EastmoneyJsonCollector(
            client=self.client,
            limits=self.limits,
            retry_policy=self.retry_policy,
        ).fetch_report(
            report_name=EASTMONEY_MAINOP_REPORT,
            security_code=security_code.split(".", 1)[0],
            sort_column="REPORT_DATE",
            adapter_id="eastmoney.business.mainop",
            page_size=100,
            required_fields=("REPORT_DATE", "ITEM_NAME", "MAINOP_TYPE"),
        )
        return EastmoneyBusinessReportSet(
            operations=operations,
            survey=survey,
            mainop=mainop,
        )

    def _fetch_page(
        self,
        *,
        kind: str,
        url: str,
        adapter_id: str,
        code: str,
        required_key: str,
    ) -> BusinessPageBatch:
        captures = fetch_with_retries(
            self.client,
            url=url,
            provider="eastmoney",
            adapter_id=adapter_id,
            adapter_version=self.adapter_version,
            limits=self.limits,
            retry_policy=self.retry_policy,
            params={"code": code},
            headers=EASTMONEY_HEADERS,
        )
        capture = captures[-1]
        payload: dict[str, Any] = {}
        if capture.error_code is None:
            payload = _parse_page_payload(
                capture,
                required_key=required_key,
            )
        return BusinessPageBatch(
            kind=kind,
            adapter_id=adapter_id,
            captures=tuple(captures),
            payload=payload,
        )


def _parse_page_payload(
    capture: HttpCapture,
    *,
    required_key: str,
) -> dict[str, Any]:
    if capture.body is None:
        capture.mark_invalid(ErrorCode.EMPTY_RESPONSE, "empty Eastmoney response")
        return {}
    if looks_like_html(capture.body):
        capture.mark_invalid(
            ErrorCode.HTML_ERROR_PAGE,
            "Eastmoney returned an HTML page instead of JSON",
        )
        return {}
    try:
        payload = json.loads(capture.body.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        capture.mark_invalid(
            ErrorCode.CONTENT_DECODE_ERROR,
            f"invalid Eastmoney JSON: {exc}",
        )
        return {}
    rows = payload.get(required_key) if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not rows:
        capture.mark_invalid(
            ErrorCode.RESPONSE_SCHEMA_CHANGED,
            f"Eastmoney response contains no {required_key} rows",
        )
        return {}
    if not all(isinstance(row, dict) for row in rows):
        capture.mark_invalid(
            ErrorCode.RESPONSE_SCHEMA_CHANGED,
            f"Eastmoney {required_key} rows must be objects",
        )
        return {}
    capture.observed_at = capture.finished_at.date()
    capture.available_at = capture.finished_at.date()
    capture.available_at_basis = "fetched_at"
    capture.validation_passed = True
    capture.metadata["parser_version"] = (
        f"{capture.adapter_id}.{capture.adapter_version}"
    )
    return payload


def _eastmoney_security_id(security_code: str) -> str:
    value = security_code.strip().upper()
    if "." in value:
        code, suffix = value.split(".", 1)
        if suffix in {"SH", "SS"}:
            return f"SH{code}"
        if suffix in {"SZ"}:
            return f"SZ{code}"
        if suffix in {"BJ"}:
            return f"BJ{code}"
    code = value
    if code.startswith(("SH", "SZ", "BJ")):
        return code
    if code.startswith(("6", "9")):
        return f"SH{code}"
    if code.startswith(("0", "2", "3")):
        return f"SZ{code}"
    return f"BJ{code}"


def _require_operations_content(report: BusinessPageBatch) -> None:
    if report.capture.error_code is not None:
        return
    rows = report.payload.get("hxtc") or []
    classes = {
        str(row.get("KEY_CLASSIF") or "")
        for row in rows
        if isinstance(row, dict)
    }
    required = {"主营业务", "核心竞争力"}
    if not required.issubset(classes):
        missing = "、".join(sorted(required - classes))
        report.capture.mark_invalid(
            ErrorCode.RESPONSE_SCHEMA_CHANGED,
            f"Eastmoney business profile is missing: {missing}",
        )


def _require_survey_content(report: BusinessPageBatch) -> None:
    if report.capture.error_code is not None:
        return
    rows = report.payload.get("jbzl") or []
    row = rows[0] if rows and isinstance(rows[0], dict) else {}
    if not any(
        str(row.get(field) or "").strip()
        for field in ("ORG_PROFILE", "BUSINESS_SCOPE")
    ):
        report.capture.mark_invalid(
            ErrorCode.RESPONSE_SCHEMA_CHANGED,
            "Eastmoney company survey has no profile or business scope",
        )
