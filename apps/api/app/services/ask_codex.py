from __future__ import annotations

import json
import re
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from app.llm.deepseek_chat import (
    ChatExecutor,
    DeepSeekChatError,
    build_chat_messages,
)
from app.llm.explain_executor import ExplanationExecutor
from app.models import (
    AskCodexConversation,
    AskCodexMessage,
    Instrument,
    Listing,
    ValuationReport,
    ValuationRun,
)
from app.services.explain import (
    ExplanationBlocked,
    ExplanationExecutionError,
    build_explanation_context,
    explanation_content_blocks,
    public_explanation_text,
    retrieval_metric_codes,
    run_explanation,
)
from app.valuation.engine import sha256_json


class AskCodexNotFound(LookupError):
    pass


@dataclass(frozen=True)
class AskCodexResult:
    conversation: AskCodexConversation
    messages: tuple[AskCodexMessage, ...]


@dataclass(frozen=True)
class AskCodexStreamEvent:
    kind: str
    text: str = ""
    result: AskCodexResult | None = None


def create_conversation(
    session: Session,
    *,
    instrument_id: int,
    valuation_run_id: str,
    title: str | None,
) -> AskCodexConversation:
    instrument = session.get(Instrument, instrument_id)
    if instrument is None:
        raise AskCodexNotFound("instrument does not exist")
    run = _published_run_for_instrument(
        session,
        instrument_id=instrument_id,
        run_id=valuation_run_id,
    )
    now = datetime.now(UTC).replace(tzinfo=None)
    conversation = AskCodexConversation(
        instrument_id=instrument_id,
        title=(title or f"{instrument.name} · 估值解释")[:120],
        latest_run_id=run.id,
        status="active",
        created_at=now,
        updated_at=now,
    )
    session.add(conversation)
    session.flush()
    return conversation


def list_conversations(
    session: Session,
    *,
    instrument_id: int,
) -> list[AskCodexConversation]:
    if session.get(Instrument, instrument_id) is None:
        raise AskCodexNotFound("instrument does not exist")
    return list(
        session.scalars(
            select(AskCodexConversation)
            .where(
                AskCodexConversation.instrument_id == instrument_id,
                AskCodexConversation.status == "active",
                AskCodexConversation.deleted_at.is_(None),
            )
            .order_by(
                AskCodexConversation.updated_at.desc(),
                AskCodexConversation.id.desc(),
            )
        ).all()
    )


def get_conversation(
    session: Session,
    *,
    instrument_id: int,
    conversation_id: int,
) -> AskCodexConversation:
    conversation = session.scalar(
        select(AskCodexConversation)
        .where(
            AskCodexConversation.id == conversation_id,
            AskCodexConversation.instrument_id == instrument_id,
        )
        .options(selectinload(AskCodexConversation.messages))
    )
    if (
        conversation is None
        or conversation.status != "active"
        or conversation.deleted_at is not None
    ):
        raise AskCodexNotFound("conversation does not exist")
    return conversation


def delete_conversation(
    session: Session,
    *,
    instrument_id: int,
    conversation_id: int,
) -> AskCodexConversation:
    conversation = get_conversation(
        session,
        instrument_id=instrument_id,
        conversation_id=conversation_id,
    )
    now = datetime.now(UTC).replace(tzinfo=None)
    conversation.status = "deleted"
    conversation.deleted_at = now
    conversation.updated_at = now
    session.commit()
    return conversation


def rewind_conversation(
    session: Session,
    *,
    instrument_id: int,
    conversation_id: int,
    message_id: int,
) -> None:
    conversation = get_conversation(
        session,
        instrument_id=instrument_id,
        conversation_id=conversation_id,
    )
    message = session.get(AskCodexMessage, message_id)
    if message is None or message.conversation_id != conversation.id:
        raise AskCodexNotFound("message does not belong to this conversation")
    if message.role != "user":
        raise ValueError("only user messages can be regenerated")
    session.execute(
        delete(AskCodexMessage).where(
            AskCodexMessage.conversation_id == conversation.id,
            AskCodexMessage.id >= message_id,
        )
    )
    conversation.updated_at = datetime.now(UTC).replace(tzinfo=None)
    session.commit()


