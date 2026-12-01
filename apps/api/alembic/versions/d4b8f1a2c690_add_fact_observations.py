"""add fact observations

Revision ID: d4b8f1a2c690
Revises: 8f6a2c7d4b10
Create Date: 2026-12-01 10:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "d4b8f1a2c690"
down_revision: Union[str, None] = "8f6a2c7d4b10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "fact_observations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("fact_key", sa.String(length=64), nullable=False),
        sa.Column("instrument_id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("adapter_id", sa.String(length=100), nullable=False),
        sa.Column("metric_code", sa.String(length=100), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=True),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("period_type", sa.String(length=30), nullable=False),
        sa.Column("frequency", sa.String(length=30), nullable=False),
        sa.Column("basis", sa.String(length=30), nullable=False),
        sa.Column("currency", sa.String(length=10), nullable=False),
        sa.Column("unit", sa.String(length=30), nullable=False),
        sa.Column("numeric_value", sa.Float(), nullable=True),
        sa.Column("text_value", sa.Text(), nullable=True),
        sa.Column("observed_at", sa.Date(), nullable=False),
        sa.Column("available_at", sa.Date(), nullable=False),
        sa.Column("available_at_basis", sa.String(length=30), nullable=False),
        sa.Column("backtest_eligible", sa.Boolean(), nullable=False),
        sa.Column("source_snapshot_id", sa.Integer(), nullable=False),
        sa.Column("source_attempt_id", sa.Integer(), nullable=True),
        sa.Column("source_locator", sa.String(length=300), nullable=False),
        sa.Column("parser_version", sa.String(length=100), nullable=False),
        sa.Column("quality_status", sa.String(length=30), nullable=False),
        sa.Column("revision_of_id", sa.Integer(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instruments.id"],
            name=op.f("fk_fact_observations_instrument_id_instruments"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["revision_of_id"],
            ["fact_observations.id"],
            name=op.f("fk_fact_observations_revision_of_id_fact_observations"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["source_attempt_id"],
            ["source_fetch_attempts.id"],
            name=op.f("fk_fact_observations_source_attempt_id_source_fetch_attempts"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["source_snapshot_id"],
            ["source_snapshots.id"],
            name=op.f("fk_fact_observations_source_snapshot_id_source_snapshots"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fact_observations")),
        sa.UniqueConstraint("fact_key", name=op.f("uq_fact_observations_fact_key")),
    )
    with op.batch_alter_table("fact_observations", schema=None) as batch_op:
        for column in (
            "adapter_id",
            "available_at",
            "backtest_eligible",
            "fact_key",
            "instrument_id",
            "metric_code",
            "observed_at",
            "period_end",
            "period_type",
            "provider",
            "quality_status",
            "revision_of_id",
            "source_attempt_id",
            "source_snapshot_id",
        ):
            batch_op.create_index(
                batch_op.f(f"ix_fact_observations_{column}"),
                [column],
                unique=False,
            )

    with op.batch_alter_table("quote_observations", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("source_snapshot_id", sa.Integer(), nullable=True)
        )
        batch_op.add_column(
            sa.Column("source_attempt_id", sa.Integer(), nullable=True)
        )
        batch_op.create_foreign_key(
            op.f("fk_quote_observations_source_snapshot_id_source_snapshots"),
            "source_snapshots",
            ["source_snapshot_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        batch_op.create_foreign_key(
            op.f("fk_quote_observations_source_attempt_id_source_fetch_attempts"),
            "source_fetch_attempts",
            ["source_attempt_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index(
            batch_op.f("ix_quote_observations_source_snapshot_id"),
            ["source_snapshot_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_quote_observations_source_attempt_id"),
            ["source_attempt_id"],
            unique=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("quote_observations", schema=None) as batch_op:
        batch_op.drop_index(
            batch_op.f("ix_quote_observations_source_attempt_id")
        )
        batch_op.drop_index(
            batch_op.f("ix_quote_observations_source_snapshot_id")
        )
        batch_op.drop_constraint(
            op.f("fk_quote_observations_source_attempt_id_source_fetch_attempts"),
            type_="foreignkey",
        )
        batch_op.drop_constraint(
            op.f("fk_quote_observations_source_snapshot_id_source_snapshots"),
            type_="foreignkey",
        )
        batch_op.drop_column("source_attempt_id")
        batch_op.drop_column("source_snapshot_id")

    with op.batch_alter_table("fact_observations", schema=None) as batch_op:
        for column in (
            "source_snapshot_id",
            "source_attempt_id",
            "revision_of_id",
            "quality_status",
            "provider",
            "period_type",
            "period_end",
            "observed_at",
            "metric_code",
            "instrument_id",
            "fact_key",
            "backtest_eligible",
            "available_at",
            "adapter_id",
        ):
            batch_op.drop_index(
                batch_op.f(f"ix_fact_observations_{column}")
            )
    op.drop_table("fact_observations")
