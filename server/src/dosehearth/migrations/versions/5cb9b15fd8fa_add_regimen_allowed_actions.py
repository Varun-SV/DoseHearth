"""add regimen allowed_actions policy

Revision ID: 5cb9b15fd8fa
Revises: f6c2d8a9b410
Create Date: 2026-08-27 09:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5cb9b15fd8fa"
down_revision: str | None = "f6c2d8a9b410"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("regimens") as batch_op:
        batch_op.add_column(sa.Column("allowed_actions", sa.JSON(), nullable=True))


def downgrade() -> None:
    # Nullable and additive: every existing row already reads as "no
    # restriction" (None), the same behavior downgrading to an older server
    # falls back to. Dropping it only loses a caregiver-entered restriction,
    # never misrepresents data, so no preflight quarantine is needed here
    # (unlike the V1/V2 schedule-shape downgrades in f6c2d8a9b410).
    with op.batch_alter_table("regimens") as batch_op:
        batch_op.drop_column("allowed_actions")
