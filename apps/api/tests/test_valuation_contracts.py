from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker

PROJECT_ROOT = Path(__file__).resolve().parents[3]
SCHEMA_DIR = PROJECT_ROOT / "schemas" / "valuation"
FIXTURE_DIR = PROJECT_ROOT / "apps" / "api" / "tests" / "fixtures" / "valuation"

SCHEMA_NAMES = {
    "fact_observation_v1",
    "source_snapshot_v1",
    "source_fetch_attempt_v1",
    "collection_result_v1",
    "metric_collection_policy_v1",
    "run_manifest_v1",
    "validation_report_v1",
    "llm_task_blocked_v1",
    "llm_task_result_v1",
    "asset_classification_v1",
    "valuation_packet_v1",
    "valuation_packet_summary_v1",
    "change_set_v1",
    "context_manifest_v1",
    "llm_judgment_v1",
    "llm_judgment_patch_v1",
    "llm_usage_v1",
    "explanation_v1",
    "model_result_v1",
    "calculation_trace_v1",
    "card_assembly_input_v1",
    "publication_bundle_v1",
}

FIXTURE_SCHEMAS = {
    "fact_observation": "fact_observation_v1",
    "source_snapshot": "source_snapshot_v1",
    "source_attempt_accepted": "source_fetch_attempt_v1",
    "source_attempt_html_error": "source_fetch_attempt_v1",
    "source_attempt_empty_response": "source_fetch_attempt_v1",
    "source_attempt_schema_change": "source_fetch_attempt_v1",
    "collection_accepted_fallback": "collection_result_v1",
    "collection_blocked_stale_quote": "collection_result_v1",
    "collection_blocked_conflict": "collection_result_v1",
    "collection_blocked_parse_failures": "collection_result_v1",
    "collection_blocked_partial_batch": "collection_result_v1",
    "metric_policy_quote": "metric_collection_policy_v1",
    "run_manifest_blocked": "run_manifest_v1",
    "run_manifest_accepted": "run_manifest_v1",
    "validation_report_failed": "validation_report_v1",
    "llm_task_blocked": "llm_task_blocked_v1",
    "llm_task_result": "llm_task_result_v1",
    "financial_packet": "valuation_packet_v1",
    "cyclical_packet": "valuation_packet_v1",
    "etf_packet": "valuation_packet_v1",
    "ah_packet": "valuation_packet_v1",
    "change_set_pre_model": "change_set_v1",
    "change_set_final": "change_set_v1",
    "context_manifest": "context_manifest_v1",
    "llm_judgment": "llm_judgment_v1",
    "llm_judgment_patch": "llm_judgment_patch_v1",
    "model_result": "model_result_v1",
    "calculation_trace": "calculation_trace_v1",
    "publication_bundle": "publication_bundle_v1",
}

PACKET_FIXTURES = {
    "financial": "financial_packet",
    "cyclical": "cyclical_packet",
    "etf": "etf_packet",
    "a_and_h": "ah_packet",
}


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def load_schema(name: str) -> dict[str, Any]:
    return load_json(SCHEMA_DIR / f"{name}.json")


def validator(name: str) -> Draft202012Validator:
    return Draft202012Validator(
        load_schema(name),
        format_checker=FormatChecker(),
    )


def load_fixture(name: str) -> dict[str, Any]:
    return load_json(FIXTURE_DIR / f"{name}.json")


def errors_for(name: str, payload: dict[str, Any]) -> list[Any]:
    return list(validator(name).iter_errors(payload))


