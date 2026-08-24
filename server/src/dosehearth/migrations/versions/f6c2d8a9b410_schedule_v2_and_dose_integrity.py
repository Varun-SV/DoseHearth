"""schedule v2, routine anchors, and occurrence reconciliation

Revision ID: f6c2d8a9b410
Revises: d31a7b2c4e90
Create Date: 2026-08-21 14:10:00.000000
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo, available_timezones

import sqlalchemy as sa
from alembic import op

import dosehearth.db

revision: str = "f6c2d8a9b410"
down_revision: str | None = "d31a7b2c4e90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEDULE_NAMESPACE = uuid.UUID("956d9a52-f891-5f89-9cb8-e4fbb3a35f3d")
_MAX_LEGACY_INTERVAL_CANDIDATES = 2_000_000


@dataclass(frozen=True, slots=True)
class _LegacyRegimen:
    regimen_id: uuid.UUID
    schedule_rule: dict[str, object]
    start_at: datetime
    home_timezone: str
    timezone_behavior: str
    rule_id: uuid.UUID
    variant_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class _MigratedOccurrence:
    occurrence_id: uuid.UUID
    scheduled_at: datetime
    nominal_slot: str


def _derived_id(regimen_id: uuid.UUID | str, label: str) -> uuid.UUID:
    return uuid.uuid5(_SCHEDULE_NAMESPACE, f"{regimen_id}:{label}")


def _uuid(value: uuid.UUID | str) -> uuid.UUID:
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


def _aware_datetime(value: datetime | str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


def _timedelta_microseconds(value: timedelta) -> int:
    return ((value.days * 86_400) + value.seconds) * 1_000_000 + value.microseconds


def _valid_local_candidates(nominal: datetime, zone: ZoneInfo) -> list[datetime]:
    candidates: dict[datetime, datetime] = {}
    for fold in (0, 1):
        aware = nominal.replace(tzinfo=zone, fold=fold)
        utc_value = aware.astimezone(UTC)
        round_trip = utc_value.astimezone(zone).replace(tzinfo=None)
        if round_trip == nominal:
            candidates[utc_value] = aware
    return list(candidates.values())


def _resolve_local_time(nominal: datetime, zone: ZoneInfo, policy: str) -> datetime:
    candidates = _valid_local_candidates(nominal, zone)
    if not candidates:
        shifted = nominal
        for _ in range(180):
            shifted += timedelta(minutes=1)
            candidates = _valid_local_candidates(shifted, zone)
            if candidates:
                break
        else:
            raise RuntimeError(f"could not resolve legacy local time {nominal!s} in {zone.key}")
    ordered = sorted(candidates, key=lambda candidate: candidate.astimezone(UTC))
    return ordered[0] if policy == "earlier" else ordered[-1]


def _legacy_fixed_id(
    regimen_id: uuid.UUID,
    nominal: datetime,
    zone_name: str,
    scheduled_at: datetime,
) -> uuid.UUID:
    key = (
        f"{regimen_id}:{regimen_id}:fixed:{nominal.isoformat()}:"
        f"{zone_name}:{scheduled_at.isoformat()}:default"
    )
    return uuid.uuid5(_SCHEDULE_NAMESPACE, key)


def _legacy_interval_id(
    regimen_id: uuid.UUID,
    index: int,
    scheduled_at: datetime,
) -> uuid.UUID:
    key = (
        f"{regimen_id}:{regimen_id}:interval:{index}:"
        f"{scheduled_at.isoformat()}:default"
    )
    return uuid.uuid5(_SCHEDULE_NAMESPACE, key)


def _v2_calendar_id(regimen: _LegacyRegimen, nominal_slot: str) -> uuid.UUID:
    key = (
        f"{regimen.regimen_id}:{regimen.rule_id}:calendar:"
        f"{nominal_slot}:{regimen.variant_id}"
    )
    return uuid.uuid5(_SCHEDULE_NAMESPACE, key)


def _v2_interval_id(regimen: _LegacyRegimen, index: int) -> uuid.UUID:
    key = (
        f"{regimen.regimen_id}:{regimen.rule_id}:interval:"
        f"{index}:{regimen.variant_id}"
    )
    return uuid.uuid5(_SCHEDULE_NAMESPACE, key)


def _map_legacy_fixed_occurrences(
    regimen: _LegacyRegimen,
    target_ids: set[uuid.UUID],
    horizon: datetime,
) -> dict[uuid.UUID, _MigratedOccurrence]:
    raw = regimen.schedule_rule
    local_times = tuple(time.fromisoformat(str(item)) for item in raw["local_times"])  # type: ignore[index]
    weekdays = set(int(item) for item in raw.get("weekdays", range(7)))  # type: ignore[arg-type]
    policy = str(raw.get("ambiguous_time_policy", "earlier"))
    unresolved = set(target_ids)
    mappings: dict[uuid.UUID, _MigratedOccurrence] = {}

    zone_names = [regimen.home_timezone]
    if regimen.timezone_behavior == "travel_local":
        # V1 accepted a request-scoped travel timezone but did not persist it.
        # Only legacy rows that need matching pay the cost of trying the other
        # IANA zones, and we stop as soon as every historical ID is proven.
        zone_names.extend(
            name for name in sorted(available_timezones()) if name != regimen.home_timezone
        )

    start_utc = regimen.start_at.astimezone(UTC)
    horizon_utc = horizon.astimezone(UTC)
    for zone_name in zone_names:
        if not unresolved:
            break
        zone = ZoneInfo(zone_name)
        current = start_utc.astimezone(zone).date() - timedelta(days=1)
        final = horizon_utc.astimezone(zone).date() + timedelta(days=1)
        while current <= final and unresolved:
            if current.weekday() in weekdays:
                for local_time in local_times:
                    nominal = datetime.combine(current, local_time)
                    aware = _resolve_local_time(nominal, zone, policy)
                    scheduled_at = aware.astimezone(UTC)
                    if scheduled_at < start_utc or scheduled_at > horizon_utc:
                        continue
                    legacy_id = _legacy_fixed_id(
                        regimen.regimen_id,
                        nominal,
                        zone_name,
                        scheduled_at,
                    )
                    if legacy_id not in unresolved:
                        continue
                    nominal_slot = nominal.isoformat()
                    mappings[legacy_id] = _MigratedOccurrence(
                        occurrence_id=_v2_calendar_id(regimen, nominal_slot),
                        scheduled_at=scheduled_at,
                        nominal_slot=nominal_slot,
                    )
                    unresolved.remove(legacy_id)
            current += timedelta(days=1)

    if unresolved:
        missing = ", ".join(sorted(str(item) for item in unresolved))
        raise RuntimeError(
            "cannot safely migrate legacy fixed occurrence IDs for regimen "
            f"{regimen.regimen_id}: {missing}"
        )
    return mappings


def _map_legacy_interval_occurrences(
    regimen: _LegacyRegimen,
    target_ids: set[uuid.UUID],
    horizon: datetime,
) -> dict[uuid.UUID, _MigratedOccurrence]:
    raw = regimen.schedule_rule
    anchor = _aware_datetime(raw["anchor_utc"]).astimezone(UTC)  # type: ignore[arg-type,index]
    every = timedelta(hours=float(Decimal(str(raw["every_hours"]))))  # type: ignore[index]
    interval_us = _timedelta_microseconds(every)
    if interval_us <= 0:
        raise RuntimeError(f"legacy regimen {regimen.regimen_id} has a non-positive interval")

    offset_us = _timedelta_microseconds(regimen.start_at.astimezone(UTC) - anchor)
    first_index = max(0, -(-offset_us // interval_us)) if offset_us > 0 else 0
    horizon_utc = horizon.astimezone(UTC)
    horizon_us = _timedelta_microseconds(horizon_utc - anchor)
    last_index = horizon_us // interval_us if horizon_us >= 0 else -1
    candidate_count = max(0, last_index - first_index + 1)
    if candidate_count > _MAX_LEGACY_INTERVAL_CANDIDATES:
        raise RuntimeError(
            "cannot safely migrate legacy interval regimen "
            f"{regimen.regimen_id}: {candidate_count} candidate occurrences exceed the "
            f"migration safety limit of {_MAX_LEGACY_INTERVAL_CANDIDATES}"
        )

    unresolved = set(target_ids)
    mappings: dict[uuid.UUID, _MigratedOccurrence] = {}
    for index in range(first_index, last_index + 1):
        if not unresolved:
            break
        scheduled_at = anchor + (every * index)
        legacy_id = _legacy_interval_id(regimen.regimen_id, index, scheduled_at)
        if legacy_id not in unresolved:
            continue
        mappings[legacy_id] = _MigratedOccurrence(
            occurrence_id=_v2_interval_id(regimen, index),
            scheduled_at=scheduled_at,
            nominal_slot=f"interval:{index}",
        )
        unresolved.remove(legacy_id)

    if unresolved:
        missing = ", ".join(sorted(str(item) for item in unresolved))
        raise RuntimeError(
            "cannot safely migrate legacy interval occurrence IDs for regimen "
            f"{regimen.regimen_id}: {missing}"
        )
    return mappings


def _map_legacy_scheduled_occurrences(
    regimen: _LegacyRegimen,
    target_ids: set[uuid.UUID],
    horizon: datetime,
) -> dict[uuid.UUID, _MigratedOccurrence]:
    kind = str(regimen.schedule_rule.get("kind"))
    if kind == "fixed":
        return _map_legacy_fixed_occurrences(regimen, target_ids, horizon)
    if kind == "interval":
        return _map_legacy_interval_occurrences(regimen, target_ids, horizon)
    raise RuntimeError(
        f"cannot map scheduled occurrence IDs for legacy schedule kind {kind!r}"
    )


def _upgrade_schedule_documents() -> dict[uuid.UUID, _LegacyRegimen]:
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
    legacy_regimens: dict[uuid.UUID, _LegacyRegimen] = {}
    rows = connection.execute(sa.select(regimens)).mappings()
    for row in rows:
        raw = row["schedule_rule"]
        if raw.get("version") == 2:
            continue
        regimen_id = _uuid(row["id"])
        variant_id = _derived_id(regimen_id, "default-variant")
        rule_id = _derived_id(regimen_id, "default-rule")
        start_at = _aware_datetime(row["start_at"])
        legacy_regimens[regimen_id] = _LegacyRegimen(
            regimen_id=regimen_id,
            schedule_rule=dict(raw),
            start_at=start_at,
            home_timezone=row["home_timezone"],
            timezone_behavior=row["timezone_behavior"],
            rule_id=rule_id,
            variant_id=variant_id,
        )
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
            .where(regimens.c.id == row["id"])
            .values(schedule_rule={"version": 2, "dose_variants": [variant], "rules": [rule]})
        )
    return legacy_regimens


def _upgrade_dose_rows(legacy_regimens: dict[uuid.UUID, _LegacyRegimen]) -> None:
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
    rows = list(connection.execute(sa.select(dose_events)).mappings())

    targets_by_regimen: defaultdict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    horizon_by_regimen: dict[uuid.UUID, datetime] = {}
    migration_now = datetime.now(UTC)
    for row in rows:
        regimen_id = _uuid(row["regimen_id"])
        regimen = legacy_regimens.get(regimen_id)
        if regimen is None:
            raise RuntimeError(
                f"cannot migrate dose event {row['id']}: regimen {regimen_id} was not a V1 schedule"
            )
        if regimen.schedule_rule.get("kind") == "prn":
            continue
        targets_by_regimen[regimen_id].add(_uuid(row["occurrence_id"]))
        horizon = max(
            migration_now,
            _aware_datetime(row["occurred_at"]),
            _aware_datetime(row["recorded_at"]),
        ) + timedelta(days=2)
        horizon_by_regimen[regimen_id] = max(
            horizon_by_regimen.get(regimen_id, regimen.start_at),
            horizon,
        )

    mappings_by_regimen: dict[
        uuid.UUID, dict[uuid.UUID, _MigratedOccurrence]
    ] = {}
    for regimen_id, target_ids in targets_by_regimen.items():
        mappings_by_regimen[regimen_id] = _map_legacy_scheduled_occurrences(
            legacy_regimens[regimen_id],
            target_ids,
            horizon_by_regimen[regimen_id],
        )

    normalized: list[tuple[sa.RowMapping, str, uuid.UUID, datetime | None, str]] = []
    for row in rows:
        regimen_id = _uuid(row["regimen_id"])
        regimen = legacy_regimens[regimen_id]
        legacy_occurrence_id = _uuid(row["occurrence_id"])
        if regimen.schedule_rule.get("kind") == "prn":
            occurrence_kind = "prn"
            occurrence_id = legacy_occurrence_id
            scheduled_at = None
            nominal_slot = f"prn:{legacy_occurrence_id}"
        else:
            occurrence_kind = "scheduled"
            migrated = mappings_by_regimen[regimen_id][legacy_occurrence_id]
            occurrence_id = migrated.occurrence_id
            scheduled_at = migrated.scheduled_at
            nominal_slot = migrated.nominal_slot
        normalized.append(
            (row, occurrence_kind, occurrence_id, scheduled_at, nominal_slot)
        )

    normalized.sort(
        key=lambda item: (
            _uuid(item[0]["household_id"]),
            item[2],
            _aware_datetime(item[0]["recorded_at"]),
            _uuid(item[0]["id"]),
        )
    )
    revisions: defaultdict[tuple[uuid.UUID, uuid.UUID], int] = defaultdict(int)
    for row, occurrence_kind, occurrence_id, scheduled_at, nominal_slot in normalized:
        household_id = _uuid(row["household_id"])
        key = (household_id, occurrence_id)
        revisions[key] += 1
        inventory_status = "not_required"
        if row["action"] == "taken":
            inventory_status = (
                "applied" if row["id"] in applied_ids else "needs_stock_reconciliation"
            )
        regimen = legacy_regimens[_uuid(row["regimen_id"])]
        connection.execute(
            dose_events.update()
            .where(dose_events.c.id == row["id"])
            .values(
                occurrence_id=occurrence_id,
                occurrence_kind=occurrence_kind,
                rule_id=regimen.rule_id,
                dose_variant_id=regimen.variant_id,
                scheduled_at=scheduled_at,
                nominal_slot=nominal_slot,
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
    legacy_regimens = _upgrade_schedule_documents()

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

    _upgrade_dose_rows(legacy_regimens)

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