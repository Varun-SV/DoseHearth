"""merge PR41/PR42 allowed_actions and reminder_policy head with PR43 release hardening head

Revision ID: b49d78fc19c3
Revises: 67020aaaedf7, b93d4e5f6a70
Create Date: 2026-09-01 06:13:15.755766
"""

from __future__ import annotations

from collections.abc import Sequence

revision: str = "b49d78fc19c3"
down_revision: str | None = ("67020aaaedf7", "b93d4e5f6a70")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