def ask_codex(
    session: Session,
    *,
    storage_root: Path,
    instrument_id: int,
    conversation_id: int,
    question: str,
    valuation_run_id: str,
    selected_refs: list[str],
    mode_hint: str | None,
    executor: ExplanationExecutor,
    model_name: str = "codex",
    model_version: str = "",
    max_input_tokens: int = 12_000,
) -> AskCodexResult:
    conversation = get_conversation(
        session,
        instrument_id=instrument_id,
        conversation_id=conversation_id,
    )
    run = _published_run_for_instrument(
        session,
        instrument_id=instrument_id,
        run_id=valuation_run_id,
    )
    user_message = AskCodexMessage(
        conversation_id=conversation.id,
        role="user",
        content_blocks_json=[{"type": "paragraph", "text": question}],
        valuation_run_id=run.id,
        selected_ref=selected_refs[0] if selected_refs else "",
        explanation_modes_json=[mode_hint] if mode_hint else [],
        grounding_status="",
        skill_name="",
        skill_version="",
        context_manifest_path="",
        context_manifest_sha256="",
        prompt_sha256="",
        explanation_sha256="",
        model_name="",
        model_version="",
        input_tokens=0,
        output_tokens=0,
        status="completed",
        error_code=None,
    )
    session.add(user_message)
    session.flush()
    history = _conversation_history(conversation.messages, excluding_id=user_message.id)
    try:
        context = build_explanation_context(
            session,
            storage_root=storage_root,
            instrument_id=instrument_id,
            run_id=valuation_run_id,
            question=question,
            selected_refs=selected_refs,
            mode_hint=mode_hint,
            conversation_context=history,
            max_input_tokens=max_input_tokens,
        )
        result = run_explanation(
            context=context,
            executor=executor,
            model_name=model_name,
            model_version=model_version,
        )
        explanation = result.explanation
        assistant = AskCodexMessage(
            conversation_id=conversation.id,
            role="assistant",
            content_blocks_json=explanation_content_blocks(explanation),
            valuation_run_id=run.id,
            selected_ref=",".join(explanation["selected_refs"]),
            explanation_modes_json=list(explanation["modes"]),
            grounding_status=explanation["grounding_status"],
            skill_name=context.manifest["skill_name"],
            skill_version=context.manifest["skill_version"],
            context_manifest_path=str(
                result.context_manifest_path.relative_to(storage_root)
            ),
            context_manifest_sha256=result.context_manifest_sha256,
            prompt_sha256=result.prompt_sha256,
            explanation_sha256=result.output_sha256,
            model_name=model_name,
            model_version=model_version,
            input_tokens=result.token_usage.input_tokens,
            output_tokens=result.token_usage.output_tokens,
            status=explanation["status"],
            error_code=None,
        )
    except (ExplanationBlocked, ExplanationExecutionError) as exc:
        error_code = (
            exc.code if isinstance(exc, ExplanationBlocked) else "explanation_execution_error"
        )
        assistant = AskCodexMessage(
            conversation_id=conversation.id,
            role="assistant",
            content_blocks_json=[
                {
                    "type": "paragraph",
                    "text": f"本次解释未完成：{exc}",
                }
            ],
            valuation_run_id=run.id,
            selected_ref=",".join(selected_refs),
            explanation_modes_json=[mode_hint] if mode_hint else [],
            grounding_status="blocked",
            skill_name="valuation-explain",
            skill_version="1.0.0",
            context_manifest_path="",
            context_manifest_sha256="",
            prompt_sha256="",
            explanation_sha256=sha256_json({"error": str(exc)}),
            model_name=model_name,
            model_version=model_version,
            input_tokens=0,
            output_tokens=0,
            status="blocked",
            error_code=error_code,
        )
    session.add(assistant)
    now = datetime.now(UTC).replace(tzinfo=None)
    conversation.latest_run_id = run.id
    conversation.updated_at = now
    session.commit()
    messages = list(
        session.scalars(
            select(AskCodexMessage)
            .where(AskCodexMessage.conversation_id == conversation.id)
            .order_by(AskCodexMessage.id)
        ).all()
    )
    return AskCodexResult(
        conversation=conversation,
        messages=tuple(messages),
    )


