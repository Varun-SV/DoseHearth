"""reminder interactions, caregiver escalation, and delivery adapters

Revision ID: a82f51c7d300
Revises: f6c2d8a9b410
Create Date: 2026-08-21 17:10:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import dosehearth.db

revision: str = "a82f51c7d300"
down_revision: str | None = "f6c2d8a9b410"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    default_policy = (
        '{"enabled": true, "due_grace_minutes": 60, '
        '"re_alert_interval_minutes": 15, "max_re_alerts": 2, '
        '"escalation_after_minutes": 90, "channels": ["in_app"]}'
    )
    with op.batch_alter_table("regimens") as batch_op:
        batch_op.add_column(
            sa.Column(
                "reminder_policy",
                sa.JSON(),
                nullable=False,
                server_default=default_policy,
            )
        )

    with op.batch_alter_table("households") as batch_op:
        batch_op.add_column(
            sa.Column("reminders_advanced_through", dosehearth.db.UtcDateTime(), nullable=True)
        )

    op.create_table(
        "reminder_interactions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("regimen_id", sa.Uuid(), nullable=False),
        sa.Column("occurrence_id", sa.Uuid(), nullable=False),
        sa.Column("scheduled_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.Column("interaction", sa.String(length=32), nullable=False),
        sa.Column("snooze_until", dosehearth.db.UtcDateTime(), nullable=True),
        sa.Column("occurred_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.Column("recorded_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.Column("recorded_by", sa.Uuid(), nullable=True),
        sa.Column("device_id", sa.Uuid(), nullable=False),
        sa.Column("device_sequence", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "interaction IN ('shown', 'dismissed', 'snoozed', 're_alerted')",
            name="reminder_interactions_kind_check",
        ),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_id"], ["profiles.id"]),
        sa.ForeignKeyConstraint(["recorded_by"], ["accounts.id"]),
        sa.ForeignKeyConstraint(["regimen_id"], ["regimens.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "household_id",
            "device_id",
            "device_sequence",
            name="reminder_interactions_device_seq_key",
        ),
    )
    op.create_index(
        "reminder_interactions_household_occurrence_idx",
        "reminder_interactions",
        ["household_id", "occurrence_id"],
    )

    op.create_table(
        "reminder_states",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("regimen_id", sa.Uuid(), nullable=False),
        sa.Column("occurrence_id", sa.Uuid(), nullable=False),
        sa.Column("scheduled_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("re_alert_count", sa.Integer(), nullable=False),
        sa.Column("next_alert_at", dosehearth.db.UtcDateTime(), nullable=True),
        sa.Column("snoozed_until", dosehearth.db.UtcDateTime(), nullable=True),
        sa.Column("last_interaction_id", sa.Uuid(), nullable=True),
        sa.Column("updated_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'due', 'snoozed', 'escalation_due', "
            "'notified', 'acknowledged', 'resolved')",
            name="reminder_states_status_check",
        ),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["last_interaction_id"], ["reminder_interactions.id"]),
        sa.ForeignKeyConstraint(["profile_id"], ["profiles.id"]),
        sa.ForeignKeyConstraint(["regimen_id"], ["regimens.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "household_id", "occurrence_id", name="reminder_states_occurrence_key"
        ),
    )
    op.create_index(
        "reminder_states_household_status_idx",
        "reminder_states",
        ["household_id", "status"],
    )

    op.create_table(
        "caregiver_alerts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("regimen_id", sa.Uuid(), nullable=False),
        sa.Column("occurrence_id", sa.Uuid(), nullable=False),
        sa.Column("scheduled_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.String(length=64), nullable=False),
        sa.Column("acknowledged_by", sa.Uuid(), nullable=True),
        sa.Column("acknowledged_at", dosehearth.db.UtcDateTime(), nullable=True),
        sa.Column("resolved_at", dosehearth.db.UtcDateTime(), nullable=True),
        sa.Column("created_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.Column("updated_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.CheckConstraint(
            "status IN ('open', 'acknowledged', 'resolved')",
            name="caregiver_alerts_status_check",
        ),
        sa.ForeignKeyConstraint(["acknowledged_by"], ["accounts.id"]),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_id"], ["profiles.id"]),
        sa.ForeignKeyConstraint(["regimen_id"], ["regimens.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "household_id", "occurrence_id", name="caregiver_alerts_occurrence_key"
        ),
    )
    op.create_index(
        "caregiver_alerts_household_status_idx",
        "caregiver_alerts",
        ["household_id", "status"],
    )

    op.create_table(
        "push_subscriptions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("device_id", sa.Uuid(), nullable=False),
        sa.Column("platform", sa.String(length=16), nullable=False),
        sa.Column("opaque_handle", sa.String(length=512), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.Column("updated_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.CheckConstraint(
            "platform IN ('android', 'ios')", name="push_subscriptions_platform_check"
        ),
        sa.ForeignKeyConstraint(["account_id"], ["accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "household_id",
            "account_id",
            "device_id",
            name="push_subscriptions_device_key",
        ),
    )
    op.create_index(
        "push_subscriptions_household_idx",
        "push_subscriptions",
        ["household_id"],
    )

    op.create_table(
        "notification_settings",
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("relay_mode", sa.String(length=32), nullable=False),
        sa.Column("relay_url", sa.Text(), nullable=True),
        sa.Column("relay_token", sa.Text(), nullable=True),
        sa.Column("smtp_enabled", sa.Boolean(), nullable=False),
        sa.Column("smtp_host", sa.String(length=255), nullable=True),
        sa.Column("smtp_port", sa.Integer(), nullable=False),
        sa.Column("smtp_security", sa.String(length=16), nullable=False),
        sa.Column("smtp_username", sa.Text(), nullable=True),
        sa.Column("smtp_password", sa.Text(), nullable=True),
        sa.Column("smtp_from_address", sa.String(length=320), nullable=True),
        sa.Column("smtp_recipients", sa.JSON(), nullable=False),
        sa.Column("webhook_enabled", sa.Boolean(), nullable=False),
        sa.Column("webhook_url", sa.Text(), nullable=True),
        sa.Column("webhook_secret", sa.Text(), nullable=True),
        sa.Column("updated_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.CheckConstraint(
            "relay_mode IN ('disabled', 'self_hosted', 'hosted_opaque')",
            name="notification_settings_relay_mode_check",
        ),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("household_id"),
    )

    op.create_table(
        "notification_deliveries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("alert_id", sa.Uuid(), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("recipient_key", sa.String(length=512), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.Column("delivered_at", dosehearth.db.UtcDateTime(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.CheckConstraint(
            "channel IN ('push', 'smtp', 'webhook')",
            name="notification_deliveries_channel_check",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'delivered', 'failed', 'cancelled')",
            name="notification_deliveries_status_check",
        ),
        sa.ForeignKeyConstraint(
            ["alert_id"], ["caregiver_alerts.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "alert_id",
            "channel",
            "recipient_key",
            name="notification_deliveries_target_key",
        ),
    )
    op.create_index(
        "notification_deliveries_pending_idx",
        "notification_deliveries",
        ["status", "next_attempt_at"],
    )


def downgrade() -> None:
    op.drop_index("notification_deliveries_pending_idx", table_name="notification_deliveries")
    op.drop_table("notification_deliveries")
    op.drop_table("notification_settings")
    op.drop_index("push_subscriptions_household_idx", table_name="push_subscriptions")
    op.drop_table("push_subscriptions")
    op.drop_index("caregiver_alerts_household_status_idx", table_name="caregiver_alerts")
    op.drop_table("caregiver_alerts")
    op.drop_index("reminder_states_household_status_idx", table_name="reminder_states")
    op.drop_table("reminder_states")
    op.drop_index(
        "reminder_interactions_household_occurrence_idx",
        table_name="reminder_interactions",
    )
    op.drop_table("reminder_interactions")
    with op.batch_alter_table("households") as batch_op:
        batch_op.drop_column("reminders_advanced_through")
    with op.batch_alter_table("regimens") as batch_op:
        batch_op.drop_column("reminder_policy")
