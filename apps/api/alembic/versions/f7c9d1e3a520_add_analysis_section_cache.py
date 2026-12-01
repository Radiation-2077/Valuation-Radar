"""add analysis section cache

Revision ID: f7c9d1e3a520
Revises: d4b8f1a2c690
Create Date: 2026-12-01 21:45:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "f7c9d1e3a520"
down_revision: Union[str, None] = "d4b8f1a2c690"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("ai_runs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("input_packet_sha256", sa.String(length=100)))
        batch_op.add_column(sa.Column("prompt_sha256", sa.String(length=100)))
        batch_op.add_column(sa.Column("output_sha256", sa.String(length=100)))
        batch_op.add_column(sa.Column("model_name", sa.String(length=100)))
        batch_op.add_column(sa.Column("model_version", sa.String(length=100)))
        batch_op.add_column(sa.Column("call_type", sa.String(length=30)))
        batch_op.add_column(sa.Column("context_manifest_path", sa.String(length=500)))
        batch_op.add_column(
            sa.Column("context_manifest_sha256", sa.String(length=100))
        )
        batch_op.add_column(sa.Column("input_tokens", sa.Integer()))
        batch_op.add_column(sa.Column("cached_input_tokens", sa.Integer()))
        batch_op.add_column(sa.Column("output_tokens", sa.Integer()))
        batch_op.add_column(sa.Column("affected_sections_json", sa.JSON()))

    op.create_table(
        "analysis_section_cache",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("instrument_id", sa.Integer(), nullable=False),
        sa.Column("section_key", sa.String(length=100), nullable=False),
        sa.Column("content_json", sa.JSON(), nullable=False),
        sa.Column("input_refs_json", sa.JSON(), nullable=False),
        sa.Column("input_hashes_json", sa.JSON(), nullable=False),
        sa.Column("model_versions_json", sa.JSON(), nullable=False),
        sa.Column("text_sha256", sa.String(length=64), nullable=False),
        sa.Column("created_from_run_id", sa.String(length=100), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("invalidated_at", sa.DateTime(), nullable=True),
        sa.Column("invalidation_reason", sa.String(length=300), nullable=False),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instruments.id"],
            name=op.f(
                "fk_analysis_section_cache_instrument_id_instruments"
            ),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_analysis_section_cache")),
    )
    with op.batch_alter_table("analysis_section_cache", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_analysis_section_cache_created_from_run_id"),
            ["created_from_run_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_analysis_section_cache_instrument_id"),
            ["instrument_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_analysis_section_cache_invalidated_at"),
            ["invalidated_at"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_analysis_section_cache_section_key"),
            ["section_key"],
            unique=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("analysis_section_cache", schema=None) as batch_op:
        batch_op.drop_index(
            batch_op.f("ix_analysis_section_cache_section_key")
        )
        batch_op.drop_index(
            batch_op.f("ix_analysis_section_cache_invalidated_at")
        )
        batch_op.drop_index(
            batch_op.f("ix_analysis_section_cache_instrument_id")
        )
        batch_op.drop_index(
            batch_op.f("ix_analysis_section_cache_created_from_run_id")
        )
    op.drop_table("analysis_section_cache")

    with op.batch_alter_table("ai_runs", schema=None) as batch_op:
        batch_op.drop_column("affected_sections_json")
        batch_op.drop_column("output_tokens")
        batch_op.drop_column("cached_input_tokens")
        batch_op.drop_column("input_tokens")
        batch_op.drop_column("context_manifest_sha256")
        batch_op.drop_column("context_manifest_path")
        batch_op.drop_column("call_type")
        batch_op.drop_column("model_version")
        batch_op.drop_column("model_name")
        batch_op.drop_column("output_sha256")
        batch_op.drop_column("prompt_sha256")
        batch_op.drop_column("input_packet_sha256")
