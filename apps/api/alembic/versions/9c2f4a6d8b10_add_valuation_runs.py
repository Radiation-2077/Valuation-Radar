"""add valuation runs and report lineage

Revision ID: 9c2f4a6d8b10
Revises: f7c9d1e3a520
Create Date: 2026-12-01 23:10:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "9c2f4a6d8b10"
down_revision: Union[str, None] = "f7c9d1e3a520"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "valuation_runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.String(length=100), nullable=False),
        sa.Column("instrument_id", sa.Integer(), nullable=False),
        sa.Column("analysis_date", sa.Date(), nullable=False),
        sa.Column("as_of", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("stage", sa.String(length=50), nullable=False),
        sa.Column("code_commit", sa.String(length=100), nullable=True),
        sa.Column("registry_version", sa.String(length=30), nullable=False),
        sa.Column("collection_result_path", sa.String(length=500), nullable=True),
        sa.Column("collection_result_sha256", sa.String(length=100), nullable=True),
        sa.Column("collection_config_sha256", sa.String(length=100), nullable=True),
        sa.Column("blocked_stage", sa.String(length=50), nullable=True),
        sa.Column("blocking_error_code", sa.String(length=64), nullable=True),
        sa.Column("blocking_errors_json", sa.JSON(), nullable=False),
        sa.Column("retryable", sa.Boolean(), nullable=False),
        sa.Column("packet_path", sa.String(length=500), nullable=True),
        sa.Column("packet_sha256", sa.String(length=100), nullable=True),
        sa.Column("packet_summary_path", sa.String(length=500), nullable=True),
        sa.Column("packet_summary_sha256", sa.String(length=100), nullable=True),
        sa.Column("judgment_path", sa.String(length=500), nullable=True),
        sa.Column("judgment_sha256", sa.String(length=100), nullable=True),
        sa.Column("model_results_path", sa.String(length=500), nullable=True),
        sa.Column("model_results_sha256", sa.String(length=100), nullable=True),
        sa.Column("trace_path", sa.String(length=500), nullable=True),
        sa.Column("trace_sha256", sa.String(length=100), nullable=True),
        sa.Column("bundle_path", sa.String(length=500), nullable=True),
        sa.Column("bundle_sha256", sa.String(length=100), nullable=True),
        sa.Column("previous_published_run_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("error", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instruments.id"],
            name=op.f("fk_valuation_runs_instrument_id_instruments"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["previous_published_run_id"],
            ["valuation_runs.id"],
            name=op.f(
                "fk_valuation_runs_previous_published_run_id_valuation_runs"
            ),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_valuation_runs")),
    )
    with op.batch_alter_table("valuation_runs", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_valuation_runs_analysis_date"),
            ["analysis_date"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_valuation_runs_as_of"),
            ["as_of"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_valuation_runs_blocking_error_code"),
            ["blocking_error_code"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_valuation_runs_instrument_id"),
            ["instrument_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_valuation_runs_run_id"),
            ["run_id"],
            unique=True,
        )
        batch_op.create_index(
            batch_op.f("ix_valuation_runs_stage"),
            ["stage"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_valuation_runs_status"),
            ["status"],
            unique=False,
        )

    with op.batch_alter_table("valuation_reports", schema=None) as batch_op:
        batch_op.add_column(sa.Column("valuation_run_id", sa.Integer(), nullable=True))
        batch_op.create_index(
            batch_op.f("ix_valuation_reports_valuation_run_id"),
            ["valuation_run_id"],
            unique=False,
        )
        batch_op.create_foreign_key(
            op.f("fk_valuation_reports_valuation_run_id_valuation_runs"),
            "valuation_runs",
            ["valuation_run_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("valuation_reports", schema=None) as batch_op:
        batch_op.drop_constraint(
            op.f("fk_valuation_reports_valuation_run_id_valuation_runs"),
            type_="foreignkey",
        )
        batch_op.drop_index(
            batch_op.f("ix_valuation_reports_valuation_run_id")
        )
        batch_op.drop_column("valuation_run_id")

    with op.batch_alter_table("valuation_runs", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_valuation_runs_status"))
        batch_op.drop_index(batch_op.f("ix_valuation_runs_stage"))
        batch_op.drop_index(batch_op.f("ix_valuation_runs_run_id"))
        batch_op.drop_index(batch_op.f("ix_valuation_runs_instrument_id"))
        batch_op.drop_index(batch_op.f("ix_valuation_runs_blocking_error_code"))
        batch_op.drop_index(batch_op.f("ix_valuation_runs_as_of"))
        batch_op.drop_index(batch_op.f("ix_valuation_runs_analysis_date"))
    op.drop_table("valuation_runs")
