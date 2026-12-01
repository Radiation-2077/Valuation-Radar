"""add ask codex conversations

Revision ID: 5d1e7a9c2b40
Revises: 9c2f4a6d8b10
Create Date: 2026-12-01 22:30:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "5d1e7a9c2b40"
down_revision: Union[str, None] = "9c2f4a6d8b10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ask_codex_conversations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("instrument_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("latest_run_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instruments.id"],
            name=op.f(
                "fk_ask_codex_conversations_instrument_id_instruments"
            ),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["latest_run_id"],
            ["valuation_runs.id"],
            name=op.f(
                "fk_ask_codex_conversations_latest_run_id_valuation_runs"
            ),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint(
            "id",
            name=op.f("pk_ask_codex_conversations"),
        ),
    )
    with op.batch_alter_table("ask_codex_conversations", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_ask_codex_conversations_deleted_at"),
            ["deleted_at"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_ask_codex_conversations_instrument_id"),
            ["instrument_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_ask_codex_conversations_latest_run_id"),
            ["latest_run_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_ask_codex_conversations_status"),
            ["status"],
            unique=False,
        )

    op.create_table(
        "ask_codex_messages",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("conversation_id", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("content_blocks_json", sa.JSON(), nullable=False),
        sa.Column("valuation_run_id", sa.Integer(), nullable=False),
        sa.Column("selected_ref", sa.String(length=300), nullable=False),
        sa.Column("explanation_modes_json", sa.JSON(), nullable=False),
        sa.Column("grounding_status", sa.String(length=30), nullable=False),
        sa.Column("skill_name", sa.String(length=100), nullable=False),
        sa.Column("skill_version", sa.String(length=30), nullable=False),
        sa.Column("context_manifest_path", sa.String(length=500), nullable=False),
        sa.Column("context_manifest_sha256", sa.String(length=100), nullable=False),
        sa.Column("prompt_sha256", sa.String(length=100), nullable=False),
        sa.Column("explanation_sha256", sa.String(length=100), nullable=False),
        sa.Column("model_name", sa.String(length=100), nullable=False),
        sa.Column("model_version", sa.String(length=100), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("error_code", sa.String(length=50), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["ask_codex_conversations.id"],
            name=op.f(
                "fk_ask_codex_messages_conversation_id_ask_codex_conversations"
            ),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["valuation_run_id"],
            ["valuation_runs.id"],
            name=op.f(
                "fk_ask_codex_messages_valuation_run_id_valuation_runs"
            ),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ask_codex_messages")),
    )
    with op.batch_alter_table("ask_codex_messages", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_ask_codex_messages_conversation_id"),
            ["conversation_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_ask_codex_messages_valuation_run_id"),
            ["valuation_run_id"],
            unique=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("ask_codex_messages", schema=None) as batch_op:
        batch_op.drop_index(
            batch_op.f("ix_ask_codex_messages_valuation_run_id")
        )
        batch_op.drop_index(
            batch_op.f("ix_ask_codex_messages_conversation_id")
        )
    op.drop_table("ask_codex_messages")

    with op.batch_alter_table("ask_codex_conversations", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_ask_codex_conversations_status"))
        batch_op.drop_index(
            batch_op.f("ix_ask_codex_conversations_latest_run_id")
        )
        batch_op.drop_index(
            batch_op.f("ix_ask_codex_conversations_instrument_id")
        )
        batch_op.drop_index(
            batch_op.f("ix_ask_codex_conversations_deleted_at")
        )
    op.drop_table("ask_codex_conversations")