def summarize_packet(packet: dict[str, Any]) -> dict[str, Any]:
    """Test-only reference reducer; runtime packet building is a later WP."""
    return {
        "schema_version": "1.0",
        "packet_sha256": packet["packet_sha256"],
        "summary_sha256": "sha256:summary-fixture",
        "instrument": {
            "name": packet["instrument"]["name"],
            "asset_type": packet["instrument"]["asset_type"],
            "codes": dict(packet["codes"]),
        },
        "as_of": packet["as_of"],
        "data_quality": {
            "status": packet["data_quality"]["status"],
            "warnings": list(packet["data_quality"]["warnings"]),
        },
        "path_candidates": [
            {
                "path": candidate["path"],
                "score": candidate["score"],
                "reason": candidate["reasons"][0],
            }
            for candidate in packet["path_candidates"]
        ],
        "key_metrics": [
            {
                "metric_id": metric["metric_id"],
                "value": metric["value"],
                "unit": metric["unit"],
                "as_of": metric["as_of"],
            }
            for metric in packet["derived_metrics"]
        ],
        "evidence_index": [
            {
                "ref": fact["fact_id"],
                "label": fact["metric_code"],
                "source_id": fact["source_snapshot_id"],
            }
            for fact in packet["facts"]
        ],
        "changed_since_previous": [],
    }


def test_all_contract_schemas_are_valid_draft_2020_12() -> None:
    actual = {path.stem for path in SCHEMA_DIR.glob("*.json")}
    assert actual == SCHEMA_NAMES

    for name in sorted(SCHEMA_NAMES):
        Draft202012Validator.check_schema(load_schema(name))


@pytest.mark.parametrize(("fixture_name", "schema_name"), sorted(FIXTURE_SCHEMAS.items()))
def test_contract_fixtures_validate(fixture_name: str, schema_name: str) -> None:
    assert errors_for(schema_name, load_fixture(fixture_name)) == []


@pytest.mark.parametrize(("path_name", "fixture_name"), sorted(PACKET_FIXTURES.items()))
def test_packet_fixtures_cover_all_paths_and_generate_summaries(
    path_name: str,
    fixture_name: str,
) -> None:
    packet = load_fixture(fixture_name)
    assert packet["fixture_provenance"] == "synthetic"
    assert packet["path_candidates"][0]["path"] == (
        "financial" if path_name == "a_and_h" else path_name
    )

    summary = summarize_packet(packet)
    assert errors_for("valuation_packet_summary_v1", summary) == []
    assert summary["packet_sha256"] == packet["packet_sha256"]
    assert summary["instrument"]["name"] == packet["instrument"]["name"]
    assert len(summary["key_metrics"]) == len(packet["derived_metrics"])


def test_financial_lineage_is_closed_across_core_artifacts() -> None:
    packet = load_fixture("financial_packet")
    run_manifest = load_fixture("run_manifest_accepted")
    judgment = load_fixture("llm_judgment")
    model_result = load_fixture("model_result")
    trace = load_fixture("calculation_trace")
    bundle = load_fixture("publication_bundle")

    assert run_manifest["run_id"] == packet["run_id"]
    assert run_manifest["packet_sha256"] == packet["packet_sha256"]
    assert judgment["packet_sha256"] == packet["packet_sha256"]
    assert model_result["run_id"] == packet["run_id"]
    assert trace["run_id"] == packet["run_id"]
    assert bundle["run_id"] == packet["run_id"]
    assert bundle["files"]["valuation_packet"]["sha256"] == packet["packet_sha256"]

    node_ids = {node["node_id"] for node in trace["models"][0]["nodes"]}
    assert {node["node_id"] for node in model_result["nodes"]} <= node_ids


def test_packet_rejects_blocked_quality_status() -> None:
    packet = copy.deepcopy(load_fixture("financial_packet"))
    packet["data_quality"]["status"] = "blocked"
    assert errors_for("valuation_packet_v1", packet)


def test_collection_accepted_fixture_records_fallback_and_crosscheck() -> None:
    result = load_fixture("collection_accepted_fallback")
    assert result["status"] == "accepted"
    assert result["blocking_errors"] == []
    assert result["used_fallbacks"][0]["primary"] == "tencent.quote"
    assert result["used_fallbacks"][0]["used"] == "sina.quote"
    assert result["crosschecks"][0]["status"] == "passed"


