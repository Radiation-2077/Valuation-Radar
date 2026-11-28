"""add source snapshot audit tables

Revision ID: 8f6a2c7d4b10
Revises: 3f4d70f5a912
Create Date: 2026-11-28 11:40:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "8f6a2c7d4b10"
down_revision: Union[str, None] = "3f4d70f5a912"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("job_runs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("error_code", sa.String(length=50), nullable=True))
        batch_op.add_column(sa.Column("error_json", sa.JSON(), nullable=True))
        batch_op.add_column(
            sa.Column("related_valuation_run_id", sa.Integer(), nullable=True)
        )
        batch_op.create_index(
            batch_op.f("ix_job_runs_error_code"),
            ["error_code"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_job_runs_related_valuation_run_id"),
            ["related_valuation_run_id"],
            unique=False,
        )

    with op.batch_alter_table("ai_runs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("error_code", sa.String(length=50), nullable=True))
        batch_op.add_column(sa.Column("error_json", sa.JSON(), nullable=True))
        batch_op.create_index(
            batch_op.f("ix_ai_runs_error_code"),
            ["error_code"],
            unique=False,
        )

    op.create_table(
        "source_snapshots",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("instrument_id", sa.Integer(), nullable=True),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("adapter_id", sa.String(length=100), nullable=False),
        sa.Column("adapter_version", sa.String(length=30), nullable=False),
        sa.Column("retrieved_at", sa.DateTime(), nullable=False),
        sa.Column("observed_at", sa.Date(), nullable=True),
        sa.Column("available_at", sa.Date(), nullable=True),
        sa.Column(
            "available_at_basis",
            sa.String(length=30),
            nullable=False,
            server_default="fetched_at",
        ),
        sa.Column("content_type", sa.String(length=100), nullable=False),
        sa.Column("content_encoding", sa.String(length=30), nullable=False),
        sa.Column("content_bytes", sa.Integer(), nullable=False),
        sa.Column(
            "content_complete",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("storage_path", sa.String(length=500), nullable=False),
        sa.Column("validation_passed", sa.Boolean(), nullable=False),
        sa.Column("validation_errors_json", sa.JSON(), nullable=False),
        sa.Column("parser_version", sa.String(length=100), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instruments.id"],
            name=op.f("fk_source_snapshots_instrument_id_instruments"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_snapshots")),
        sa.UniqueConstraint(
            "provider",
            "adapter_id",
            "adapter_version",
            "content_sha256",
            name=op.f("uq_source_snapshots_provider"),
        ),
    )
    with op.batch_alter_table("source_snapshots", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_source_snapshots_adapter_id"),
            ["adapter_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_source_snapshots_available_at"),
            ["available_at"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_source_snapshots_content_sha256"),
            ["content_sha256"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_source_snapshots_instrument_id"),
            ["instrument_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_source_snapshots_observed_at"),
            ["observed_at"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_source_snapshots_provider"),
            ["provider"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_source_snapshots_retrieved_at"),
            ["retrieved_at"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_source_snapshots_validation_passed"),
            ["validation_passed"],
            unique=False,
        )

    op.create_table(
        "source_fetch_attempts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.String(length=100), nullable=False),
        sa.Column("instrument_id", sa.Integer(), nullable=True),
        sa.Column("metric_group", sa.String(length=50), nullable=False),
        sa.Column("market", sa.String(length=10), nullable=True),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("adapter_id", sa.String(length=100), nullable=False),
        sa.Column("adapter_version", sa.String(length=30), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("request_json", sa.JSON(), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=False),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("outcome", sa.String(length=30), nullable=False),
        sa.Column("error_code", sa.String(length=50), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=False),
        sa.Column("retryable", sa.Boolean(), nullable=False),
        sa.Column("snapshot_id", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instruments.id"],
            name=op.f("fk_source_fetch_attempts_instrument_id_instruments"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["source_snapshots.id"],
            name=op.f("fk_source_fetch_attempts_snapshot_id_source_snapshots"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_fetch_attempts")),
    )
    with op.batch_alter_table("source_fetch_attempts", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_source_fetch_attempts_error_code"),
            ["error_code"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_source_fetch_attempts_instrument_id"),
            ["instrument_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_source_fetch_attempts_metric_group"),
            ["metric_group"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_source_fetch_attempts_outcome"),
            ["outcome"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_source_fetch_attempts_provider"),
            ["provider"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_source_fetch_attempts_request_fingerprint"),
            ["request_fingerprint"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_source_fetch_attempts_run_id"),
            ["run_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_source_fetch_attempts_snapshot_id"),
            ["snapshot_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_source_fetch_attempts_started_at"),
            ["started_at"],
            unique=False,
        )

    op.create_table(
        "adapter_health",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("adapter_id", sa.String(length=100), nullable=False),
        sa.Column("adapter_version", sa.String(length=30), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False),
        sa.Column("last_error_code", sa.String(length=50), nullable=True),
        sa.Column("last_success_at", sa.DateTime(), nullable=True),
        sa.Column("cooldown_until", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_adapter_health")),
        sa.UniqueConstraint(
            "provider",
            "adapter_id",
            "adapter_version",
            name=op.f("uq_adapter_health_provider"),
        ),
    )
    with op.batch_alter_table("adapter_health", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_adapter_health_adapter_id"),
            ["adapter_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_adapter_health_cooldown_until"),
            ["cooldown_until"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_adapter_health_provider"),
            ["provider"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_adapter_health_status"),
            ["status"],
            unique=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("ai_runs", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_ai_runs_error_code"))
        batch_op.drop_column("error_json")
        batch_op.drop_column("error_code")

    with op.batch_alter_table("job_runs", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_job_runs_related_valuation_run_id"))
        batch_op.drop_index(batch_op.f("ix_job_runs_error_code"))
        batch_op.drop_column("related_valuation_run_id")
        batch_op.drop_column("error_json")
        batch_op.drop_column("error_code")

    with op.batch_alter_table("adapter_health", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_adapter_health_status"))
        batch_op.drop_index(batch_op.f("ix_adapter_health_provider"))
        batch_op.drop_index(batch_op.f("ix_adapter_health_cooldown_until"))
        batch_op.drop_index(batch_op.f("ix_adapter_health_adapter_id"))
    op.drop_table("adapter_health")

    with op.batch_alter_table("source_fetch_attempts", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_source_fetch_attempts_started_at"))
        batch_op.drop_index(batch_op.f("ix_source_fetch_attempts_snapshot_id"))
        batch_op.drop_index(batch_op.f("ix_source_fetch_attempts_run_id"))
        batch_op.drop_index(batch_op.f("ix_source_fetch_attempts_request_fingerprint"))
        batch_op.drop_index(batch_op.f("ix_source_fetch_attempts_provider"))
        batch_op.drop_index(batch_op.f("ix_source_fetch_attempts_outcome"))
        batch_op.drop_index(batch_op.f("ix_source_fetch_attempts_metric_group"))
        batch_op.drop_index(batch_op.f("ix_source_fetch_attempts_instrument_id"))
        batch_op.drop_index(batch_op.f("ix_source_fetch_attempts_error_code"))
    op.drop_table("source_fetch_attempts")

    with op.batch_alter_table("source_snapshots", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_source_snapshots_validation_passed"))
        batch_op.drop_index(batch_op.f("ix_source_snapshots_retrieved_at"))
        batch_op.drop_index(batch_op.f("ix_source_snapshots_provider"))
        batch_op.drop_index(batch_op.f("ix_source_snapshots_observed_at"))
        batch_op.drop_index(batch_op.f("ix_source_snapshots_instrument_id"))
        batch_op.drop_index(batch_op.f("ix_source_snapshots_content_sha256"))
        batch_op.drop_index(batch_op.f("ix_source_snapshots_available_at"))
        batch_op.drop_index(batch_op.f("ix_source_snapshots_adapter_id"))
    op.drop_table("source_snapshots")