def stream_ask_codex_chat(
    session: Session,
    *,
    storage_root: Path,
    instrument_id: int,
    conversation_id: int,
    question: str,
    valuation_run_id: str,
    selected_refs: list[str],
    mode_hint: str | None,
    executor: ChatExecutor,
    deep_thinking: bool = False,
    web_search: bool = False,
    max_input_tokens: int = 16_000,
) -> Iterator[AskCodexStreamEvent]:
    request_started = time.monotonic()
    conversation = get_conversation(
        session,
        instrument_id=instrument_id,
        conversation_id=conversation_id,
    )
    run = _published_run_for_instrument(
        session,
        instrument_id=instrument_id,
        run_id=valuation_run_id,
    )
    user_message = AskCodexMessage(
        conversation_id=conversation.id,
        role="user",
        content_blocks_json=[{"type": "paragraph", "text": question}],
        valuation_run_id=run.id,
        selected_ref=selected_refs[0] if selected_refs else "",
        explanation_modes_json=[mode_hint] if mode_hint else [],
        grounding_status="",
        skill_name="",
        skill_version="",
        context_manifest_path="",
        context_manifest_sha256="",
        prompt_sha256="",
        explanation_sha256="",
        model_name="",
        model_version="",
        input_tokens=0,
        output_tokens=0,
        status="completed",
        error_code=None,
    )
    session.add(user_message)
    session.flush()
    history = _conversation_history(conversation.messages, excluding_id=user_message.id)
    try:
        context = build_explanation_context(
            session,
            storage_root=storage_root,
            instrument_id=instrument_id,
            run_id=valuation_run_id,
            question=question,
            selected_refs=selected_refs,
            mode_hint=mode_hint,
            conversation_context=history,
            max_input_tokens=max_input_tokens,
            retrieval_query=question,
            enforce_prompt_budget=False,
        )
        chat_messages = build_chat_messages(
            context=context,
            question=question,
            mode_hint=mode_hint,
            history=history,
            cross_instrument_context=_cross_instrument_context(
                session,
                storage_root=storage_root,
                question=question,
                current_instrument_id=instrument_id,
            ),
            web_search=web_search,
        )
        estimated_tokens = max(
            1,
            len(json.dumps(chat_messages, ensure_ascii=False)) // 3,
        )
        if estimated_tokens > max_input_tokens:
            raise ExplanationBlocked(
                "context_budget_exceeded",
                f"本次按需上下文约 {estimated_tokens} tokens，"
                f"超过当前上限 {max_input_tokens} tokens",
            )
    except ExplanationBlocked as exc:
        session.rollback()
        yield AskCodexStreamEvent("error", text=str(exc))
        return
    answer_parts: list[str] = []
    usage = None
    model_name = executor.model
    reasoning_status_sent = False
    first_token_at: float | None = None
    last_token_at: float | None = None
    citations: dict[str, str] = {}
    try:
        for chunk in executor.stream_chat(
            messages=chat_messages,
            deep_thinking=deep_thinking,
            web_search=web_search,
        ):
            if chunk.model:
                model_name = chunk.model
            if chunk.usage is not None:
                usage = chunk.usage
            if chunk.reasoning and not reasoning_status_sent:
                reasoning_status_sent = True
                yield AskCodexStreamEvent(
                    "status",
                    text=(
                        "深度思考中，正在组织论证…"
                        if deep_thinking
                        else "已完成数据与公式核对，正在组织回答…"
                    ),
                )
            if chunk.citations:
                for citation in chunk.citations:
                    citations[citation["url"]] = citation["title"]
            if not chunk.content:
                continue
            token_at = time.monotonic()
            if first_token_at is None:
                first_token_at = token_at
            last_token_at = token_at
            answer_parts.append(chunk.content)
            yield AskCodexStreamEvent("delta", text=chunk.content)
    except DeepSeekChatError as exc:
        assistant = AskCodexMessage(
            conversation_id=conversation.id,
            role="assistant",
            content_blocks_json=[
                {"type": "paragraph", "text": f"本次回答未完成：{exc}"}
            ],
            valuation_run_id=run.id,
            selected_ref=",".join(context.selected_refs),
            explanation_modes_json=[mode_hint] if mode_hint else [],
            grounding_status="blocked",
            skill_name="valuation-explain",
            skill_version="1.0.0",
            context_manifest_path=str(
                context.context_dir.relative_to(storage_root)
                / "context_manifest.json"
            ),
            context_manifest_sha256=sha256_json(context.manifest),
            prompt_sha256=str(context.manifest["prompt_sha256"]),
            explanation_sha256=sha256_json({"error": str(exc)}),
            model_name=model_name,
            model_version=model_name,
            input_tokens=context.manifest["estimated_input_tokens"],
            output_tokens=0,
            status="failed",
            error_code="deepseek_stream_error",
        )
        session.add(assistant)
        conversation.latest_run_id = run.id
        conversation.updated_at = datetime.now(UTC).replace(tzinfo=None)
        session.commit()
        yield AskCodexStreamEvent("error", text=str(exc))
        return

    if citations:
        sources = "\n\n来源：\n" + "\n".join(
            f"• {title} — {url}"
            for url, title in citations.items()
        )
        answer_parts.append(sources)
        yield AskCodexStreamEvent("delta", text=sources)

    first_token_ms = (
        round((first_token_at - request_started) * 1_000)
        if first_token_at is not None
        else None
    )
    stream_duration_ms = (
        round((last_token_at - first_token_at) * 1_000)
        if first_token_at is not None and last_token_at is not None
        else None
    )
    answer = public_explanation_text("".join(answer_parts).strip())
    if not answer:
        error = DeepSeekChatError("DeepSeek 返回了空回答")
        assistant = AskCodexMessage(
            conversation_id=conversation.id,
            role="assistant",
            content_blocks_json=[
                {"type": "paragraph", "text": f"本次回答未完成：{error}"}
            ],
            valuation_run_id=run.id,
            selected_ref=",".join(context.selected_refs),
            explanation_modes_json=[mode_hint] if mode_hint else [],
            grounding_status="blocked",
            skill_name="valuation-explain",
            skill_version="1.0.0",
            context_manifest_path=str(
                context.context_dir.relative_to(storage_root)
                / "context_manifest.json"
            ),
            context_manifest_sha256=sha256_json(context.manifest),
            prompt_sha256=str(context.manifest["prompt_sha256"]),
            explanation_sha256=sha256_json({"error": str(error)}),
            model_name=model_name,
            model_version=model_name,
            input_tokens=context.manifest["estimated_input_tokens"],
            output_tokens=0,
            status="failed",
            error_code="deepseek_empty_response",
        )
        session.add(assistant)
        conversation.latest_run_id = run.id
        conversation.updated_at = datetime.now(UTC).replace(tzinfo=None)
        session.commit()
        yield AskCodexStreamEvent("error", text=str(error))
        return

    input_tokens = usage.input_tokens if usage is not None else int(
        context.manifest["estimated_input_tokens"]
    )
    output_tokens = usage.output_tokens if usage is not None else max(1, len(answer) // 3)
    assistant = AskCodexMessage(
        conversation_id=conversation.id,
        role="assistant",
        content_blocks_json=[{"type": "paragraph", "text": answer}],
        valuation_run_id=run.id,
        selected_ref=",".join(context.selected_refs),
        explanation_modes_json=[mode_hint] if mode_hint else [],
        grounding_status="",
        skill_name="valuation-explain",
        skill_version="1.0.0",
        context_manifest_path=str(
            context.context_dir.relative_to(storage_root) / "context_manifest.json"
        ),
        context_manifest_sha256=sha256_json(context.manifest),
        prompt_sha256=str(context.manifest["prompt_sha256"]),
        explanation_sha256=sha256_json({"answer": answer}),
        model_name=model_name,
        model_version=model_name,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        first_token_ms=first_token_ms,
        stream_duration_ms=stream_duration_ms,
        status="completed",
        error_code=None,
    )
    session.add(assistant)
    conversation.latest_run_id = run.id
    conversation.updated_at = datetime.now(UTC).replace(tzinfo=None)
    session.commit()
    stored_messages = list(
        session.scalars(
            select(AskCodexMessage)
            .where(AskCodexMessage.conversation_id == conversation.id)
            .order_by(AskCodexMessage.id)
        ).all()
    )
    yield AskCodexStreamEvent(
        "done",
        result=AskCodexResult(
            conversation=conversation,
            messages=tuple(stored_messages),
        ),
    )


def conversation_payload(
    session: Session,
    conversation: AskCodexConversation,
) -> dict[str, Any]:
    latest_run = (
        session.get(ValuationRun, conversation.latest_run_id)
        if conversation.latest_run_id is not None
        else None
    )
    latest_published = session.scalar(
        select(ValuationRun)
        .join(ValuationReport, ValuationReport.valuation_run_id == ValuationRun.id)
        .where(
            ValuationRun.instrument_id == conversation.instrument_id,
            ValuationRun.status == "published",
            ValuationReport.status == "published",
        )
        .order_by(ValuationRun.analysis_date.desc(), ValuationRun.id.desc())
        .limit(1)
    )
    return {
        "id": conversation.id,
        "instrument_id": conversation.instrument_id,
        "title": conversation.title,
        "latest_run_id": latest_run.run_id if latest_run is not None else None,
        "latest_published_run_id": (
            latest_published.run_id if latest_published is not None else None
        ),
        "version_outdated": (
            latest_run is not None
            and latest_published is not None
            and latest_run.id != latest_published.id
        ),
        "status": conversation.status,
        "created_at": conversation.created_at,
        "updated_at": conversation.updated_at,
    }


def message_payload(
    session: Session,
    message: AskCodexMessage,
) -> dict[str, Any]:
    run = session.get(ValuationRun, message.valuation_run_id)
    return {
        "id": message.id,
        "role": message.role,
        "content_blocks": message.content_blocks_json,
        "valuation_run_id": run.run_id if run is not None else str(message.valuation_run_id),
        "selected_ref": message.selected_ref,
        "explanation_modes": message.explanation_modes_json,
        "grounding_status": message.grounding_status,
        "skill_name": message.skill_name,
        "skill_version": message.skill_version,
        "context_manifest_path": message.context_manifest_path,
        "context_manifest_sha256": message.context_manifest_sha256,
        "prompt_sha256": message.prompt_sha256,
        "explanation_sha256": message.explanation_sha256,
        "model_name": message.model_name,
        "model_version": message.model_version,
        "input_tokens": message.input_tokens,
        "output_tokens": message.output_tokens,
        "first_token_ms": message.first_token_ms,
        "stream_duration_ms": message.stream_duration_ms,
        "status": message.status,
        "error_code": message.error_code,
        "created_at": message.created_at,
    }


def conversation_detail_payload(
    session: Session,
    conversation: AskCodexConversation,
) -> dict[str, Any]:
    messages = list(
        session.scalars(
            select(AskCodexMessage)
            .where(AskCodexMessage.conversation_id == conversation.id)
            .order_by(AskCodexMessage.id)
        ).all()
    )
    return {
        "conversation": conversation_payload(session, conversation),
        "messages": [
            message_payload(session, message)
            for message in messages
        ],
    }


def _published_run_for_instrument(
    session: Session,
    *,
    instrument_id: int,
    run_id: str,
) -> ValuationRun:
    run = session.scalar(
        select(ValuationRun).where(ValuationRun.run_id == run_id)
    )
    if run is None or run.instrument_id != instrument_id:
        raise AskCodexNotFound("valuation run does not belong to this instrument")
    if run.status != "published":
        raise ValueError("only published valuation runs can be explained")
    return run


def _conversation_history(
    messages: list[AskCodexMessage],
    *,
    excluding_id: int,
) -> list[dict[str, Any]]:
    history = []
    for message in messages:
        if message.id == excluding_id:
            continue
        text = " ".join(
            str(block.get("text") or "")
            for block in message.content_blocks_json
            if isinstance(block, dict)
        ).strip()
        history.append(
            {
                "message_id": message.id,
                "role": message.role,
                "content": text,
                "valuation_run_id": message.valuation_run_id,
            }
        )
    return history


def _cross_instrument_context(
    session: Session,
    *,
    storage_root: Path,
    question: str,
    current_instrument_id: int,
) -> list[dict[str, Any]]:
    instruments = list(
        session.scalars(
            select(Instrument)
            .where(
                Instrument.enabled.is_(True),
                Instrument.id != current_instrument_id,
            )
            .order_by(Instrument.name)
        ).all()
    )
    matched = {
        instrument.id: instrument
        for instrument in instruments
        if instrument.name and instrument.name in question
    }
    codes = set(re.findall(r"\b(?:\d{5}|\d{6}(?:\.[A-Za-z]{2})?)\b", question))
    if codes:
        for listing in session.scalars(
            select(Listing).where(Listing.code.in_(codes))
        ).all():
            instrument = session.get(Instrument, listing.instrument_id)
            if (
                instrument is not None
                and instrument.id != current_instrument_id
                and instrument.enabled
            ):
                matched[instrument.id] = instrument
    result: list[dict[str, Any]] = []
    for instrument in list(matched.values())[:3]:
        report = session.scalar(
            select(ValuationReport)
            .where(
                ValuationReport.instrument_id == instrument.id,
                ValuationReport.status == "published",
            )
            .order_by(
                ValuationReport.analysis_date.desc(),
                ValuationReport.id.desc(),
            )
            .limit(1)
        )
        if report is None or not report.raw_card:
            continue
        card = report.raw_card
        run = (
            session.get(ValuationRun, report.valuation_run_id)
            if report.valuation_run_id is not None
            else None
        )
        packet = _read_run_json(storage_root, run.packet_path if run else None)
        judgment = _read_run_json(
            storage_root,
            run.judgment_path if run else None,
        )
        wanted_codes = retrieval_metric_codes(question)
        cross_facts = []
        seen_facts: set[tuple[str, str, str]] = set()
        for item in packet.get("facts", []):
            if not isinstance(item, dict):
                continue
            code = str(item.get("metric_code") or "")
            key = (
                code,
                str(item.get("period_end") or ""),
                str(item.get("value")),
            )
            if code not in wanted_codes or key in seen_facts:
                continue
            seen_facts.add(key)
            cross_facts.append(
                {
                    "metric_code": code,
                    "period_end": item.get("period_end"),
                    "value": item.get("value"),
                    "unit": item.get("unit"),
                }
            )
        result.append(
            {
                "name": instrument.name,
                "path": card.get("path") or instrument.path,
                "industry": card.get("industry") or instrument.industry,
                "analysis_date": str(
                    card.get("analysis_date") or report.analysis_date
                ),
                "quality": card.get("quality", {}),
                "quality_radar": _quality_radar(report.detail_json),
                "conclusion": card.get("conclusion", {}),
                "key_metrics": cross_facts[:28],
                "derived_metrics": [
                    {
                        "metric_code": item.get("metric_code"),
                        "value": item.get("value"),
                        "unit": item.get("unit"),
                    }
                    for item in packet.get("derived_metrics", [])
                    if isinstance(item, dict)
                ],
                "assumptions": [
                    {
                        "key": item.get("key"),
                        "value": item.get("value"),
                        "unit": item.get("unit"),
                        "reason": str(item.get("reason") or "")[:220],
                    }
                    for item in judgment.get("assumptions", [])
                    if isinstance(item, dict)
                ],
                "markets": [
                    {
                        "market": market.get("market"),
                        "price": market.get("price"),
                        "fair_low": market.get("fair_low"),
                        "fair_mid": market.get("fair_mid"),
                        "fair_high": market.get("fair_high"),
                        "safety_margin_pct": market.get("safety_margin_pct"),
                        "verdict": market.get("verdict"),
                        "valuation": market.get("valuation"),
                    }
                    for market in card.get("markets", [])
                    if isinstance(market, dict)
                ],
                "risks": list(card.get("risks", []))[:3],
            }
        )
    return result


def _read_run_json(
    storage_root: Path,
    value: str | None,
) -> dict[str, Any]:
    if not value:
        return {}
    path = (storage_root / value).resolve()
    root = storage_root.resolve()
    if path != root and root not in path.parents:
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _quality_radar(detail: Any) -> dict[str, Any]:
    if not isinstance(detail, dict):
        return {}
    sections = detail.get("sections", [])
    if not isinstance(sections, list):
        return {}
    quality_section = next(
        (
            section
            for section in sections
            if isinstance(section, dict) and section.get("role") == "quality"
        ),
        None,
    )
    if not isinstance(quality_section, dict):
        return {}
    blocks = quality_section.get("blocks", [])
    if not isinstance(blocks, list):
        return {}
    radar = next(
        (
            block
            for block in blocks
            if isinstance(block, dict)
            and block.get("type") == "quality_radar"
        ),
        None,
    )
    return radar if isinstance(radar, dict) else {}
