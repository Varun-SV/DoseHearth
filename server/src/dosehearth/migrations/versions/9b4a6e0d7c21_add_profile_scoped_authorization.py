"""add profile-scoped authorization

Revision ID: 9b4a6e0d7c21
Revises: e4e0a2db01f0
Create Date: 2026-08-12 10:15:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import dosehearth.db  # noqa: F401

revision: str = "9b4a6e0d7c21"
down_revision: str | None = "e4e0a2db01f0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "account_profile_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.ForeignKeyConstraint(["account_id"], ["accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_id"], ["profiles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "household_id", "account_id", name="account_profile_links_household_account_key"
        ),
        sa.UniqueConstraint(
            "household_id", "profile_id", name="account_profile_links_household_profile_key"
        ),
    )
    op.create_index(
        "account_profile_links_household_idx",
        "account_profile_links",
        ["household_id"],
        unique=False,
    )

    op.create_table(
        "profile_access_grants",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.ForeignKeyConstraint(["account_id"], ["accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_id"], ["profiles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "household_id",
            "account_id",
            "profile_id",
            name="profile_access_grants_household_account_profile_key",
        ),
    )
    op.create_index(
        "profile_access_grants_household_account_idx",
        "profile_access_grants",
        ["household_id", "account_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("profile_access_grants_household_account_idx", table_name="profile_access_grants")
    op.drop_table("profile_access_grants")
    op.drop_index("account_profile_links_household_idx", table_name="account_profile_links")
    op.drop_table("account_profile_links")
