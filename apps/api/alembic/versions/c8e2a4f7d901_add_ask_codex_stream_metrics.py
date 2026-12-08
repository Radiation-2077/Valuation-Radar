"""add ask codex stream metrics

Revision ID: c8e2a4f7d901
Revises: 5d1e7a9c2b40
Create Date: 2026-12-08 23:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "c8e2a4f7d901"
down_revision: Union[str, None] = "5d1e7a9c2b40"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("ask_codex_messages", schema=None) as batch_op:
        batch_op.add_column(sa.Column("first_token_ms", sa.Integer(), nullable=True))
        batch_op.add_column(
            sa.Column("stream_duration_ms", sa.Integer(), nullable=True)
        )


def downgrade() -> None:
    with op.batch_alter_table("ask_codex_messages", schema=None) as batch_op:
        batch_op.drop_column("stream_duration_ms")
        batch_op.drop_column("first_token_ms")
