from __future__ import annotations

import copy
import json
from datetime import date
from pathlib import Path

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.data.business_ingest import ingest_eastmoney_business
from app.data.collectors.business import EastmoneyBusinessAdapter
from app.data.packet.builder import _summary_evidence_facts, summarize_packet
from app.data.packet.requirements import missing_business_metrics
from app.data.policies import RetryPolicy, SnapshotLimits
from app.db.base import Base
from app.llm.change_detector import detect_packet_changes
from app.llm.context import build_judgment_context
from app.llm.judgment import JudgmentValidationError, validate_judgment
from app.models import Instrument, Listing

FIXTURES = Path(__file__).parent / "fixtures" / "valuation"
LIMITS = SnapshotLimits(
    max_response_bytes=2_097_152,
    max_decompressed_bytes=2_097_152,
    max_total_run_snapshot_bytes=8_388_608,
    snapshot_snippet_bytes=8192,
    snapshot_retention_days=365,
)
RETRY = RetryPolicy(max_attempts=1, backoff_seconds=(0,))


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def test_business_ingestion_collects_profile_segments_and_moat(
    tmp_path: Path,
) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'business.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        instrument = Instrument(
            name="福耀玻璃",
            asset_type="stock",
            industry="汽车零部件",
        )
        instrument.listings = [
            Listing(market="A", code="600660.SH", currency="CNY")
        ]
        session.add(instrument)
        session.commit()

        result = ingest_eastmoney_business(
            session,
            storage_root=tmp_path,
            instrument_id=instrument.id,
            security_code="600660",
            run_id="run:business",
            market="A",
            as_of=date(2026, 12, 6),
            limits=LIMITS,
            retry_policy=RETRY,
            adapter=EastmoneyBusinessAdapter(
                client=business_client(),
                limits=LIMITS,
                retry_policy=RETRY,
            ),
        )

        assert result.status == "accepted"
        facts = {fact.metric_code: fact for fact in result.facts}
        assert {
            "company.profile",
            "business.main_business",
            "business.competitive_advantage",
            "business.segment_mix",
        }.issubset(facts)
        assert "汽车安全玻璃" in (facts["business.main_business"].text_value or "")
        assert "客户认证" in (
            facts["business.competitive_advantage"].text_value or ""
        )
        assert "占主营业务收入" in (
            facts["business.segment_mix"].text_value or ""
        )


def test_business_evidence_is_prioritized_and_changes_require_refresh() -> None:
    packet = load_fixture("financial_packet")
    business = copy.deepcopy(packet["facts"][0])
    business.update(
        {
            "fact_id": "fact:business-main",
            "metric_code": "business.main_business",
            "period_type": "point_in_time",
            "value": "公司向整车客户和售后市场提供汽车玻璃产品。",
            "unit": "text",
        }
    )
    packet["facts"].append(business)

    assert _summary_evidence_facts(packet["facts"])[0]["metric_code"] == (
        "business.main_business"
    )

    current = copy.deepcopy(packet)
    current["packet_sha256"] = "sha256:with-business"
    change_set = detect_packet_changes(
        load_fixture("financial_packet"),
        current,
    )
    change = next(
        item
        for item in change_set["changes"]
        if item["change_type"] == "industry_evidence_changed"
    )
    assert change["affected_metrics"] == ["business.main_business"]
    assert "business" in change["affected_sections"]
    assert change["requires_judgment_llm"] is True


def test_business_fact_text_is_inlined_into_judgment_context() -> None:
    packet = load_fixture("financial_packet")
    business = copy.deepcopy(packet["facts"][0])
    business.update(
        {
            "fact_id": "fact:business-main",
            "metric_code": "business.main_business",
            "period_type": "point_in_time",
            "value": "公司向整车客户提供汽车安全玻璃，并以售后替换市场补充收入。",
            "unit": "text",
        }
    )
    packet["facts"].append(business)
    summary = summarize_packet(packet)
    context = build_judgment_context(
        packet_summary=summary,
        pre_model_change_set=detect_packet_changes(None, packet),
        evidence_by_ref={
            fact["fact_id"]: fact
            for fact in packet["facts"]
        },
    )

    assert "提供汽车安全玻璃" in context.prompt


def test_missing_business_evidence_blocks_candidate_card() -> None:
    assert missing_business_metrics(load_fixture("financial_packet")) == [
        "business.competitive_advantage",
        "business.main_business",
        "company.profile",
    ]


def test_business_conclusion_cannot_be_an_uncertainty_placeholder() -> None:
    packet_summary = summarize_packet(load_fixture("financial_packet"))
    judgment = load_fixture("llm_judgment")
    judgment["business_analysis"]["business"] = (
        "公司业务信息不足，无法判断具体经营模式和收入来源。"
    )
    allowed_registry = {
        "pb_roe": {
            "version": "1.0.0",
            "paths": ["financial"],
            "required_inputs": ["roe"],
            "output_keys": ["fair_pb"],
            "formula_id": "pb_roe.v1",
            "latex": "$PB=ROE/r$",
        }
    }

    with pytest.raises(
        JudgmentValidationError,
        match="cannot present '信息不足'",
    ):
        validate_judgment(
            judgment,
            packet_summary=packet_summary,
            allowed_model_registry=allowed_registry,
        )


def business_client() -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/OperationsRequired/PageAjax"):
            payload = {
                "hxtc": [
                    {
                        "KEYWORD": "汽车玻璃及汽车饰件全解决方案",
                        "KEY_CLASSIF": "主营业务",
                        "MAINPOINT_CONTENT": (
                            "公司面向整车客户和汽车售后市场提供汽车安全玻璃、"
                            "汽车饰件及相关系统解决方案，通过产品设计、制造和销售取得收入。"
                        ),
                    },
                    {
                        "KEYWORD": "系统化产业优势和客户认证",
                        "KEY_CLASSIF": "核心竞争力",
                        "MAINPOINT_CONTENT": (
                            "公司通过全球产能布局、垂直一体化、长期客户认证和"
                            "研发制造协同形成成本、交付与质量优势。"
                        ),
                    },
                ]
            }
        elif request.url.path.endswith("/CompanySurvey/PageAjax"):
            payload = {
                "jbzl": [
                    {
                        "ORG_PROFILE": (
                            "公司主营汽车安全玻璃及汽车饰件，服务全球整车厂和售后市场。"
                        ),
                        "BUSINESS_SCOPE": "汽车玻璃、汽车饰件及相关产品的生产和销售。",
                        "EM2016": "交运设备-汽车-汽车零部件",
                    }
                ]
            }
        else:
            payload = {
                "success": True,
                "result": {
                    "data": [
                        {
                            "REPORT_DATE": "2026-06-30 00:00:00",
                            "MAINOP_TYPE": "2",
                            "ITEM_NAME": "汽车玻璃",
                            "MAIN_BUSINESS_INCOME": 20_000_000_000,
                            "MBI_RATIO": 0.85,
                            "GROSS_RPOFIT_RATIO": 0.36,
                        },
                        {
                            "REPORT_DATE": "2026-06-30 00:00:00",
                            "MAINOP_TYPE": "3",
                            "ITEM_NAME": "国内",
                            "MAIN_BUSINESS_INCOME": 12_000_000_000,
                            "MBI_RATIO": 0.51,
                            "GROSS_RPOFIT_RATIO": 0.38,
                        },
                    ]
                },
            }
        return httpx.Response(
            200,
            content=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"content-type": "application/json"},
        )

    return httpx.Client(transport=httpx.MockTransport(handler))
