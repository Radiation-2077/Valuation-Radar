"""remove quality gate fields

Revision ID: 9f3b2c7d1e40
Revises: c8e2a4f7d901
Create Date: 2026-12-19 12:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "9f3b2c7d1e40"
down_revision: Union[str, None] = "c8e2a4f7d901"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("instruments", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "quality_summary",
                sa.Text(),
                nullable=False,
                server_default="",
            )
        )
    op.execute(
        "UPDATE instruments SET quality_summary = COALESCE(gate_reason, '')"
    )
    with op.batch_alter_table("instruments", schema=None) as batch_op:
        batch_op.drop_column("gate_pass")
        batch_op.drop_column("gate_reason")


def downgrade() -> None:
    with op.batch_alter_table("instruments", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "gate_pass",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.add_column(
            sa.Column(
                "gate_reason",
                sa.Text(),
                nullable=False,
                server_default="",
            )
        )
    op.execute(
        "UPDATE instruments SET gate_reason = COALESCE(quality_summary, '')"
    )
    with op.batch_alter_table("instruments", schema=None) as batch_op:
        batch_op.drop_column("quality_summary")
