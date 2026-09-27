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
    # Losing a restriction is not a neutral loss. A non-null allowed_actions
    # is a deliberate narrowing of what may be recorded against a medication
    # -- the older server has no column to read it from, so dropping it
    # silently widens every restricted regimen back to the full set of
    # outcomes. "Never misrepresents data" was the wrong test: the risk here
    # is not a wrong value, it is a permission the operator believes is still
    # in force after the rollback.
    #
    # Rows that never carried a policy downgrade cleanly, because for them the
    # old server's behaviour and the new one's already agree.
    connection = op.get_bind()
    regimens = sa.table(
        "regimens",
        sa.column("id", sa.Uuid()),
        sa.column("allowed_actions", sa.JSON()),
    )
    restricted = [
        str(row["id"])
        for row in connection.execute(
            sa.select(regimens).where(regimens.c.allowed_actions.is_not(None))
        ).mappings()
    ]
    if restricted:
        listed = ", ".join(sorted(restricted)[:10])
        suffix = "" if len(restricted) <= 10 else f" (and {len(restricted) - 10} more)"
        raise RuntimeError(
            f"cannot downgrade: {len(restricted)} regimen(s) restrict which dose "
            f"outcomes may be recorded, and the older schema has no column to "
            f"enforce that -- rolling back would silently re-permit every outcome "
            f"on them. Clear allowed_actions on these regimens while still running "
            f"this build if the restriction is no longer wanted, then downgrade: "
            f"{listed}{suffix}"
        )
    with op.batch_alter_table("regimens") as batch_op:
        batch_op.drop_column("allowed_actions")
