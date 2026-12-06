from __future__ import annotations

from types import SimpleNamespace

from app.models import FactObservation, MacroObservation
from app.services.evidence_text import EvidenceTextFormatter


class FakeSession:
    def __init__(self) -> None:
        self.records = {
            FactObservation: {
                628: SimpleNamespace(
                    metric_code="roe_ttm",
                    numeric_value=11.470954778695393,
                    unit="%",
                    text_value=None,
                ),
                1064: SimpleNamespace(
                    metric_code="net_interest_margin",
                    numeric_value=1.82,
                    unit="%",
                    text_value=None,
                ),
                1224: SimpleNamespace(
                    metric_code="credit_cost",
                    numeric_value=0.72,
                    unit="%",
                    text_value=None,
                ),
            },
            MacroObservation: {
                10: SimpleNamespace(key="rf_cny", value=1.5626, unit="%"),
            },
        }

    def get(self, model: object, item_id: int) -> object | None:
        return self.records.get(model, {}).get(item_id)  # type: ignore[arg-type]


def test_evidence_text_formats_refs_as_human_metrics_and_values() -> None:
    formatter = EvidenceTextFormatter(FakeSession())  # type: ignore[arg-type]

    result = formatter.text(
        "银行业（成熟期；盈利受净息差和信用成本驱动，"
        "证据：fact:1064、fact:1224、fact:628）处于成熟期。"
    )

    assert result == (
        "银行业（成熟期；盈利受净息差和信用成本驱动，"
        "依据：净息差 1.82%、信用成本 0.72%、TTM ROE 11.47%）处于成熟期。"
    )
    assert "fact:" not in result


def test_evidence_text_removes_unresolved_internal_refs() -> None:
    formatter = EvidenceTextFormatter(FakeSession())  # type: ignore[arg-type]

    assert formatter.text("风险（证据：fact:999、attempt:1）") == "风险"
    assert formatter.text("利率假设（macro:10）") == (
        "利率假设（中国 10 年期国债收益率 1.56%）"
    )


def test_evidence_payload_keeps_audit_refs_but_formats_visible_text() -> None:
    formatter = EvidenceTextFormatter(FakeSession())  # type: ignore[arg-type]
    payload = {
        "type": "paragraph",
        "text": "驱动因素：fact:1064",
        "refs": ["fact:1064", "attempt:2"],
    }

    assert formatter.payload(payload) == {
        "type": "paragraph",
        "text": "驱动因素：净息差 1.82%",
        "refs": ["fact:1064", "attempt:2"],
    }
