"""Bind mobile push subscriptions to their creating auth session.

Revision ID: d91e8b5f7a20
Revises: c82fa619d304
"""

import sqlalchemy as sa
from alembic import op

revision = "d91e8b5f7a20"
down_revision = "c82fa619d304"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("push_subscriptions") as batch:
        batch.add_column(sa.Column("auth_session_id", sa.Uuid(), nullable=True))
        batch.create_foreign_key(
            "push_subscriptions_auth_session_fk",
            "auth_sessions",
            ["auth_session_id"],
            ["id"],
            ondelete="CASCADE",
        )
    op.create_index(
        "push_subscriptions_auth_session_idx",
        "push_subscriptions",
        ["auth_session_id"],
    )
    # Existing opaque handles cannot be attributed to one still-live login.
    # Disable them rather than guessing; the app will exchange its provider
    # token again the next time that device has an authenticated session.
    op.execute(sa.text("UPDATE push_subscriptions SET enabled = false"))


def downgrade() -> None:
    op.drop_index("push_subscriptions_auth_session_idx", table_name="push_subscriptions")
    with op.batch_alter_table("push_subscriptions") as batch:
        batch.drop_constraint("push_subscriptions_auth_session_fk", type_="foreignkey")
        batch.drop_column("auth_session_id")
