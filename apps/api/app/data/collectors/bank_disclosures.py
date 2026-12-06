from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx
import pymupdf

from app.data.collectors.base import (
    HttpCapture,
    fetch_with_retries,
    looks_like_html,
)
from app.data.errors import ErrorCode
from app.data.policies import RetryPolicy, SnapshotLimits

ANNOUNCEMENT_URL = "https://np-anotice-stock.eastmoney.com/api/security/ann"
HEADERS = {"User-Agent": "Mozilla/5.0 ValuationRadar/0.1"}

REPORT_PATTERNS = (
    ("quarter", re.compile(r"(?P<year>\d{4})年第三季度报告")),
    (
        "interim",
        re.compile(r"(?P<year>\d{4})年半年度报告(?!摘要)"),
    ),
    ("annual_summary", re.compile(r"(?P<year>\d{4})年度报告摘要")),
)

PdfTextExtractor = Callable[[bytes], str]


@dataclass(frozen=True)
class BankDisclosureReport:
    kind: str
    year: int
    title: str
    article_code: str
    notice_date: date
    period_end: date
    pdf_url: str
    text: str
    captures: tuple[HttpCapture, ...]

    @property
    def pdf_capture(self) -> HttpCapture:
        return self.captures[-1]


@dataclass(frozen=True)
class BankDisclosureReportSet:
    listing_captures: tuple[HttpCapture, ...]
    reports: tuple[BankDisclosureReport, ...]


class EastmoneyBankDisclosureAdapter:
    provider = "eastmoney"
    adapter_version = "1.0.0"

    def __init__(
        self,
        *,
        client: httpx.Client | None = None,
        limits: SnapshotLimits,
        retry_policy: RetryPolicy,
        extract_pdf_text: PdfTextExtractor | None = None,
    ) -> None:
        self.client = client or httpx.Client(timeout=30, headers=HEADERS)
        self.limits = limits
        self.retry_policy = retry_policy
        self.extract_pdf_text = extract_pdf_text or _extract_pdf_text

    def fetch(self, security_code: str) -> BankDisclosureReportSet:
        listing_captures = fetch_with_retries(
            self.client,
            url=ANNOUNCEMENT_URL,
            provider=self.provider,
            adapter_id="eastmoney.bank_disclosures.announcements",
            adapter_version=self.adapter_version,
            limits=self.limits,
            retry_policy=self.retry_policy,
            params={
                "sr": "-1",
                "page_size": "100",
                "page_index": "1",
                "ann_type": "A",
                "client_source": "web",
                "stock_list": security_code,
            },
            headers=HEADERS,
        )
        listing_capture = listing_captures[-1]
        announcements = _announcement_rows(listing_capture)
        selected = _select_latest_reports(announcements)
        reports: list[BankDisclosureReport] = []
        for kind, year, item in selected:
            report = self._fetch_report(kind=kind, year=year, item=item)
            if report is not None:
                reports.append(report)
        return BankDisclosureReportSet(
            listing_captures=tuple(listing_captures),
            reports=tuple(reports),
        )

    def _fetch_report(
        self,
        *,
        kind: str,
        year: int,
        item: dict[str, Any],
    ) -> BankDisclosureReport | None:
        article_code = str(item["art_code"])
        pdf_url = (
            "https://pdf.dfcfw.com/pdf/"
            f"H2_{article_code}_1.pdf"
        )

        pdf_captures = fetch_with_retries(
            self.client,
            url=pdf_url,
            provider=self.provider,
            adapter_id=f"eastmoney.bank_disclosures.{kind}.pdf",
            adapter_version=self.adapter_version,
            limits=self.limits,
            retry_policy=self.retry_policy,
            headers=HEADERS,
        )
        pdf_capture = pdf_captures[-1]
        if pdf_capture.error_code is not None or pdf_capture.body is None:
            return None
        try:
            text = self.extract_pdf_text(pdf_capture.body)
        except Exception as exc:
            pdf_capture.mark_invalid(
                ErrorCode.RESPONSE_SCHEMA_CHANGED,
                f"cannot extract bank disclosure PDF text: {exc}",
            )
            return None
        if len(text.strip()) < 500:
            pdf_capture.mark_invalid(
                ErrorCode.RESPONSE_SCHEMA_CHANGED,
                "bank disclosure PDF text is unexpectedly short",
            )
            return None

        notice_date = _date_value(item.get("notice_date"))
        period_end = _period_end(kind, year)
        pdf_capture.observed_at = period_end
        pdf_capture.available_at = notice_date
        pdf_capture.available_at_basis = "notice_date"
        pdf_capture.validation_passed = True
        pdf_capture.metadata.update(
            {
                "parser_version": "eastmoney.bank_disclosures.1.0.0",
                "article_code": article_code,
                "title": str(item.get("title") or ""),
                "report_kind": kind,
            }
        )
        return BankDisclosureReport(
            kind=kind,
            year=year,
            title=str(item.get("title") or ""),
            article_code=article_code,
            notice_date=notice_date,
            period_end=period_end,
            pdf_url=pdf_url,
            text=text,
            captures=tuple(pdf_captures),
        )


