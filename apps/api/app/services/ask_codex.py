from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.llm.explain_executor import ExplanationExecutor
from app.models import (
    AskCodexConversation,
    AskCodexMessage,
    Instrument,
    ValuationReport,
    ValuationRun,
)
from app.services.explain import (
    ExplanationBlocked,
    ExplanationExecutionError,
    build_explanation_context,
    explanation_content_blocks,
    run_explanation,
)
from app.valuation.engine import sha256_json


class AskCodexNotFound(LookupError):
    pass


@dataclass(frozen=True)
class AskCodexResult:
    conversation: AskCodexConversation
    messages: tuple[AskCodexMessage, ...]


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
