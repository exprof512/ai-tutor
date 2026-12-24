"""task_attempts.reasoning — решение/рассуждение ученика для open-response заданий.

Revision ID: 0003_attempt_reasoning
Revises: 0002_extension_v2
Create Date: 2026-12-24 09:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0003_attempt_reasoning"
down_revision: Union[str, Sequence[str], None] = "0002_extension_v2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("task_attempts", sa.Column("reasoning", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("task_attempts", "reasoning")