def _announcement_rows(capture: HttpCapture) -> tuple[dict[str, Any], ...]:
    payload = _json_payload(capture, require_success=False)
    data = payload.get("data")
    rows = data.get("list") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        capture.mark_invalid(
            ErrorCode.RESPONSE_SCHEMA_CHANGED,
            "Eastmoney announcement list is missing data.list",
        )
        return ()
    items = tuple(row for row in rows if isinstance(row, dict))
    if len(items) != len(rows):
        capture.mark_invalid(
            ErrorCode.RESPONSE_SCHEMA_CHANGED,
            "Eastmoney announcement rows must be objects",
        )
        return ()
    capture.validation_passed = True
    return items


def _json_payload(
    capture: HttpCapture,
    *,
    require_success: bool,
) -> dict[str, Any]:
    if capture.body is None:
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
    if not isinstance(payload, dict):
        capture.mark_invalid(
            ErrorCode.RESPONSE_SCHEMA_CHANGED,
            "Eastmoney response must be an object",
        )
        return {}
    success = payload.get("success")
    if require_success and success not in (True, 1):
        capture.mark_invalid(
            ErrorCode.RESPONSE_SCHEMA_CHANGED,
            "Eastmoney response envelope is not successful",
        )
        return {}
    return payload


def _select_latest_reports(
    announcements: tuple[dict[str, Any], ...],
) -> list[tuple[str, int, dict[str, Any]]]:
    selected: list[tuple[str, int, dict[str, Any]]] = []
    for kind, pattern in REPORT_PATTERNS:
        candidates: list[tuple[int, date, dict[str, Any]]] = []
        for item in announcements:
            title = str(item.get("title") or "")
            match = pattern.search(title)
            if match is None:
                continue
            try:
                year = int(match.group("year"))
                notice_date = _date_value(item.get("notice_date"))
            except (TypeError, ValueError):
                continue
            candidates.append((year, notice_date, item))
        if not candidates:
            continue
        year, _notice_date, item = max(
            candidates,
            key=lambda value: (value[0], value[1]),
        )
        selected.append((kind, year, item))
    return selected


def _period_end(kind: str, year: int) -> date:
    if kind == "quarter":
        return date(year, 9, 30)
    if kind == "interim":
        return date(year, 6, 30)
    return date(year, 12, 31)


def _date_value(value: object) -> date:
    if not isinstance(value, str):
        raise ValueError("announcement notice date is missing")
    return date.fromisoformat(value[:10])


def _extract_pdf_text(body: bytes) -> str:
    document = pymupdf.open(stream=body, filetype="pdf")
    try:
        return "\n".join(
            document.load_page(index).get_text()
            for index in range(document.page_count)
        )
    finally:
        document.close()
