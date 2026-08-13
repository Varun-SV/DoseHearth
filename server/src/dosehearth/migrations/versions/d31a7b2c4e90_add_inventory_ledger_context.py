"""add inventory ledger context

Revision ID: d31a7b2c4e90
Revises: c7f5a1e8d920
Create Date: 2026-08-13 11:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import dosehearth.db

revision: str = "d31a7b2c4e90"
down_revision: str | None = "c7f5a1e8d920"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("inventory_transactions") as batch_op:
        batch_op.add_column(sa.Column("actor_account_id", sa.Uuid(), nullable=True))
        batch_op.add_column(
            sa.Column("quantity_before", dosehearth.db.ExactDecimal(), nullable=True)
        )
        batch_op.add_column(
            sa.Column("quantity_after", dosehearth.db.ExactDecimal(), nullable=True)
        )
        batch_op.add_column(sa.Column("note", sa.Text(), nullable=True))
        batch_op.create_foreign_key(
            "inventory_transactions_actor_account_id_fkey",
            "accounts",
            ["actor_account_id"],
            ["id"],
        )


def downgrade() -> None:
    with op.batch_alter_table("inventory_transactions") as batch_op:
        batch_op.drop_constraint(
            "inventory_transactions_actor_account_id_fkey", type_="foreignkey"
        )
        batch_op.drop_column("note")
        batch_op.drop_column("quantity_after")
        batch_op.drop_column("quantity_before")
        batch_op.drop_column("actor_account_id")
