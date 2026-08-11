"""add credential recovery and sign-in throttling

Revision ID: e4e0a2db01f0
Revises: 173f0a1d426b
Create Date: 2026-08-11 20:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import dosehearth.db  # noqa: F401  (revisions reference the custom column types)

revision: str = 'e4e0a2db01f0'
down_revision: str | None = '173f0a1d426b'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('accounts', schema=None) as batch_op:
        # server_default backfills existing accounts as not needing a reset;
        # dropped immediately after since the ORM always supplies the value.
        batch_op.add_column(
            sa.Column(
                'password_reset_required',
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.alter_column('password_reset_required', server_default=None)

    with op.batch_alter_table('auth_sessions', schema=None) as batch_op:
        batch_op.add_column(sa.Column('client_label', sa.String(length=120), nullable=True))
        batch_op.add_column(
            sa.Column('last_used_at', dosehearth.db.UtcDateTime(), nullable=True)
        )

    op.create_table('login_attempts',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('login_name', sa.String(length=255), nullable=False),
    sa.Column('client_ip', sa.String(length=64), nullable=True),
    sa.Column('successful', sa.Boolean(), nullable=False),
    sa.Column('occurred_at', dosehearth.db.UtcDateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('login_attempts', schema=None) as batch_op:
        batch_op.create_index('login_attempts_client_ip_idx', ['client_ip', 'occurred_at'], unique=False)
        batch_op.create_index('login_attempts_login_name_idx', ['login_name', 'occurred_at'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('login_attempts', schema=None) as batch_op:
        batch_op.drop_index('login_attempts_login_name_idx')
        batch_op.drop_index('login_attempts_client_ip_idx')

    op.drop_table('login_attempts')

    with op.batch_alter_table('auth_sessions', schema=None) as batch_op:
        batch_op.drop_column('last_used_at')
        batch_op.drop_column('client_label')

    with op.batch_alter_table('accounts', schema=None) as batch_op:
        batch_op.drop_column('password_reset_required')