def test_collection_blocked_stale_quote_cannot_be_promoted_to_packet() -> None:
    result = load_fixture("collection_blocked_stale_quote")
    assert result["status"] == "blocked"
    assert result["accepted_fact_ids"] == []
    assert result["blocking_errors"][0]["error_code"] == "source_timeout"

    packet = copy.deepcopy(load_fixture("financial_packet"))
    packet["run_id"] = result["run_id"]
    packet["collection_result_sha256"] = result["collection_result_sha256"]
    assert errors_for("valuation_packet_v1", packet) == []
    assert result["status"] != "accepted"


def test_source_conflict_blocks_collection() -> None:
    result = load_fixture("collection_blocked_conflict")
    assert result["status"] == "blocked"
    assert result["crosschecks"][0]["status"] == "failed"
    assert result["blocking_errors"][0]["error_code"] == "source_conflict"


def test_parse_failures_keep_invalid_snapshots_but_produce_no_facts() -> None:
    result = load_fixture("collection_blocked_parse_failures")
    assert result["status"] == "blocked"
    assert result["accepted_fact_ids"] == []
    assert {error["error_code"] for error in result["blocking_errors"]} == {
        "empty_response",
        "html_error_page",
        "response_schema_changed",
    }


def test_partial_batch_blocks_whole_instrument_run() -> None:
    result = load_fixture("collection_blocked_partial_batch")
    assert result["status"] == "blocked"
    assert result["accepted_fact_ids"] == ["fact:ah-price-a"]
    assert result["blocking_errors"][0]["error_code"] == "incomplete_batch"
    assert result["blocking_errors"][0]["market"] == "H"


def test_accepted_attempt_requires_empty_error_fields() -> None:
    attempt = copy.deepcopy(load_fixture("source_attempt_accepted"))
    attempt["error_code"] = "source_timeout"
    assert errors_for("source_fetch_attempt_v1", attempt)


def test_html_error_attempt_preserves_invalid_snapshot_reference() -> None:
    attempt = load_fixture("source_attempt_html_error")
    assert attempt["outcome"] == "invalid_content"
    assert attempt["error_code"] == "html_error_page"
    assert attempt["snapshot_id"]


def test_metric_policy_includes_storage_limits_and_freshness() -> None:
    policy = load_fixture("metric_policy_quote")
    limits = policy["limits"]
    assert limits["max_response_bytes"] > 0
    assert limits["max_decompressed_bytes"] > 0
    assert limits["max_total_run_snapshot_bytes"] > 0
    assert policy["freshness"]["current_run_required"] is True

    policy["limits"]["max_response_bytes"] = 0
    assert errors_for("metric_collection_policy_v1", policy)


def test_change_set_freezes_two_phase_llm_decisions() -> None:
    pre_model = load_fixture("change_set_pre_model")
    final = load_fixture("change_set_final")
    assert pre_model["phase"] == "pre_model"
    assert pre_model["requires_narrative_refresh"] is None
    assert final["phase"] == "final"
    assert isinstance(final["requires_narrative_refresh"], bool)

    by_type = {change["change_type"]: change for change in final["changes"]}
    assert by_type["price_changed"]["requires_judgment_llm"] is False
    assert by_type["new_financial_period"]["requires_judgment_llm"] is True
    assert by_type["model_version_changed"]["requires_narrative_refresh"] is False


def test_pre_model_change_set_rejects_narrative_decision() -> None:
    change_set = copy.deepcopy(load_fixture("change_set_pre_model"))
    change_set["requires_narrative_refresh"] = True
    assert errors_for("change_set_v1", change_set)


def test_publication_bundle_rejects_path_traversal() -> None:
    bundle = copy.deepcopy(load_fixture("publication_bundle"))
    bundle["files"]["card"]["path"] = "../card.json"
    assert errors_for("publication_bundle_v1", bundle)


def test_llm_task_blocked_has_no_fake_judgment_payload() -> None:
    blocked = load_fixture("llm_task_blocked")
    assert "path_decision" not in blocked
    assert "assumptions" not in blocked
    assert blocked["status"] == "blocked"
