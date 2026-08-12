"""add household AI provider settings

Revision ID: c7f5a1e8d920
Revises: 9b4a6e0d7c21
Create Date: 2026-08-12 22:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import dosehearth.db  # noqa: F401

revision: str = "c7f5a1e8d920"
down_revision: str | None = "9b4a6e0d7c21"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ai_settings",
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("base_url", sa.Text(), nullable=True),
        sa.Column("api_key", sa.Text(), nullable=True),
        sa.Column("ocr_model", sa.Text(), nullable=True),
        sa.Column("vision_model", sa.Text(), nullable=True),
        sa.Column("text_model", sa.Text(), nullable=True),
        sa.Column("request_timeout_seconds", sa.Integer(), nullable=False),
        sa.Column("updated_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("household_id"),
    )


def downgrade() -> None:
    op.drop_table("ai_settings")
