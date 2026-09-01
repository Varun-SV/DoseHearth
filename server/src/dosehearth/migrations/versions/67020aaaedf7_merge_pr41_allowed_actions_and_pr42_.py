"""merge PR41 allowed_actions and PR42 reminder_policy heads

Revision ID: 67020aaaedf7
Revises: 5cb9b15fd8fa, a82f51c7d300
Create Date: 2026-09-01 05:29:38.770409
"""

from __future__ import annotations

from collections.abc import Sequence

revision: str = "67020aaaedf7"
down_revision: str | None = ("5cb9b15fd8fa", "a82f51c7d300")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
