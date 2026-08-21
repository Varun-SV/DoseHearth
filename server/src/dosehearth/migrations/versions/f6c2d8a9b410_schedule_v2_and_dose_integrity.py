"""schedule v2, routine anchors, and occurrence reconciliation

Revision ID: f6c2d8a9b410
Revises: d31a7b2c4e90
Create Date: 2026-08-21 14:10:00.000000
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC
from decimal import Decimal
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from alembic import op

import dosehearth.db

revision: str = "f6c2d8a9b410"
down_revision: str | None = "d31a7b2c4e90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEDULE_NAMESPACE = uuid.UUID("956d9a52-f891-5f89-9cb8-e4fbb3a35f3d")


def _derived_id(regimen_id: uuid.UUID | str, label: str) -> uuid.UUID:
    return uuid.uuid5(_SCHEDULE_NAMESPACE, f"{regimen_id}:{label}")


def _upgrade_schedule_documents() -> None:
    connection = op.get_bind()
    regimens = sa.table(
        "regimens",
        sa.column("id", sa.Uuid()),
        sa.column("schedule_rule", sa.JSON()),
        sa.column("dose_quantity", dosehearth.db.ExactDecimal()),
        sa.column("dose_unit", sa.Text()),
        sa.column("home_timezone", sa.Text()),
        sa.column("timezone_behavior", sa.String()),
        sa.column("start_at", dosehearth.db.UtcDateTime()),
    )
    rows = connection.execute(sa.select(regimens)).mappings()
    for row in rows:
        raw = row["schedule_rule"]
        if raw.get("version") == 2:
            continue
        regimen_id = row["id"]
        variant_id = _derived_id(regimen_id, "default-variant")
        rule_id = _derived_id(regimen_id, "default-rule")
        variant = {
            "variant_id": str(variant_id),
            "label": "Default dose",
            "prescribed_quantity": str(row["dose_quantity"]),
            "prescribed_unit": row["dose_unit"],
            "inventory_quantity": str(row["dose_quantity"]),
            "inventory_unit": row["dose_unit"],
        }
        kind = raw.get("kind")
        if kind == "fixed":
            start_at = row["start_at"]
            if start_at.tzinfo is None:
                start_at = start_at.replace(tzinfo=UTC)
            anchor_date = start_at.astimezone(ZoneInfo(row["home_timezone"])).date().isoformat()
            weekdays = list(raw.get("weekdays", range(7)))
            recurrence = (
                {"kind": "daily", "anchor_date": anchor_date, "interval": 1}
                if set(weekdays) == set(range(7))
                else {
                    "kind": "weekly",
                    "anchor_date": anchor_date,
                    "interval": 1,
                    "weekdays": weekdays,
                }
            )
            rule = {
                "kind": "calendar",
                "rule_id": str(rule_id),
                "dose_variant_id": str(variant_id),
                "local_times": raw["local_times"],
                "recurrence": recurrence,
                "included_dates": [],
                "excluded_dates": [],
                "active_from": None,
                "active_until": None,
                "ambiguous_time_policy": raw.get("ambiguous_time_policy", "earlier"),
            }
        elif kind == "interval":
            rule = {
                "kind": "elapsed_interval",
                "rule_id": str(rule_id),
                "dose_variant_id": str(variant_id),
                "anchor_utc": raw["anchor_utc"],
                "every_minutes": str(Decimal(str(raw["every_hours"])) * Decimal(60)),
            }
        elif kind == "prn":
            rule = {
                "kind": "prn",
                "rule_id": str(rule_id),
                "dose_variant_id": str(variant_id),
                "max_doses": raw["max_doses"],
                "rolling_window_hours": str(raw["rolling_window_hours"]),
                "minimum_interval_hours": (
                    str(raw["minimum_interval_hours"])
                    if raw.get("minimum_interval_hours") is not None
                    else None
                ),
            }
        else:
            raise RuntimeError(f"cannot migrate unsupported schedule rule {kind!r}")

        connection.execute(
            regimens.update()
            .where(regimens.c.id == regimen_id)
            .values(schedule_rule={"version": 2, "dose_variants": [variant], "rules": [rule]})
        )


def _upgrade_dose_rows() -> None:
    connection = op.get_bind()
    dose_events = sa.table(
        "dose_events",
        sa.column("id", sa.Uuid()),
        sa.column("household_id", sa.Uuid()),
        sa.column("regimen_id", sa.Uuid()),
        sa.column("occurrence_id", sa.Uuid()),
        sa.column("action", sa.String()),
        sa.column("occurred_at", dosehearth.db.UtcDateTime()),
        sa.column("recorded_at", dosehearth.db.UtcDateTime()),
        sa.column("occurrence_kind", sa.String()),
        sa.column("rule_id", sa.Uuid()),
        sa.column("dose_variant_id", sa.Uuid()),
        sa.column("scheduled_at", dosehearth.db.UtcDateTime()),
        sa.column("nominal_slot", sa.String()),
        sa.column("revision", sa.Integer()),
        sa.column("inventory_status", sa.String()),
    )
    transactions = sa.table(
        "inventory_transactions",
        sa.column("dose_event_id", sa.Uuid()),
    )
    applied_ids = set(
        connection.scalars(
            sa.select(transactions.c.dose_event_id).where(
                transactions.c.dose_event_id.is_not(None)
            )
        )
    )
    rows = connection.execute(
        sa.select(dose_events).order_by(
            dose_events.c.household_id,
            dose_events.c.occurrence_id,
            dose_events.c.recorded_at,
            dose_events.c.id,
        )
    ).mappings()
    revisions: defaultdict[tuple[uuid.UUID, uuid.UUID], int] = defaultdict(int)
    for row in rows:
        key = (row["household_id"], row["occurrence_id"])
        revisions[key] += 1
        inventory_status = "not_required"
        if row["action"] == "taken":
            inventory_status = (
                "applied" if row["id"] in applied_ids else "needs_stock_reconciliation"
            )
        connection.execute(
            dose_events.update()
            .where(dose_events.c.id == row["id"])
            .values(
                occurrence_kind="scheduled",
                rule_id=_derived_id(row["regimen_id"], "default-rule"),
                dose_variant_id=_derived_id(row["regimen_id"], "default-variant"),
                scheduled_at=row["occurred_at"],
                nominal_slot=f"legacy:{row['occurrence_id']}",
                revision=revisions[key],
                inventory_status=inventory_status,
            )
        )


def _create_occurrence_states() -> None:
    connection = op.get_bind()
    dose_events = sa.table(
        "dose_events",
        sa.column("id", sa.Uuid()),
        sa.column("household_id", sa.Uuid()),
        sa.column("profile_id", sa.Uuid()),
        sa.column("regimen_id", sa.Uuid()),
        sa.column("occurrence_id", sa.Uuid()),
        sa.column("revision", sa.Integer()),
        sa.column("action", sa.String()),
        sa.column("inventory_status", sa.String()),
        sa.column("recorded_at", dosehearth.db.UtcDateTime()),
    )
    states = sa.table(
        "occurrence_states",
        sa.column("id", sa.Uuid()),
        sa.column("household_id", sa.Uuid()),
        sa.column("profile_id", sa.Uuid()),
        sa.column("regimen_id", sa.Uuid()),
        sa.column("occurrence_id", sa.Uuid()),
        sa.column("current_event_id", sa.Uuid()),
        sa.column("revision", sa.Integer()),
        sa.column("action", sa.String()),
        sa.column("inventory_status", sa.String()),
        sa.column("updated_at", dosehearth.db.UtcDateTime()),
    )
    latest: dict[tuple[uuid.UUID, uuid.UUID], sa.RowMapping] = {}
    for row in connection.execute(sa.select(dose_events)).mappings():
        key = (row["household_id"], row["occurrence_id"])
        if key not in latest or row["revision"] > latest[key]["revision"]:
            latest[key] = row
    for row in latest.values():
        connection.execute(
            states.insert().values(
                id=uuid.uuid4(),
                household_id=row["household_id"],
                profile_id=row["profile_id"],
                regimen_id=row["regimen_id"],
                occurrence_id=row["occurrence_id"],
                current_event_id=row["id"],
                revision=row["revision"],
                action=row["action"],
                inventory_status=row["inventory_status"],
                updated_at=row["recorded_at"],
            )
        )


def upgrade() -> None:
    _upgrade_schedule_documents()

    with op.batch_alter_table("stock_lots") as batch_op:
        batch_op.add_column(sa.Column("version", sa.Integer(), server_default="1", nullable=False))

    op.create_table(
        "routine_anchors",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("label", sa.String(length=120), nullable=False),
        sa.Column("default_local_time", sa.Time(timezone=False), nullable=False),
        sa.Column("archived_at", dosehearth.db.UtcDateTime(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.Column("updated_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.ForeignKeyConstraint(["created_by"], ["accounts.id"]),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_id"], ["profiles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "routine_anchors_household_profile_idx",
        "routine_anchors",
        ["household_id", "profile_id"],
    )
    op.create_table(
        "routine_anchor_overrides",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("routine_anchor_id", sa.Uuid(), nullable=False),
        sa.Column("local_date", sa.Date(), nullable=False),
        sa.Column("local_time", sa.Time(timezone=False), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.ForeignKeyConstraint(["created_by"], ["accounts.id"]),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["routine_anchor_id"], ["routine_anchors.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "household_id",
            "routine_anchor_id",
            "local_date",
            name="routine_anchor_overrides_date_key",
        ),
    )
    op.create_table(
        "routine_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("routine_anchor_id", sa.Uuid(), nullable=False),
        sa.Column("occurred_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.Column("recorded_by", sa.Uuid(), nullable=True),
        sa.Column("device_id", sa.Uuid(), nullable=False),
        sa.Column("device_sequence", sa.Integer(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_id"], ["profiles.id"]),
        sa.ForeignKeyConstraint(["recorded_by"], ["accounts.id"]),
        sa.ForeignKeyConstraint(["routine_anchor_id"], ["routine_anchors.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "household_id", "device_id", "device_sequence", name="routine_events_device_seq_key"
        ),
    )
    op.create_index(
        "routine_events_household_profile_time_idx",
        "routine_events",
        ["household_id", "profile_id", "occurred_at"],
    )
    op.create_table(
        "travel_contexts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("effective_from", dosehearth.db.UtcDateTime(), nullable=False),
        sa.Column("effective_until", dosehearth.db.UtcDateTime(), nullable=True),
        sa.Column("verified_by", sa.Uuid(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.CheckConstraint(
            "effective_until IS NULL OR effective_until > effective_from",
            name="travel_contexts_effective_range_check",
        ),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_id"], ["profiles.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["verified_by"], ["accounts.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "travel_contexts_household_profile_time_idx",
        "travel_contexts",
        ["household_id", "profile_id", "effective_from"],
    )

    with op.batch_alter_table("dose_events") as batch_op:
        batch_op.add_column(
            sa.Column("occurrence_kind", sa.String(length=32), server_default="scheduled")
        )
        batch_op.add_column(sa.Column("rule_id", sa.Uuid(), nullable=True))
        batch_op.add_column(sa.Column("dose_variant_id", sa.Uuid(), nullable=True))
        batch_op.add_column(sa.Column("scheduled_at", dosehearth.db.UtcDateTime(), nullable=True))
        batch_op.add_column(sa.Column("nominal_slot", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("revision", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("supersedes_event_id", sa.Uuid(), nullable=True))
        batch_op.add_column(
            sa.Column(
                "inventory_status", sa.String(length=48), server_default="not_required"
            )
        )

    _upgrade_dose_rows()

    with op.batch_alter_table("dose_events") as batch_op:
        batch_op.alter_column("occurrence_kind", nullable=False)
        batch_op.alter_column("rule_id", nullable=False)
        batch_op.alter_column("dose_variant_id", nullable=False)
        batch_op.alter_column("revision", nullable=False)
        batch_op.alter_column("inventory_status", nullable=False)
        batch_op.create_foreign_key(
            "dose_events_supersedes_event_fkey",
            "dose_events",
            ["supersedes_event_id"],
            ["id"],
        )
        batch_op.drop_constraint("dose_events_action_check", type_="check")
        batch_op.create_check_constraint(
            "dose_events_action_check",
            "action IN ('taken', 'skipped', 'refused', 'held', 'vomited', 'missed', 'other')",
        )
        batch_op.create_check_constraint(
            "dose_events_occurrence_kind_check",
            "occurrence_kind IN ('scheduled', 'prn')",
        )
        batch_op.create_check_constraint(
            "dose_events_inventory_status_check",
            "inventory_status IN ('not_required', 'applied', 'needs_stock_reconciliation', "
            "'conversion_error', 'compensated', 'compensation_error', "
            "'manually_reconciled')",
        )
        batch_op.create_unique_constraint(
            "dose_events_occurrence_revision_key",
            ["household_id", "occurrence_id", "revision"],
        )

    op.create_table(
        "occurrence_states",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("regimen_id", sa.Uuid(), nullable=False),
        sa.Column("occurrence_id", sa.Uuid(), nullable=False),
        sa.Column("current_event_id", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("inventory_status", sa.String(length=48), nullable=False),
        sa.Column("updated_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.ForeignKeyConstraint(["current_event_id"], ["dose_events.id"]),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_id"], ["profiles.id"]),
        sa.ForeignKeyConstraint(["regimen_id"], ["regimens.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "household_id",
            "occurrence_id",
            name="occurrence_states_household_occurrence_key",
        ),
    )
    op.create_index(
        "occurrence_states_household_attention_idx",
        "occurrence_states",
        ["household_id", "inventory_status"],
    )
    _create_occurrence_states()

    with op.batch_alter_table("inventory_transactions") as batch_op:
        batch_op.add_column(sa.Column("reverses_transaction_id", sa.Uuid(), nullable=True))
        batch_op.create_foreign_key(
            "inventory_transactions_reverses_fkey",
            "inventory_transactions",
            ["reverses_transaction_id"],
            ["id"],
        )


def downgrade() -> None:
    with op.batch_alter_table("inventory_transactions") as batch_op:
        batch_op.drop_constraint("inventory_transactions_reverses_fkey", type_="foreignkey")
        batch_op.drop_column("reverses_transaction_id")

    op.drop_index("occurrence_states_household_attention_idx", table_name="occurrence_states")
    op.drop_table("occurrence_states")
    with op.batch_alter_table("dose_events") as batch_op:
        batch_op.drop_constraint("dose_events_occurrence_revision_key", type_="unique")
        batch_op.drop_constraint("dose_events_inventory_status_check", type_="check")
        batch_op.drop_constraint("dose_events_occurrence_kind_check", type_="check")
        batch_op.drop_constraint("dose_events_action_check", type_="check")
        batch_op.create_check_constraint(
            "dose_events_action_check", "action IN ('taken', 'skipped', 'refused', 'missed')"
        )
        batch_op.drop_constraint("dose_events_supersedes_event_fkey", type_="foreignkey")
        batch_op.drop_column("inventory_status")
        batch_op.drop_column("supersedes_event_id")
        batch_op.drop_column("revision")
        batch_op.drop_column("nominal_slot")
        batch_op.drop_column("scheduled_at")
        batch_op.drop_column("dose_variant_id")
        batch_op.drop_column("rule_id")
        batch_op.drop_column("occurrence_kind")

    op.drop_index("routine_events_household_profile_time_idx", table_name="routine_events")
    op.drop_table("routine_events")
    op.drop_index(
        "travel_contexts_household_profile_time_idx", table_name="travel_contexts"
    )
    op.drop_table("travel_contexts")
    op.drop_table("routine_anchor_overrides")
    op.drop_index("routine_anchors_household_profile_idx", table_name="routine_anchors")
    op.drop_table("routine_anchors")

    with op.batch_alter_table("stock_lots") as batch_op:
        batch_op.drop_column("version")
