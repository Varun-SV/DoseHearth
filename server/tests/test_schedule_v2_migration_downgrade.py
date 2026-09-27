"""Round-trip coverage for the schedule v2 migration's upgrade/downgrade.

test_migrations.py checks that a *fresh* upgrade produces the schema the
models declare. It never seeds pre-migration (V1) data, so it cannot catch a
downgrade that fails to restore that data — which is exactly what two Codex
review comments on this migration flagged: schedule_rule documents rewritten
to V2 shape were never reversed on downgrade, and a "taken" dose whose stock
consumption was never reversed by a later correction was reported as
"not_required" instead of being queued for reconciliation. These tests seed
real V1-shaped rows, migrate up, and (where applicable) migrate back down.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import sqlalchemy as sa
from alembic import command
from sqlalchemy import create_engine

import dosehearth.db
from dosehearth import migrate
from dosehearth.domain.scheduling import _calendar_occurrence_id
from dosehearth.migrations.versions.f6c2d8a9b410_schedule_v2_and_dose_integrity import (
    _MAX_LEGACY_SWEEP_DAYS,
    _derived_id,
    _legacy_fixed_id,
    _legacy_interval_id,
    _LegacyRegimen,
    _map_legacy_fixed_occurrences,
    _resolve_local_time,
)

_PRE_V2_REVISION = "d31a7b2c4e90"


def _tables():
    return {
        "accounts": sa.table(
            "accounts",
            sa.column("id", sa.Uuid()),
            sa.column("login_name", sa.String()),
            sa.column("password_hash", sa.Text()),
            sa.column("display_name", sa.Text()),
            sa.column("created_at", dosehearth.db.UtcDateTime()),
        ),
        "households": sa.table(
            "households",
            sa.column("id", sa.Uuid()),
            sa.column("name", sa.Text()),
            sa.column("default_locale", sa.Text()),
            sa.column("default_timezone", sa.Text()),
            sa.column("push_relay_enabled", sa.Boolean()),
            sa.column("created_at", dosehearth.db.UtcDateTime()),
        ),
        "profiles": sa.table(
            "profiles",
            sa.column("id", sa.Uuid()),
            sa.column("household_id", sa.Uuid()),
            sa.column("profile_type", sa.String()),
            sa.column("display_name", sa.Text()),
            sa.column("timezone", sa.Text()),
            sa.column("locale", sa.Text()),
            sa.column("created_at", dosehearth.db.UtcDateTime()),
        ),
        "medications": sa.table(
            "medications",
            sa.column("id", sa.Uuid()),
            sa.column("household_id", sa.Uuid()),
            sa.column("exact_wording", sa.Text()),
            sa.column("canonical_unit", sa.Text()),
            sa.column("unit_conversions", sa.JSON()),
            sa.column("created_at", dosehearth.db.UtcDateTime()),
        ),
        "regimens": sa.table(
            "regimens",
            sa.column("id", sa.Uuid()),
            sa.column("household_id", sa.Uuid()),
            sa.column("profile_id", sa.Uuid()),
            sa.column("medication_id", sa.Uuid()),
            sa.column("status", sa.String()),
            sa.column("schedule_rule", sa.JSON()),
            sa.column("home_timezone", sa.Text()),
            sa.column("timezone_behavior", sa.String()),
            sa.column("dose_quantity", dosehearth.db.ExactDecimal()),
            sa.column("dose_unit", sa.Text()),
            sa.column("start_at", dosehearth.db.UtcDateTime()),
            sa.column("created_at", dosehearth.db.UtcDateTime()),
        ),
        "stock_lots": sa.table(
            "stock_lots",
            sa.column("id", sa.Uuid()),
            sa.column("household_id", sa.Uuid()),
            sa.column("medication_id", sa.Uuid()),
            sa.column("canonical_unit", sa.Text()),
            sa.column("quantity", dosehearth.db.ExactDecimal()),
            sa.column("created_at", dosehearth.db.UtcDateTime()),
        ),
        "dose_events": sa.table(
            "dose_events",
            sa.column("id", sa.Uuid()),
            sa.column("household_id", sa.Uuid()),
            sa.column("profile_id", sa.Uuid()),
            sa.column("regimen_id", sa.Uuid()),
            sa.column("occurrence_id", sa.Uuid()),
            sa.column("action", sa.String()),
            sa.column("occurred_at", dosehearth.db.UtcDateTime()),
            sa.column("recorded_at", dosehearth.db.UtcDateTime()),
            sa.column("device_id", sa.Uuid()),
            sa.column("device_sequence", sa.Integer()),
        ),
        "inventory_transactions": sa.table(
            "inventory_transactions",
            sa.column("id", sa.Uuid()),
            sa.column("household_id", sa.Uuid()),
            sa.column("stock_lot_id", sa.Uuid()),
            sa.column("dose_event_id", sa.Uuid()),
            sa.column("transaction_type", sa.String()),
            sa.column("quantity_delta", dosehearth.db.ExactDecimal()),
            sa.column("canonical_unit", sa.Text()),
            sa.column("occurred_at", dosehearth.db.UtcDateTime()),
            sa.column("created_at", dosehearth.db.UtcDateTime()),
        ),
    }


def _seed_household(connection, tables) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    now = datetime.now(UTC)
    household_id = uuid.uuid4()
    profile_id = uuid.uuid4()
    medication_id = uuid.uuid4()
    connection.execute(
        tables["households"].insert().values(
            id=household_id,
            name="Test household",
            default_locale="en-US",
            default_timezone="Asia/Kolkata",
            push_relay_enabled=False,
            created_at=now,
        )
    )
    connection.execute(
        tables["profiles"].insert().values(
            id=profile_id,
            household_id=household_id,
            profile_type="adult",
            display_name="Amma",
            timezone=None,
            locale=None,
            created_at=now,
        )
    )
    connection.execute(
        tables["medications"].insert().values(
            id=medication_id,
            household_id=household_id,
            exact_wording="Metformin 500mg",
            canonical_unit="tablet",
            unit_conversions=[],
            created_at=now,
        )
    )
    return household_id, profile_id, medication_id


def _upgrade_and_downgrade(url: str) -> None:
    config = migrate.alembic_config(url)
    command.upgrade(config, "f6c2d8a9b410")
    command.downgrade(config, _PRE_V2_REVISION)


_UNRESOLVED_INVENTORY_STATUSES = (
    "needs_stock_reconciliation",
    "conversion_error",
    "compensation_error",
)


def _clear_inventory_attention(engine) -> list[uuid.UUID]:
    """Stand in for a manager working the attention queue on the V2 build.

    downgrade() now refuses while any occurrence still carries an unresolved
    inventory state, because dropping occurrence_states would delete the only
    record that the stock count is suspect. A test that wants to reach a
    *later* downgrade step therefore has to clear the queue first, exactly as
    POST /api/v1/doses/attention/{occurrence_id}/mark-reconciled does.

    Returns the occurrence IDs it cleared so callers can assert the queue was
    not silently empty -- an empty clear would make the assertion that follows
    it prove nothing about the refusal it is stepping past.
    """

    states = sa.table(
        "occurrence_states",
        sa.column("occurrence_id", sa.Uuid()),
        sa.column("inventory_status", sa.String()),
    )
    with engine.begin() as connection:
        cleared = list(
            connection.scalars(
                sa.select(states.c.occurrence_id).where(
                    states.c.inventory_status.in_(_UNRESOLVED_INVENTORY_STATUSES)
                )
            )
        )
        connection.execute(
            states.update()
            .where(states.c.inventory_status.in_(_UNRESOLVED_INVENTORY_STATUSES))
            .values(inventory_status="manually_reconciled")
        )
    return cleared


@pytest.fixture()
def pre_v2_db(tmp_path: Path) -> tuple[str, dict[str, sa.TableClause]]:
    url = f"sqlite+pysqlite:///{tmp_path / 'legacy.sqlite3'}"
    command.upgrade(migrate.alembic_config(url), _PRE_V2_REVISION)
    return url, _tables()


def test_fixed_home_regimen_round_trips_through_upgrade_and_downgrade(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as connection:
            household_id, profile_id, medication_id = _seed_household(connection, tables)
            regimen_id = uuid.uuid4()
            start_at = datetime(2026, 1, 1, tzinfo=UTC)
            v1_schedule_rule = {
                "kind": "fixed",
                "local_times": ["08:00"],
                "weekdays": [0, 1, 2, 3, 4, 5, 6],
                "ambiguous_time_policy": "earlier",
            }
            connection.execute(
                tables["regimens"].insert().values(
                    id=regimen_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    medication_id=medication_id,
                    status="active",
                    schedule_rule=v1_schedule_rule,
                    home_timezone="Asia/Kolkata",
                    timezone_behavior="home",
                    dose_quantity=Decimal("1"),
                    dose_unit="tablet",
                    start_at=start_at,
                    created_at=start_at,
                )
            )

            nominal = datetime(2026, 1, 2, 8, 0)
            zone = ZoneInfo("Asia/Kolkata")
            scheduled_at = _resolve_local_time(nominal, zone, "earlier").astimezone(UTC)
            legacy_occurrence_id = _legacy_fixed_id(
                regimen_id, nominal, "Asia/Kolkata", scheduled_at
            )

            stock_lot_id = uuid.uuid4()
            connection.execute(
                tables["stock_lots"].insert().values(
                    id=stock_lot_id,
                    household_id=household_id,
                    medication_id=medication_id,
                    canonical_unit="tablet",
                    quantity=Decimal("30"),
                    created_at=start_at,
                )
            )

            dose_event_id = uuid.uuid4()
            connection.execute(
                tables["dose_events"].insert().values(
                    id=dose_event_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    regimen_id=regimen_id,
                    occurrence_id=legacy_occurrence_id,
                    action="taken",
                    occurred_at=scheduled_at,
                    recorded_at=scheduled_at,
                    device_id=uuid.uuid4(),
                    device_sequence=1,
                )
            )
            connection.execute(
                tables["inventory_transactions"].insert().values(
                    id=uuid.uuid4(),
                    household_id=household_id,
                    stock_lot_id=stock_lot_id,
                    dose_event_id=dose_event_id,
                    transaction_type="consume",
                    quantity_delta=Decimal("-1"),
                    canonical_unit="tablet",
                    occurred_at=scheduled_at,
                    created_at=scheduled_at,
                )
            )

        command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")
        with engine.begin() as connection:
            v2_regimens = sa.table(
                "regimens", sa.column("id", sa.Uuid()), sa.column("schedule_rule", sa.JSON())
            )
            v2_dose_events = sa.table(
                "dose_events",
                sa.column("id", sa.Uuid()),
                sa.column("occurrence_id", sa.Uuid()),
                sa.column("occurrence_kind", sa.String()),
                sa.column("inventory_status", sa.String()),
            )
            migrated_rule = connection.execute(
                sa.select(v2_regimens.c.schedule_rule).where(v2_regimens.c.id == regimen_id)
            ).scalar_one()
            assert migrated_rule["version"] == 2
            assert migrated_rule["rules"][0]["kind"] == "calendar"
            assert migrated_rule["rules"][0]["recurrence"]["kind"] == "daily"

            migrated_event = connection.execute(
                sa.select(
                    v2_dose_events.c.occurrence_id,
                    v2_dose_events.c.occurrence_kind,
                    v2_dose_events.c.inventory_status,
                ).where(v2_dose_events.c.id == dose_event_id)
            ).one()
            assert migrated_event.occurrence_id != legacy_occurrence_id
            assert migrated_event.occurrence_kind == "scheduled"
            assert migrated_event.inventory_status == "applied"

        command.downgrade(migrate.alembic_config(url), _PRE_V2_REVISION)
        with engine.begin() as connection:
            restored_rule = connection.execute(
                sa.select(tables["regimens"].c.schedule_rule).where(
                    tables["regimens"].c.id == regimen_id
                )
            ).scalar_one()
            assert restored_rule == v1_schedule_rule

            restored_occurrence_id = connection.execute(
                sa.select(tables["dose_events"].c.occurrence_id).where(
                    tables["dose_events"].c.id == dose_event_id
                )
            ).scalar_one()
            assert restored_occurrence_id == legacy_occurrence_id
    finally:
        engine.dispose()


def test_seconds_bearing_legacy_local_time_is_canonicalized_to_minutes(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """V1's time.fromisoformat validator accepted a seconds-bearing local
    time such as "08:00:30". CalendarScheduleRuleV2 canonicalizes
    local_times to minute precision on every read, so the live app always
    projects this slot at "08:00", not "08:00:30" -- the migrated
    occurrence_id must be derived from that same canonical instant, or a
    migrated taken event never resolves to the occurrence the app
    actually displays, and logging it again double-consumes inventory."""

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as connection:
            household_id, profile_id, medication_id = _seed_household(connection, tables)
            regimen_id = uuid.uuid4()
            start_at = datetime(2026, 1, 1, tzinfo=UTC)
            connection.execute(
                tables["regimens"].insert().values(
                    id=regimen_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    medication_id=medication_id,
                    status="active",
                    schedule_rule={
                        "kind": "fixed",
                        "local_times": ["08:00:30"],
                        "weekdays": [0, 1, 2, 3, 4, 5, 6],
                        "ambiguous_time_policy": "earlier",
                    },
                    home_timezone="Asia/Kolkata",
                    timezone_behavior="home",
                    dose_quantity=Decimal("1"),
                    dose_unit="tablet",
                    start_at=start_at,
                    created_at=start_at,
                )
            )

            # The legacy occurrence_id V1 actually assigned this dose,
            # derived from the true seconds-bearing nominal instant.
            legacy_nominal = datetime(2026, 1, 2, 8, 0, 30)
            zone = ZoneInfo("Asia/Kolkata")
            legacy_scheduled_at = _resolve_local_time(legacy_nominal, zone, "earlier").astimezone(
                UTC
            )
            legacy_occurrence_id = _legacy_fixed_id(
                regimen_id, legacy_nominal, "Asia/Kolkata", legacy_scheduled_at
            )
            dose_event_id = uuid.uuid4()
            connection.execute(
                tables["dose_events"].insert().values(
                    id=dose_event_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    regimen_id=regimen_id,
                    occurrence_id=legacy_occurrence_id,
                    action="taken",
                    occurred_at=legacy_scheduled_at,
                    recorded_at=legacy_scheduled_at,
                    device_id=uuid.uuid4(),
                    device_sequence=1,
                )
            )

        command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")

        with engine.begin() as connection:
            v2_regimens = sa.table(
                "regimens", sa.column("id", sa.Uuid()), sa.column("schedule_rule", sa.JSON())
            )
            migrated_rule = connection.execute(
                sa.select(v2_regimens.c.schedule_rule).where(v2_regimens.c.id == regimen_id)
            ).scalar_one()
            assert migrated_rule["rules"][0]["local_times"] == ["08:00"]

            v2_dose_events = sa.table(
                "dose_events",
                sa.column("id", sa.Uuid()),
                sa.column("occurrence_id", sa.Uuid()),
                sa.column("nominal_slot", sa.String()),
            )
            migrated = connection.execute(
                sa.select(
                    v2_dose_events.c.occurrence_id, v2_dose_events.c.nominal_slot
                ).where(v2_dose_events.c.id == dose_event_id)
            ).one()
            assert migrated.nominal_slot == "2026-01-02T08:00:00"

            # The exact ID generate_calendar_occurrences() would compute
            # live for this regimen's canonical 08:00 slot going forward.
            rule_id = _derived_id(regimen_id, "default-rule")
            variant_id = _derived_id(regimen_id, "default-variant")
            expected_occurrence_id = _calendar_occurrence_id(
                regimen_id, rule_id, "2026-01-02T08:00:00", str(variant_id)
            )
            assert migrated.occurrence_id == expected_occurrence_id
    finally:
        engine.dispose()


def test_legacy_local_times_colliding_at_minute_precision_abort_the_migration(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """Two distinct V1 second-precision slots, e.g. 08:00:10 and 08:00:20,
    both canonicalize to 08:00. Writing that through would give the V2
    document a `local_times` list with a duplicate entry --
    CalendarScheduleRuleV2 rejects duplicate local_times on every read, so
    the regimen would migrate "successfully" and then be permanently
    unreadable. There is no V2 representation for two sub-minute-distinct
    slots, so this must abort with an actionable error rather than writing
    a document that silently bricks the regimen."""

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as connection:
            household_id, profile_id, medication_id = _seed_household(connection, tables)
            regimen_id = uuid.uuid4()
            start_at = datetime(2026, 1, 1, tzinfo=UTC)
            connection.execute(
                tables["regimens"].insert().values(
                    id=regimen_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    medication_id=medication_id,
                    status="active",
                    schedule_rule={
                        "kind": "fixed",
                        "local_times": ["08:00:10", "08:00:20"],
                        "weekdays": [0, 1, 2, 3, 4, 5, 6],
                        "ambiguous_time_policy": "earlier",
                    },
                    home_timezone="Asia/Kolkata",
                    timezone_behavior="home",
                    dose_quantity=Decimal("1"),
                    dose_unit="tablet",
                    start_at=start_at,
                    created_at=start_at,
                )
            )

        with pytest.raises(Exception, match="collapse to duplicate minute-precision"):
            command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")
    finally:
        engine.dispose()


def test_duplicate_legacy_weekdays_are_deduplicated_in_the_v2_recurrence(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """A V1 fixed schedule's weekday list was interpreted through a
    frozenset, so it could validly contain duplicates such as [0, 0, 2].
    Copying that list unchanged into the V2 recurrence document leaves it
    unparsable, since CalendarRecurrenceInput rejects duplicate weekdays."""

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as connection:
            household_id, profile_id, medication_id = _seed_household(connection, tables)
            regimen_id = uuid.uuid4()
            start_at = datetime(2026, 1, 1, tzinfo=UTC)
            connection.execute(
                tables["regimens"].insert().values(
                    id=regimen_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    medication_id=medication_id,
                    status="active",
                    schedule_rule={
                        "kind": "fixed",
                        "local_times": ["08:00"],
                        "weekdays": [0, 0, 2],
                        "ambiguous_time_policy": "earlier",
                    },
                    home_timezone="Asia/Kolkata",
                    timezone_behavior="home",
                    dose_quantity=Decimal("1"),
                    dose_unit="tablet",
                    start_at=start_at,
                    created_at=start_at,
                )
            )

        command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")
        with engine.begin() as connection:
            v2_regimens = sa.table(
                "regimens", sa.column("id", sa.Uuid()), sa.column("schedule_rule", sa.JSON())
            )
            migrated_rule = connection.execute(
                sa.select(v2_regimens.c.schedule_rule).where(v2_regimens.c.id == regimen_id)
            ).scalar_one()
            weekdays = migrated_rule["rules"][0]["recurrence"]["weekdays"]
            assert weekdays == [0, 2]
    finally:
        engine.dispose()


def test_unmappable_legacy_occurrence_id_is_quarantined_not_fatal(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """A V1 dose event's occurrence_id was client-supplied and never
    verified against the regimen's own schedule projection, so a row can
    carry an ID this migration's search never derives. That single
    unmappable row must not abort the upgrade for the whole household --
    it is quarantined under its own original ID and flagged for
    reconciliation instead."""

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as connection:
            household_id, profile_id, medication_id = _seed_household(connection, tables)
            regimen_id = uuid.uuid4()
            start_at = datetime(2026, 1, 1, tzinfo=UTC)
            connection.execute(
                tables["regimens"].insert().values(
                    id=regimen_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    medication_id=medication_id,
                    status="active",
                    schedule_rule={
                        "kind": "fixed",
                        "local_times": ["08:00"],
                        "weekdays": [0, 1, 2, 3, 4, 5, 6],
                        "ambiguous_time_policy": "earlier",
                    },
                    home_timezone="Asia/Kolkata",
                    timezone_behavior="home",
                    dose_quantity=Decimal("1"),
                    dose_unit="tablet",
                    start_at=start_at,
                    created_at=start_at,
                )
            )

            stock_lot_id = uuid.uuid4()
            connection.execute(
                tables["stock_lots"].insert().values(
                    id=stock_lot_id,
                    household_id=household_id,
                    medication_id=medication_id,
                    canonical_unit="tablet",
                    quantity=Decimal("30"),
                    created_at=start_at,
                )
            )

            # A random UUID never produced by the V1 schedule projection --
            # the V1 dose API accepted any client-supplied UUID, so this is
            # a real (if unusual) shape a pre-upgrade database can have.
            unmappable_occurrence_id = uuid.uuid4()
            occurred_at = datetime(2026, 1, 2, 2, 30, tzinfo=UTC)
            dose_event_id = uuid.uuid4()
            connection.execute(
                tables["dose_events"].insert().values(
                    id=dose_event_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    regimen_id=regimen_id,
                    occurrence_id=unmappable_occurrence_id,
                    action="taken",
                    occurred_at=occurred_at,
                    recorded_at=occurred_at,
                    device_id=uuid.uuid4(),
                    device_sequence=1,
                )
            )
            connection.execute(
                tables["inventory_transactions"].insert().values(
                    id=uuid.uuid4(),
                    household_id=household_id,
                    stock_lot_id=stock_lot_id,
                    dose_event_id=dose_event_id,
                    transaction_type="consume",
                    quantity_delta=Decimal("-1"),
                    canonical_unit="tablet",
                    occurred_at=occurred_at,
                    created_at=occurred_at,
                )
            )

        # Must not raise: one unmappable row cannot abort the migration.
        command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")

        with engine.begin() as connection:
            v2_dose_events = sa.table(
                "dose_events",
                sa.column("id", sa.Uuid()),
                sa.column("occurrence_id", sa.Uuid()),
                sa.column("occurrence_kind", sa.String()),
                sa.column("scheduled_at", dosehearth.db.UtcDateTime()),
                sa.column("nominal_slot", sa.String()),
                sa.column("inventory_status", sa.String()),
            )
            migrated = connection.execute(
                sa.select(
                    v2_dose_events.c.occurrence_id,
                    v2_dose_events.c.occurrence_kind,
                    v2_dose_events.c.scheduled_at,
                    v2_dose_events.c.nominal_slot,
                    v2_dose_events.c.inventory_status,
                ).where(v2_dose_events.c.id == dose_event_id)
            ).one()
            # Regimen-scoped, not the raw client-supplied ID: the raw ID is
            # only ever guaranteed unique within its own regimen's V1
            # schedule, so it is not safe to store verbatim as the V2
            # occurrence_id (see the cross-regimen-collision test below).
            # It stays recoverable verbatim from nominal_slot for downgrade.
            assert migrated.occurrence_id == _derived_id(
                regimen_id, f"legacy_unmapped:{unmappable_occurrence_id}"
            )
            assert migrated.occurrence_kind == "scheduled"
            assert migrated.scheduled_at is None
            assert migrated.nominal_slot == f"legacy_unmapped:{unmappable_occurrence_id}"
            # Quarantined even though a matching inventory_transaction
            # exists: the occurrence identity itself is unverified, so the
            # existing "applied" transaction cannot be trusted either.
            assert migrated.inventory_status == "needs_stock_reconciliation"
    finally:
        engine.dispose()


def test_quarantined_occurrence_ids_stay_scoped_to_their_own_regimen(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """A V1 occurrence_id was only ever unique within its own regimen's
    schedule, never verified against any other regimen's. Two different
    regimens that happen to reuse the same client-supplied (here,
    unmappable) UUID must not have their dose histories merged together
    just because the raw quarantined identity collides."""

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as connection:
            household_id, profile_id, medication_id = _seed_household(connection, tables)
            start_at = datetime(2026, 1, 1, tzinfo=UTC)
            schedule_rule = {
                "kind": "fixed",
                "local_times": ["08:00"],
                "weekdays": [0, 1, 2, 3, 4, 5, 6],
                "ambiguous_time_policy": "earlier",
            }
            regimen_a_id = uuid.uuid4()
            regimen_b_id = uuid.uuid4()
            for regimen_id in (regimen_a_id, regimen_b_id):
                connection.execute(
                    tables["regimens"].insert().values(
                        id=regimen_id,
                        household_id=household_id,
                        profile_id=profile_id,
                        medication_id=medication_id,
                        status="active",
                        schedule_rule=schedule_rule,
                        home_timezone="Asia/Kolkata",
                        timezone_behavior="home",
                        dose_quantity=Decimal("1"),
                        dose_unit="tablet",
                        start_at=start_at,
                        created_at=start_at,
                    )
                )

            # Never produced by either regimen's own schedule projection,
            # yet reused by both -- exactly the collision the fix must not
            # let corrupt either regimen's own history.
            shared_occurrence_id = uuid.uuid4()
            dose_event_a_id = uuid.uuid4()
            dose_event_b_id = uuid.uuid4()
            connection.execute(
                tables["dose_events"].insert().values(
                    id=dose_event_a_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    regimen_id=regimen_a_id,
                    occurrence_id=shared_occurrence_id,
                    action="taken",
                    occurred_at=datetime(2026, 1, 2, 2, 30, tzinfo=UTC),
                    recorded_at=datetime(2026, 1, 2, 2, 30, tzinfo=UTC),
                    device_id=uuid.uuid4(),
                    device_sequence=1,
                )
            )
            connection.execute(
                tables["dose_events"].insert().values(
                    id=dose_event_b_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    regimen_id=regimen_b_id,
                    occurrence_id=shared_occurrence_id,
                    action="taken",
                    occurred_at=datetime(2026, 1, 3, 2, 30, tzinfo=UTC),
                    recorded_at=datetime(2026, 1, 3, 2, 30, tzinfo=UTC),
                    device_id=uuid.uuid4(),
                    device_sequence=1,
                )
            )

        # Must not raise: the (household_id, occurrence_id, revision) unique
        # constraint the V2 schema enforces would reject two regimens'
        # quarantined rows sharing one unscoped raw ID as revision 1 twins.
        command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")

        with engine.begin() as connection:
            v2_dose_events = sa.table(
                "dose_events",
                sa.column("id", sa.Uuid()),
                sa.column("occurrence_id", sa.Uuid()),
                sa.column("nominal_slot", sa.String()),
                sa.column("revision", sa.Integer()),
            )
            rows_by_id = {
                row.id: row
                for row in connection.execute(
                    sa.select(
                        v2_dose_events.c.id,
                        v2_dose_events.c.occurrence_id,
                        v2_dose_events.c.nominal_slot,
                        v2_dose_events.c.revision,
                    ).where(v2_dose_events.c.id.in_([dose_event_a_id, dose_event_b_id]))
                )
            }
            row_a = rows_by_id[dose_event_a_id]
            row_b = rows_by_id[dose_event_b_id]
            assert row_a.nominal_slot == f"legacy_unmapped:{shared_occurrence_id}"
            assert row_b.nominal_slot == f"legacy_unmapped:{shared_occurrence_id}"
            # Each regimen's quarantined identity is derived from its own
            # regimen_id, so the shared raw ID no longer collides.
            assert row_a.occurrence_id == _derived_id(
                regimen_a_id, f"legacy_unmapped:{shared_occurrence_id}"
            )
            assert row_b.occurrence_id == _derived_id(
                regimen_b_id, f"legacy_unmapped:{shared_occurrence_id}"
            )
            assert row_a.occurrence_id != row_b.occurrence_id
            # Each row is the only dose event its own regimen has ever
            # recorded against its own derived identity, so each must be
            # revision 1. Grouping the two regimens' histories together
            # under the shared raw ID would instead number them 1 and 2.
            assert row_a.revision == 1
            assert row_b.revision == 1

        # Both rows were quarantined, so upgrade() flagged them for stock
        # reconciliation and downgrade() refuses until a manager has cleared
        # them. Clear the queue the way the API does, then downgrade.
        assert _clear_inventory_attention(engine)

        # Downgrading must restore both rows to the original shared raw ID
        # -- recoverable verbatim from nominal_slot -- without raising, even
        # though upgrade() stored two different derived identities for them.
        command.downgrade(migrate.alembic_config(url), _PRE_V2_REVISION)
        with engine.begin() as connection:
            v1_dose_events = sa.table(
                "dose_events",
                sa.column("id", sa.Uuid()),
                sa.column("occurrence_id", sa.Uuid()),
            )
            downgraded = {
                row.id: row.occurrence_id
                for row in connection.execute(
                    sa.select(v1_dose_events.c.id, v1_dose_events.c.occurrence_id).where(
                        v1_dose_events.c.id.in_([dose_event_a_id, dose_event_b_id])
                    )
                )
            }
            assert downgraded[dose_event_a_id] == shared_occurrence_id
            assert downgraded[dose_event_b_id] == shared_occurrence_id
    finally:
        engine.dispose()


def test_interval_regimen_round_trips_through_upgrade_and_downgrade(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as connection:
            household_id, profile_id, medication_id = _seed_household(connection, tables)
            regimen_id = uuid.uuid4()
            anchor_utc = datetime(2026, 1, 1, tzinfo=UTC)
            v1_schedule_rule = {
                "kind": "interval",
                "anchor_utc": anchor_utc.isoformat(),
                "every_hours": "6",
            }
            connection.execute(
                tables["regimens"].insert().values(
                    id=regimen_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    medication_id=medication_id,
                    status="active",
                    schedule_rule=v1_schedule_rule,
                    home_timezone="Asia/Kolkata",
                    timezone_behavior="home",
                    dose_quantity=Decimal("1"),
                    dose_unit="tablet",
                    start_at=anchor_utc,
                    created_at=anchor_utc,
                )
            )

            index = 2
            scheduled_at = anchor_utc + timedelta(hours=6) * index
            legacy_occurrence_id = _legacy_interval_id(regimen_id, index, scheduled_at)

            dose_event_id = uuid.uuid4()
            connection.execute(
                tables["dose_events"].insert().values(
                    id=dose_event_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    regimen_id=regimen_id,
                    occurrence_id=legacy_occurrence_id,
                    action="skipped",
                    occurred_at=scheduled_at,
                    recorded_at=scheduled_at,
                    device_id=uuid.uuid4(),
                    device_sequence=1,
                )
            )

        command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")
        command.downgrade(migrate.alembic_config(url), _PRE_V2_REVISION)
        with engine.begin() as connection:
            restored_rule = connection.execute(
                sa.select(tables["regimens"].c.schedule_rule).where(
                    tables["regimens"].c.id == regimen_id
                )
            ).scalar_one()
            assert restored_rule == v1_schedule_rule

            restored_occurrence_id = connection.execute(
                sa.select(tables["dose_events"].c.occurrence_id).where(
                    tables["dose_events"].c.id == dose_event_id
                )
            ).scalar_one()
            assert restored_occurrence_id == legacy_occurrence_id
    finally:
        engine.dispose()


def test_unreversed_legacy_consumption_is_flagged_for_reconciliation(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """A pre-V2 "taken" dose (stock consumed) later corrected to "skipped"
    was never compensated by V1. Upgrading must not silently report the
    occurrence as "not_required" -- that would let a future correction back
    to "taken" consume stock a second time. It must be flagged for a manager
    to reconcile the physical count by hand.
    """

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as connection:
            household_id, profile_id, medication_id = _seed_household(connection, tables)
            regimen_id = uuid.uuid4()
            start_at = datetime(2026, 1, 1, tzinfo=UTC)
            connection.execute(
                tables["regimens"].insert().values(
                    id=regimen_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    medication_id=medication_id,
                    status="active",
                    schedule_rule={
                        "kind": "fixed",
                        "local_times": ["08:00"],
                        "weekdays": [0, 1, 2, 3, 4, 5, 6],
                        "ambiguous_time_policy": "earlier",
                    },
                    home_timezone="Asia/Kolkata",
                    timezone_behavior="home",
                    dose_quantity=Decimal("1"),
                    dose_unit="tablet",
                    start_at=start_at,
                    created_at=start_at,
                )
            )

            nominal = datetime(2026, 1, 2, 8, 0)
            zone = ZoneInfo("Asia/Kolkata")
            scheduled_at = _resolve_local_time(nominal, zone, "earlier").astimezone(UTC)
            legacy_occurrence_id = _legacy_fixed_id(
                regimen_id, nominal, "Asia/Kolkata", scheduled_at
            )

            stock_lot_id = uuid.uuid4()
            connection.execute(
                tables["stock_lots"].insert().values(
                    id=stock_lot_id,
                    household_id=household_id,
                    medication_id=medication_id,
                    canonical_unit="tablet",
                    quantity=Decimal("30"),
                    created_at=start_at,
                )
            )

            taken_event_id = uuid.uuid4()
            connection.execute(
                tables["dose_events"].insert().values(
                    id=taken_event_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    regimen_id=regimen_id,
                    occurrence_id=legacy_occurrence_id,
                    action="taken",
                    occurred_at=scheduled_at,
                    recorded_at=scheduled_at,
                    device_id=uuid.uuid4(),
                    device_sequence=1,
                )
            )
            connection.execute(
                tables["inventory_transactions"].insert().values(
                    id=uuid.uuid4(),
                    household_id=household_id,
                    stock_lot_id=stock_lot_id,
                    dose_event_id=taken_event_id,
                    transaction_type="consume",
                    quantity_delta=Decimal("-1"),
                    canonical_unit="tablet",
                    occurred_at=scheduled_at,
                    created_at=scheduled_at,
                )
            )

            # A later correction to "skipped" -- V1 never reversed the
            # consumption above when this was recorded.
            corrected_at = scheduled_at + timedelta(minutes=5)
            corrected_event_id = uuid.uuid4()
            connection.execute(
                tables["dose_events"].insert().values(
                    id=corrected_event_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    regimen_id=regimen_id,
                    occurrence_id=legacy_occurrence_id,
                    action="skipped",
                    occurred_at=corrected_at,
                    recorded_at=corrected_at,
                    device_id=uuid.uuid4(),
                    device_sequence=1,
                )
            )

        command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")
        with engine.begin() as connection:
            occurrence_states = sa.table(
                "occurrence_states",
                sa.column("regimen_id", sa.Uuid()),
                sa.column("action", sa.String()),
                sa.column("inventory_status", sa.String()),
            )
            state = connection.execute(
                sa.select(
                    occurrence_states.c.action, occurrence_states.c.inventory_status
                ).where(occurrence_states.c.regimen_id == regimen_id)
            ).one()
            assert state.action == "skipped"
            assert state.inventory_status == "needs_stock_reconciliation"
    finally:
        engine.dispose()


def test_upgrading_a_regimen_with_an_invalid_home_timezone_fails_clearly(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """A regimen whose home_timezone is not a known IANA zone (predating
    server-side validation, or edited directly in the database) must not
    crash the startup migration with a bare zoneinfo.ZoneInfoNotFoundError
    from deep inside the upgrade. It should fail with a clear, actionable
    error naming the offending regimen and timezone.
    """

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as connection:
            household_id, profile_id, medication_id = _seed_household(connection, tables)
            regimen_id = uuid.uuid4()
            start_at = datetime(2026, 1, 1, tzinfo=UTC)
            connection.execute(
                tables["regimens"].insert().values(
                    id=regimen_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    medication_id=medication_id,
                    status="active",
                    schedule_rule={
                        "kind": "fixed",
                        "local_times": ["08:00"],
                        "weekdays": [0, 1, 2, 3, 4, 5, 6],
                        "ambiguous_time_policy": "earlier",
                    },
                    home_timezone="Not/AZone",
                    timezone_behavior="home",
                    dose_quantity=Decimal("1"),
                    dose_unit="tablet",
                    start_at=start_at,
                    created_at=start_at,
                )
            )

        with pytest.raises(RuntimeError, match="Not/AZone"):
            command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")
    finally:
        engine.dispose()


def test_a_taken_dose_reconsumed_after_a_correction_is_flagged_for_reconciliation(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """A "taken" dose (stock consumed) later corrected to "skipped" and then
    taken again applies a *second* consumption -- V1 never reversed the
    first one on correction. The migrated single-revision-per-occurrence
    view can only ever show the final row as "applied", which would hide
    that stock was actually decremented twice for one dose. It must be
    flagged for a manager to reconcile the physical count by hand even
    though the final action is "taken".
    """

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as connection:
            household_id, profile_id, medication_id = _seed_household(connection, tables)
            regimen_id = uuid.uuid4()
            start_at = datetime(2026, 1, 1, tzinfo=UTC)
            connection.execute(
                tables["regimens"].insert().values(
                    id=regimen_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    medication_id=medication_id,
                    status="active",
                    schedule_rule={
                        "kind": "fixed",
                        "local_times": ["08:00"],
                        "weekdays": [0, 1, 2, 3, 4, 5, 6],
                        "ambiguous_time_policy": "earlier",
                    },
                    home_timezone="Asia/Kolkata",
                    timezone_behavior="home",
                    dose_quantity=Decimal("1"),
                    dose_unit="tablet",
                    start_at=start_at,
                    created_at=start_at,
                )
            )

            nominal = datetime(2026, 1, 2, 8, 0)
            zone = ZoneInfo("Asia/Kolkata")
            scheduled_at = _resolve_local_time(nominal, zone, "earlier").astimezone(UTC)
            legacy_occurrence_id = _legacy_fixed_id(
                regimen_id, nominal, "Asia/Kolkata", scheduled_at
            )

            stock_lot_id = uuid.uuid4()
            connection.execute(
                tables["stock_lots"].insert().values(
                    id=stock_lot_id,
                    household_id=household_id,
                    medication_id=medication_id,
                    canonical_unit="tablet",
                    quantity=Decimal("30"),
                    created_at=start_at,
                )
            )

            first_taken_id = uuid.uuid4()
            connection.execute(
                tables["dose_events"].insert().values(
                    id=first_taken_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    regimen_id=regimen_id,
                    occurrence_id=legacy_occurrence_id,
                    action="taken",
                    occurred_at=scheduled_at,
                    recorded_at=scheduled_at,
                    device_id=uuid.uuid4(),
                    device_sequence=1,
                )
            )
            connection.execute(
                tables["inventory_transactions"].insert().values(
                    id=uuid.uuid4(),
                    household_id=household_id,
                    stock_lot_id=stock_lot_id,
                    dose_event_id=first_taken_id,
                    transaction_type="consume",
                    quantity_delta=Decimal("-1"),
                    canonical_unit="tablet",
                    occurred_at=scheduled_at,
                    created_at=scheduled_at,
                )
            )

            # Corrected away -- V1 never reverses the consumption above.
            corrected_at = scheduled_at + timedelta(minutes=5)
            connection.execute(
                tables["dose_events"].insert().values(
                    id=uuid.uuid4(),
                    household_id=household_id,
                    profile_id=profile_id,
                    regimen_id=regimen_id,
                    occurrence_id=legacy_occurrence_id,
                    action="skipped",
                    occurred_at=corrected_at,
                    recorded_at=corrected_at,
                    device_id=uuid.uuid4(),
                    device_sequence=1,
                )
            )

            # Corrected back to "taken" -- V1 applies a second consumption.
            retaken_at = corrected_at + timedelta(minutes=5)
            second_taken_id = uuid.uuid4()
            connection.execute(
                tables["dose_events"].insert().values(
                    id=second_taken_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    regimen_id=regimen_id,
                    occurrence_id=legacy_occurrence_id,
                    action="taken",
                    occurred_at=retaken_at,
                    recorded_at=retaken_at,
                    device_id=uuid.uuid4(),
                    device_sequence=1,
                )
            )
            connection.execute(
                tables["inventory_transactions"].insert().values(
                    id=uuid.uuid4(),
                    household_id=household_id,
                    stock_lot_id=stock_lot_id,
                    dose_event_id=second_taken_id,
                    transaction_type="consume",
                    quantity_delta=Decimal("-1"),
                    canonical_unit="tablet",
                    occurred_at=retaken_at,
                    created_at=retaken_at,
                )
            )

        command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")
        with engine.begin() as connection:
            occurrence_states = sa.table(
                "occurrence_states",
                sa.column("regimen_id", sa.Uuid()),
                sa.column("action", sa.String()),
                sa.column("inventory_status", sa.String()),
            )
            state = connection.execute(
                sa.select(
                    occurrence_states.c.action, occurrence_states.c.inventory_status
                ).where(occurrence_states.c.regimen_id == regimen_id)
            ).one()
            assert state.action == "taken"
            assert state.inventory_status == "needs_stock_reconciliation"
    finally:
        engine.dispose()


def test_downgrading_a_travel_local_fixed_dose_event_refuses_to_guess(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """A travel-local "fixed" regimen's occurrences were originally resolved
    against whichever IANA zone was in effect for that dose at record time;
    that zone is not recorded in the V2 data, so a downgrade must refuse to
    fabricate a plausible-looking but wrong legacy occurrence_id.
    """

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as connection:
            household_id, profile_id, medication_id = _seed_household(connection, tables)
            regimen_id = uuid.uuid4()
            start_at = datetime(2026, 1, 1, tzinfo=UTC)
            connection.execute(
                tables["regimens"].insert().values(
                    id=regimen_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    medication_id=medication_id,
                    status="active",
                    schedule_rule={
                        "kind": "fixed",
                        "local_times": ["08:00"],
                        "weekdays": [0, 1, 2, 3, 4, 5, 6],
                        "ambiguous_time_policy": "earlier",
                    },
                    home_timezone="Asia/Kolkata",
                    timezone_behavior="travel_local",
                    dose_quantity=Decimal("1"),
                    dose_unit="tablet",
                    start_at=start_at,
                    created_at=start_at,
                )
            )

            # Resolved against a travel zone different from home_timezone,
            # exactly as an actual traveling user's dose would have been.
            nominal = datetime(2026, 1, 2, 8, 0)
            travel_zone = ZoneInfo("Europe/London")
            scheduled_at = _resolve_local_time(nominal, travel_zone, "earlier").astimezone(UTC)
            legacy_occurrence_id = _legacy_fixed_id(
                regimen_id, nominal, "Europe/London", scheduled_at
            )
            connection.execute(
                tables["dose_events"].insert().values(
                    id=uuid.uuid4(),
                    household_id=household_id,
                    profile_id=profile_id,
                    regimen_id=regimen_id,
                    occurrence_id=legacy_occurrence_id,
                    action="taken",
                    occurred_at=scheduled_at,
                    recorded_at=scheduled_at,
                    device_id=uuid.uuid4(),
                    device_sequence=1,
                )
            )

        command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")
        # This dose has no inventory transaction, so the upgrade queues it for
        # stock reconciliation and the attention preflight would refuse first.
        # Clear that so the refusal under test is the one actually reached.
        assert _clear_inventory_attention(engine)
        with pytest.raises(RuntimeError, match="travel timezone"):
            command.downgrade(migrate.alembic_config(url), _PRE_V2_REVISION)
    finally:
        engine.dispose()


def test_downgrading_a_v2_only_dose_action_refuses_to_silently_violate_the_v1_constraint(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """"held", "vomited", and "other" are V2-only dose actions with no V1
    equivalent. A dose recorded with one of these after the upgrade would
    otherwise hit downgrade()'s unmodified recreation of the old
    ('taken', 'skipped', 'refused', 'missed') check constraint and fail
    with an opaque, low-level constraint-violation error; this must instead
    raise a clear, actionable RuntimeError naming the offending action."""

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as connection:
            household_id, profile_id, medication_id = _seed_household(connection, tables)
            regimen_id = uuid.uuid4()
            start_at = datetime(2026, 1, 1, tzinfo=UTC)
            connection.execute(
                tables["regimens"].insert().values(
                    id=regimen_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    medication_id=medication_id,
                    status="active",
                    schedule_rule={
                        "kind": "fixed",
                        "local_times": ["08:00"],
                        "weekdays": [0, 1, 2, 3, 4, 5, 6],
                        "ambiguous_time_policy": "earlier",
                    },
                    home_timezone="Asia/Kolkata",
                    timezone_behavior="home",
                    dose_quantity=Decimal("1"),
                    dose_unit="tablet",
                    start_at=start_at,
                    created_at=start_at,
                )
            )

        command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")

        # Recorded live through the V2 API after the upgrade -- V1 never
        # had this action, so there is no legacy row to model this on.
        v2_dose_events = sa.table(
            "dose_events",
            sa.column("id", sa.Uuid()),
            sa.column("household_id", sa.Uuid()),
            sa.column("profile_id", sa.Uuid()),
            sa.column("regimen_id", sa.Uuid()),
            sa.column("occurrence_id", sa.Uuid()),
            sa.column("occurrence_kind", sa.String()),
            sa.column("rule_id", sa.Uuid()),
            sa.column("dose_variant_id", sa.Uuid()),
            sa.column("action", sa.String()),
            sa.column("occurred_at", dosehearth.db.UtcDateTime()),
            sa.column("recorded_at", dosehearth.db.UtcDateTime()),
            sa.column("scheduled_at", dosehearth.db.UtcDateTime()),
            sa.column("nominal_slot", sa.String()),
            sa.column("revision", sa.Integer()),
            sa.column("inventory_status", sa.String()),
            sa.column("device_id", sa.Uuid()),
            sa.column("device_sequence", sa.Integer()),
        )
        recorded_at = datetime(2026, 1, 2, 8, 0, tzinfo=UTC)
        with engine.begin() as connection:
            connection.execute(
                v2_dose_events.insert().values(
                    id=uuid.uuid4(),
                    household_id=household_id,
                    profile_id=profile_id,
                    regimen_id=regimen_id,
                    occurrence_id=uuid.uuid4(),
                    occurrence_kind="scheduled",
                    rule_id=uuid.uuid4(),
                    dose_variant_id=uuid.uuid4(),
                    action="vomited",
                    occurred_at=recorded_at,
                    recorded_at=recorded_at,
                    scheduled_at=recorded_at,
                    nominal_slot="2026-01-02T08:00:00",
                    revision=1,
                    inventory_status="not_required",
                    device_id=uuid.uuid4(),
                    device_sequence=1,
                )
            )

        with pytest.raises(RuntimeError, match="vomited"):
            command.downgrade(migrate.alembic_config(url), _PRE_V2_REVISION)
    finally:
        engine.dispose()


def test_downgrading_a_v2_only_schedule_plan_refuses_rather_than_write_it_unreadable(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """A regimen edited after the upgrade to use a genuinely V2-only shape
    (here: two rules) has no V1 form. Leaving its schedule_rule untouched
    while the rest of downgrade() drops the V2-only tables and restores
    the V1 application schema would let the regimen "successfully"
    downgrade and then fail to load at all: the old application expects a
    top-level "kind" in schedule_rule, which this shape does not have."""

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as connection:
            household_id, profile_id, medication_id = _seed_household(connection, tables)
            regimen_id = uuid.uuid4()
            start_at = datetime(2026, 1, 1, tzinfo=UTC)
            connection.execute(
                tables["regimens"].insert().values(
                    id=regimen_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    medication_id=medication_id,
                    status="active",
                    schedule_rule={
                        "kind": "fixed",
                        "local_times": ["08:00"],
                        "weekdays": [0, 1, 2, 3, 4, 5, 6],
                        "ambiguous_time_policy": "earlier",
                    },
                    home_timezone="Asia/Kolkata",
                    timezone_behavior="home",
                    dose_quantity=Decimal("1"),
                    dose_unit="tablet",
                    start_at=start_at,
                    created_at=start_at,
                )
            )

        command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")

        # Edited live through the V2 API after the upgrade to add a second
        # rule -- a shape V1 never had, so there is no V1 form to reverse.
        variant_id = uuid.uuid4()
        v2_regimens = sa.table(
            "regimens", sa.column("id", sa.Uuid()), sa.column("schedule_rule", sa.JSON())
        )
        with engine.begin() as connection:
            connection.execute(
                v2_regimens.update().where(v2_regimens.c.id == regimen_id).values(
                    schedule_rule={
                        "version": 2,
                        "dose_variants": [
                            {
                                "variant_id": str(variant_id),
                                "label": "Default dose",
                                "prescribed_quantity": "1",
                                "prescribed_unit": "tablet",
                                "inventory_quantity": "1",
                                "inventory_unit": "tablet",
                            }
                        ],
                        "rules": [
                            {
                                "kind": "calendar",
                                "rule_id": str(uuid.uuid4()),
                                "dose_variant_id": str(variant_id),
                                "local_times": ["08:00"],
                                "recurrence": {"kind": "daily", "anchor_date": "2026-01-02"},
                                "included_dates": [],
                                "excluded_dates": [],
                                "ambiguous_time_policy": "earlier",
                            },
                            {
                                "kind": "calendar",
                                "rule_id": str(uuid.uuid4()),
                                "dose_variant_id": str(variant_id),
                                "local_times": ["20:00"],
                                "recurrence": {"kind": "daily", "anchor_date": "2026-01-02"},
                                "included_dates": [],
                                "excluded_dates": [],
                                "ambiguous_time_policy": "earlier",
                            },
                        ],
                    }
                )
            )

        with pytest.raises(RuntimeError, match=str(regimen_id)):
            command.downgrade(migrate.alembic_config(url), _PRE_V2_REVISION)
    finally:
        engine.dispose()


def test_downgrading_an_every_n_days_recurrence_refuses_rather_than_silently_daily(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """A V1 fixed rule repeats every day (or weekly on its weekdays) and has
    nowhere to record a stride, so a calendar recurrence with interval > 1 --
    the web UI's "Every N calendar days" -- has no V1 form. Converting it
    anyway produced a V1 fixed rule with all seven weekdays, quietly turning
    every-third-day dosing into daily while reporting a successful
    downgrade. Refuse the downgrade instead, naming the regimen."""

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as connection:
            household_id, profile_id, medication_id = _seed_household(connection, tables)
            regimen_id = uuid.uuid4()
            start_at = datetime(2026, 1, 1, tzinfo=UTC)
            connection.execute(
                tables["regimens"].insert().values(
                    id=regimen_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    medication_id=medication_id,
                    status="active",
                    schedule_rule={
                        "kind": "fixed",
                        "local_times": ["08:00"],
                        "weekdays": [0, 1, 2, 3, 4, 5, 6],
                        "ambiguous_time_policy": "earlier",
                    },
                    home_timezone="Asia/Kolkata",
                    timezone_behavior="home",
                    dose_quantity=Decimal("1"),
                    dose_unit="tablet",
                    start_at=start_at,
                    created_at=start_at,
                )
            )

        command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")

        # Edited live through the V2 API after the upgrade to dose every
        # third day. Only `interval` distinguishes this from the shape the
        # upgrade itself writes, which is exactly why it went unnoticed.
        variant_id = uuid.uuid4()
        v2_regimens = sa.table(
            "regimens", sa.column("id", sa.Uuid()), sa.column("schedule_rule", sa.JSON())
        )
        with engine.begin() as connection:
            connection.execute(
                v2_regimens.update().where(v2_regimens.c.id == regimen_id).values(
                    schedule_rule={
                        "version": 2,
                        "dose_variants": [
                            {
                                "variant_id": str(variant_id),
                                "label": "Default dose",
                                "prescribed_quantity": "1",
                                "prescribed_unit": "tablet",
                                "inventory_quantity": "1",
                                "inventory_unit": "tablet",
                            }
                        ],
                        "rules": [
                            {
                                "kind": "calendar",
                                "rule_id": str(uuid.uuid4()),
                                "dose_variant_id": str(variant_id),
                                "local_times": ["08:00"],
                                "recurrence": {
                                    "kind": "daily",
                                    "anchor_date": "2026-01-02",
                                    "interval": 3,
                                },
                                "included_dates": [],
                                "excluded_dates": [],
                                "ambiguous_time_policy": "earlier",
                            },
                        ],
                    }
                )
            )

        with pytest.raises(RuntimeError, match=str(regimen_id)):
            command.downgrade(migrate.alembic_config(url), _PRE_V2_REVISION)
    finally:
        engine.dispose()


def test_a_pathological_interval_regimen_does_not_abort_its_neighbours_migration(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """V1 only required every_hours > 0, so a single decimal slip stores a
    regimen whose candidate occurrences run into the tens of millions. That
    used to raise straight out of upgrade(), aborting the one shared
    transaction and leaving the entire database -- every household on a
    multi-tenant deployment -- pinned at the pre-V2 revision. The bad
    regimen's own events are quarantined; the well-formed regimen beside it
    migrates normally."""

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as connection:
            household_id, profile_id, medication_id = _seed_household(connection, tables)
            start_at = datetime(2026, 1, 1, tzinfo=UTC)
            anchor = datetime(2026, 1, 1, tzinfo=UTC)

            healthy_id = uuid.uuid4()
            connection.execute(
                tables["regimens"].insert().values(
                    id=healthy_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    medication_id=medication_id,
                    status="active",
                    schedule_rule={
                        "kind": "interval",
                        "anchor_utc": anchor.isoformat(),
                        "every_hours": "8",
                    },
                    home_timezone="Asia/Kolkata",
                    timezone_behavior="home",
                    dose_quantity=Decimal("1"),
                    dose_unit="tablet",
                    start_at=start_at,
                    created_at=start_at,
                )
            )
            # every_hours=0.0005 is ~1.8 seconds: a plausible unit slip, and
            # something V1's `gt=0` validator accepted without complaint.
            pathological_id = uuid.uuid4()
            connection.execute(
                tables["regimens"].insert().values(
                    id=pathological_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    medication_id=medication_id,
                    status="active",
                    schedule_rule={
                        "kind": "interval",
                        "anchor_utc": anchor.isoformat(),
                        "every_hours": "0.0005",
                    },
                    home_timezone="Asia/Kolkata",
                    timezone_behavior="home",
                    dose_quantity=Decimal("1"),
                    dose_unit="tablet",
                    start_at=start_at,
                    created_at=start_at,
                )
            )

            healthy_dose_id = uuid.uuid4()
            healthy_scheduled_at = anchor + timedelta(hours=8)
            connection.execute(
                tables["dose_events"].insert().values(
                    id=healthy_dose_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    regimen_id=healthy_id,
                    occurrence_id=_legacy_interval_id(healthy_id, 1, healthy_scheduled_at),
                    action="taken",
                    occurred_at=healthy_scheduled_at,
                    recorded_at=healthy_scheduled_at,
                    device_id=uuid.uuid4(),
                    device_sequence=1,
                )
            )
            pathological_dose_id = uuid.uuid4()
            connection.execute(
                tables["dose_events"].insert().values(
                    id=pathological_dose_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    regimen_id=pathological_id,
                    occurrence_id=uuid.uuid4(),
                    action="taken",
                    occurred_at=anchor + timedelta(hours=1),
                    recorded_at=anchor + timedelta(hours=1),
                    device_id=uuid.uuid4(),
                    device_sequence=1,
                )
            )

        # Must not raise: one malformed regimen cannot abort the migration.
        command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")

        with engine.begin() as connection:
            v2_dose_events = sa.table(
                "dose_events",
                sa.column("id", sa.Uuid()),
                sa.column("nominal_slot", sa.String()),
                sa.column("inventory_status", sa.String()),
            )
            healthy = connection.execute(
                sa.select(v2_dose_events.c.nominal_slot).where(
                    v2_dose_events.c.id == healthy_dose_id
                )
            ).one()
            assert healthy.nominal_slot == "interval:1"

            quarantined = connection.execute(
                sa.select(
                    v2_dose_events.c.nominal_slot, v2_dose_events.c.inventory_status
                ).where(v2_dose_events.c.id == pathological_dose_id)
            ).one()
            assert quarantined.nominal_slot.startswith("legacy_unmapped:")
            assert quarantined.inventory_status == "needs_stock_reconciliation"
    finally:
        engine.dispose()


def test_the_travel_zone_sweep_is_bounded_but_never_budgets_the_home_zone() -> None:
    """The speculative other-zone search runs to completion whenever any ID
    stays unmatched, over a window reaching to whenever the migration happens
    to run -- unbounded work inside the single transaction ensure_current()
    executes at server startup. It draws on one shared budget for the whole
    upgrade now. A dose taken at home must still map however tight that budget
    is, because the home timezone is the regimen's real projection and is never
    budgeted; only the speculative search is, and an ID it cannot reach is left
    for the caller to quarantine, as any unmatchable ID already was."""

    regimen_id = uuid.uuid4()
    regimen = _LegacyRegimen(
        regimen_id=regimen_id,
        schedule_rule={
            "kind": "fixed",
            "local_times": ["08:00"],
            "weekdays": [0, 1, 2, 3, 4, 5, 6],
            "ambiguous_time_policy": "earlier",
        },
        start_at=datetime(2026, 1, 1, tzinfo=UTC),
        home_timezone="Asia/Kolkata",
        timezone_behavior="travel_local",
        timezone_untrusted=False,
        rule_id=uuid.uuid4(),
        variant_id=uuid.uuid4(),
        projection_bound=None,
    )
    horizon = datetime(2026, 1, 10, tzinfo=UTC)

    travel_nominal = datetime(2026, 1, 2, 8, 0)
    travel_scheduled_at = _resolve_local_time(
        travel_nominal, ZoneInfo("Europe/London"), "earlier"
    ).astimezone(UTC)
    travel_id = _legacy_fixed_id(
        regimen_id, travel_nominal, "Europe/London", travel_scheduled_at
    )
    home_nominal = datetime(2026, 1, 3, 8, 0)
    home_scheduled_at = _resolve_local_time(
        home_nominal, ZoneInfo("Asia/Kolkata"), "earlier"
    ).astimezone(UTC)
    home_id = _legacy_fixed_id(
        regimen_id, home_nominal, "Asia/Kolkata", home_scheduled_at
    )
    targets = {travel_id, home_id}

    # Both budgets at zero: the home timezone's own history is still scanned
    # in full, because it is the regimen's real projection rather than
    # speculation. Only the other-zone search and the forward reach are
    # budgeted, so the travel ID is the one left for quarantine.
    exhausted = _map_legacy_fixed_occurrences(regimen, targets, horizon, horizon, [0], [0])
    assert set(exhausted) == {home_id}

    generous: list[int] = [1_000_000]
    both = _map_legacy_fixed_occurrences(
        regimen, targets, horizon, horizon, generous, [_MAX_LEGACY_SWEEP_DAYS]
    )
    assert set(both) == {travel_id, home_id}
    # The budget is consumed by the speculative zones actually swept, and is
    # shared across regimens so a household with many cannot multiply it.
    assert generous[0] < 1_000_000



def test_upgrading_a_stopped_regimen_with_an_invalid_home_timezone_is_safe(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """Stopped invalid-zone history is preserved, but never guessed in UTC."""

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as connection:
            household_id, profile_id, medication_id = _seed_household(connection, tables)
            regimen_id = uuid.uuid4()
            dose_event_id = uuid.uuid4()
            start_at = datetime(2026, 1, 1, tzinfo=UTC)
            legacy_occurrence_id = uuid.uuid4()
            connection.execute(
                tables["regimens"].insert().values(
                    id=regimen_id, household_id=household_id, profile_id=profile_id,
                    medication_id=medication_id, status="stopped",
                    schedule_rule={"kind": "fixed", "local_times": ["08:00"]},
                    home_timezone="Not/AZone", timezone_behavior="home",
                    dose_quantity=Decimal("1"), dose_unit="tablet",
                    start_at=start_at, created_at=start_at,
                )
            )
            connection.execute(
                tables["dose_events"].insert().values(
                    id=dose_event_id,
                    household_id=household_id,
                    profile_id=profile_id,
                    regimen_id=regimen_id,
                    occurrence_id=legacy_occurrence_id,
                    action="taken",
                    occurred_at=start_at,
                    recorded_at=start_at,
                    device_id=uuid.uuid4(),
                    device_sequence=1,
                )
            )

        command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")
        with engine.begin() as connection:
            regimens = sa.table(
                "regimens", sa.column("id", sa.Uuid()),
                sa.column("home_timezone", sa.Text()), sa.column("schedule_rule", sa.JSON()),
            )
            v2_dose_events = sa.table(
                "dose_events",
                sa.column("id", sa.Uuid()),
                sa.column("occurrence_id", sa.Uuid()),
                sa.column("scheduled_at", dosehearth.db.UtcDateTime()),
                sa.column("nominal_slot", sa.String()),
                sa.column("inventory_status", sa.String()),
            )
            row = connection.execute(
                sa.select(regimens.c.home_timezone, regimens.c.schedule_rule)
                .where(regimens.c.id == regimen_id)
            ).one()
            assert row.home_timezone == "UTC"
            assert row.schedule_rule["version"] == 2

            migrated = connection.execute(
                sa.select(
                    v2_dose_events.c.occurrence_id,
                    v2_dose_events.c.scheduled_at,
                    v2_dose_events.c.nominal_slot,
                    v2_dose_events.c.inventory_status,
                ).where(v2_dose_events.c.id == dose_event_id)
            ).one()
            assert migrated.occurrence_id != legacy_occurrence_id
            assert migrated.scheduled_at is None
            assert migrated.nominal_slot == f"legacy_unmapped:{legacy_occurrence_id}"
            assert migrated.inventory_status == "needs_stock_reconciliation"
    finally:
        engine.dispose()


def test_legacy_prn_ids_reused_across_regimens_stay_independent(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """A V1 PRN occurrence_id was created by the client for an unscheduled
    administration and only ever had to be unique within its own regimen.

    Two PRN regimens in one household that reuse the same raw UUID must not
    end up sharing a V2 identity: the (household_id, occurrence_id, revision)
    constraint would reject them as revision-1 twins, and the grouping done by
    occurrence_id would merge their revision streams and OccurrenceState rows
    into one. One regimen's administrations would then disappear from the
    other's `_effective_taken_times`, letting its PRN ceiling be exceeded,
    and a correction to either would land on the merged occurrence.
    """

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as connection:
            household_id, profile_id, medication_id = _seed_household(connection, tables)
            start_at = datetime(2026, 1, 1, tzinfo=UTC)
            schedule_rule = {
                "kind": "prn",
                "max_doses": 2,
                "rolling_window_hours": "24",
                "minimum_interval_hours": "4",
            }
            regimen_a_id = uuid.uuid4()
            regimen_b_id = uuid.uuid4()
            for regimen_id in (regimen_a_id, regimen_b_id):
                connection.execute(
                    tables["regimens"].insert().values(
                        id=regimen_id,
                        household_id=household_id,
                        profile_id=profile_id,
                        medication_id=medication_id,
                        status="active",
                        schedule_rule=schedule_rule,
                        home_timezone="Asia/Kolkata",
                        timezone_behavior="home",
                        dose_quantity=Decimal("1"),
                        dose_unit="tablet",
                        start_at=start_at,
                        created_at=start_at,
                    )
                )

            # One client-supplied PRN UUID, legitimately reused by two
            # regimens because V1 never required it to be unique beyond one.
            shared_occurrence_id = uuid.uuid4()
            dose_event_a_id = uuid.uuid4()
            dose_event_b_id = uuid.uuid4()
            for event_id, regimen_id, day in (
                (dose_event_a_id, regimen_a_id, 2),
                (dose_event_b_id, regimen_b_id, 3),
            ):
                connection.execute(
                    tables["dose_events"].insert().values(
                        id=event_id,
                        household_id=household_id,
                        profile_id=profile_id,
                        regimen_id=regimen_id,
                        occurrence_id=shared_occurrence_id,
                        action="taken",
                        occurred_at=datetime(2026, 1, day, 2, 30, tzinfo=UTC),
                        recorded_at=datetime(2026, 1, day, 2, 30, tzinfo=UTC),
                        device_id=uuid.uuid4(),
                        device_sequence=1,
                    )
                )

        # Must not raise: two unscoped revision-1 twins would violate the V2
        # unique constraint the upgrade installs.
        command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")

        with engine.begin() as connection:
            v2_dose_events = sa.table(
                "dose_events",
                sa.column("id", sa.Uuid()),
                sa.column("regimen_id", sa.Uuid()),
                sa.column("occurrence_id", sa.Uuid()),
                sa.column("occurrence_kind", sa.String()),
                sa.column("nominal_slot", sa.String()),
                sa.column("revision", sa.Integer()),
            )
            rows_by_id = {
                row.id: row
                for row in connection.execute(sa.select(v2_dose_events)).all()
            }
            row_a = rows_by_id[dose_event_a_id]
            row_b = rows_by_id[dose_event_b_id]

            # Distinct identities, neither of them the raw shared UUID.
            assert row_a.occurrence_id != row_b.occurrence_id
            assert row_a.occurrence_id != shared_occurrence_id
            assert row_b.occurrence_id != shared_occurrence_id
            # Each is scoped to its own regimen, so the identity is
            # reproducible rather than merely unique.
            assert row_a.occurrence_id == _derived_id(
                regimen_a_id, f"prn:{shared_occurrence_id}"
            )
            assert row_b.occurrence_id == _derived_id(
                regimen_b_id, f"prn:{shared_occurrence_id}"
            )
            # Both remain independent first revisions, not one merged stream.
            assert row_a.revision == 1
            assert row_b.revision == 1
            assert row_a.occurrence_kind == "prn"
            assert row_b.occurrence_kind == "prn"
            # The raw V1 identity is retained verbatim for the downgrade.
            assert row_a.nominal_slot == f"prn:{shared_occurrence_id}"
            assert row_b.nominal_slot == f"prn:{shared_occurrence_id}"

            # Each regimen keeps its own occurrence state; neither event was
            # dropped and neither history was folded into the other.
            occurrence_states = sa.table(
                "occurrence_states",
                sa.column("occurrence_id", sa.Uuid()),
                sa.column("regimen_id", sa.Uuid()),
                sa.column("revision", sa.Integer()),
            )
            states = {
                row.regimen_id: row
                for row in connection.execute(sa.select(occurrence_states)).all()
            }
            assert set(states) == {regimen_a_id, regimen_b_id}
            assert states[regimen_a_id].occurrence_id == row_a.occurrence_id
            assert states[regimen_b_id].occurrence_id == row_b.occurrence_id
            assert states[regimen_a_id].revision == 1
            assert states[regimen_b_id].revision == 1

        # Both PRN doses are "taken" with no inventory transaction, so the
        # upgrade queued them for stock reconciliation; clear that first, as
        # the attention preflight otherwise refuses before this step.
        assert _clear_inventory_attention(engine)

        # Downgrading restores the raw V1 identity to both rows. That is a
        # collision only V1 permitted, which is why the V2-only constraint is
        # dropped first -- the point is faithfulness to the state they came
        # from, not uniqueness.
        command.downgrade(migrate.alembic_config(url), _PRE_V2_REVISION)

        with engine.begin() as connection:
            restored = {
                row.id: row.occurrence_id
                for row in connection.execute(
                    sa.select(tables["dose_events"].c.id, tables["dose_events"].c.occurrence_id)
                ).all()
            }
            assert restored[dose_event_a_id] == shared_occurrence_id
            assert restored[dose_event_b_id] == shared_occurrence_id
    finally:
        engine.dispose()


def test_downgrade_refuses_while_a_household_timezone_cannot_resolve(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """Rolling back removes the only supported way to fix a bad timezone.

    An installation set up before the value was validated can hold a zone this
    build cannot resolve. On V2 that is survivable -- forecasting returns an
    actionable 409 and a manager repairs it through the household timezone
    route. V1 has neither: its forecast path raises straight out as a 500 and
    there is no endpoint to change the value. So the downgrade must refuse
    while the repair route still exists, rather than strand the installation.
    """

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as connection:
            household_id, _profile_id, _medication_id = _seed_household(connection, tables)
            # Only the pre-validation setup endpoint could ever have stored
            # this, which is exactly the installation being protected.
            connection.execute(
                tables["households"].update()
                .where(tables["households"].c.id == household_id)
                .values(default_timezone="Mars/Olympus_Mons")
            )

        # The upgrade itself is untouched: a household timezone this build
        # cannot resolve is not a reason to refuse moving forward, because the
        # V2 build can report and repair it.
        command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")

        with pytest.raises(RuntimeError) as caught:
            command.downgrade(migrate.alembic_config(url), _PRE_V2_REVISION)
        message = str(caught.value)
        assert "Mars/Olympus_Mons" in message
        assert "timezone" in message

        # Refused means refused: the V2 schema is still in place, so the
        # operator can repair the value and try again.
        with engine.begin() as connection:
            columns = {
                row[1]
                for row in connection.execute(sa.text("PRAGMA table_info(dose_events)"))
            }
        assert "nominal_slot" in columns, "downgrade partially applied before refusing"
    finally:
        engine.dispose()


def test_downgrade_still_succeeds_once_the_timezone_is_repaired(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """The refusal is a gate, not a dead end."""

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as connection:
            household_id, _profile_id, _medication_id = _seed_household(connection, tables)
            connection.execute(
                tables["households"].update()
                .where(tables["households"].c.id == household_id)
                .values(default_timezone="Mars/Olympus_Mons")
            )

        command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")
        with pytest.raises(RuntimeError, match="Mars/Olympus_Mons"):
            command.downgrade(migrate.alembic_config(url), _PRE_V2_REVISION)

        # What a manager would do through the repair route. Written through
        # the typed table so the UUID key binds the way the column stores it.
        with engine.begin() as connection:
            result = connection.execute(
                tables["households"].update()
                .where(tables["households"].c.id == household_id)
                .values(default_timezone="Asia/Kolkata")
            )
            assert result.rowcount == 1

        command.downgrade(migrate.alembic_config(url), _PRE_V2_REVISION)

        with engine.begin() as connection:
            columns = {
                row[1]
                for row in connection.execute(sa.text("PRAGMA table_info(dose_events)"))
            }
        assert "nominal_slot" not in columns
    finally:
        engine.dispose()


_ALLOWED_ACTIONS_REVISION = "5cb9b15fd8fa"

_V2_REGIMENS = sa.table(
    "regimens",
    sa.column("id", sa.Uuid()),
    sa.column("allowed_actions", sa.JSON()),
)


def _seed_regimen(connection, tables, household_id, profile_id, medication_id) -> uuid.UUID:
    regimen_id = uuid.uuid4()
    start_at = datetime(2026, 1, 1, tzinfo=UTC)
    connection.execute(
        tables["regimens"].insert().values(
            id=regimen_id,
            household_id=household_id,
            profile_id=profile_id,
            medication_id=medication_id,
            status="active",
            schedule_rule={
                "kind": "fixed",
                "local_times": ["08:00"],
                "weekdays": [0, 1, 2, 3, 4, 5, 6],
                "ambiguous_time_policy": "earlier",
            },
            home_timezone="Asia/Kolkata",
            timezone_behavior="home",
            dose_quantity=Decimal("1"),
            dose_unit="tablet",
            start_at=start_at,
            created_at=start_at,
        )
    )
    return regimen_id


def test_downgrade_refuses_to_drop_an_enforced_allowed_actions_policy(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """Dropping allowed_actions silently re-permits every dose outcome.

    A non-null policy is a deliberate narrowing of what may be recorded
    against a medication. The older schema has no column to read it from, so
    rolling back does not merely lose a preference -- it restores permissions
    the operator believes are still in force. That is the one thing a
    downgrade must never do quietly.
    """

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as connection:
            household_id, profile_id, medication_id = _seed_household(connection, tables)
            regimen_id = _seed_regimen(
                connection, tables, household_id, profile_id, medication_id
            )

        command.upgrade(migrate.alembic_config(url), _ALLOWED_ACTIONS_REVISION)

        # A manager restricts this regimen. Written through the typed table so
        # the UUID binds the way the column stores it, and asserted so the test
        # cannot pass by having restricted nothing.
        with engine.begin() as connection:
            result = connection.execute(
                _V2_REGIMENS.update()
                .where(_V2_REGIMENS.c.id == regimen_id)
                .values(allowed_actions=["taken", "skipped"])
            )
            assert result.rowcount == 1

        with pytest.raises(RuntimeError) as caught:
            command.downgrade(migrate.alembic_config(url), "f6c2d8a9b410")
        message = str(caught.value)
        assert str(regimen_id) in message
        assert "allowed_actions" in message

        # Refused means refused: the column is still there, so the operator can
        # clear the policy and retry.
        with engine.begin() as connection:
            columns = {
                row[1] for row in connection.execute(sa.text("PRAGMA table_info(regimens)"))
            }
        assert "allowed_actions" in columns
    finally:
        engine.dispose()


def test_downgrade_still_drops_the_column_when_no_regimen_restricts_actions(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """The compatible path is untouched: with no policy anywhere, the old and
    new servers already agree, so there is nothing to lose by rolling back."""

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as connection:
            household_id, profile_id, medication_id = _seed_household(connection, tables)
            _seed_regimen(connection, tables, household_id, profile_id, medication_id)

        command.upgrade(migrate.alembic_config(url), _ALLOWED_ACTIONS_REVISION)
        command.downgrade(migrate.alembic_config(url), "f6c2d8a9b410")

        with engine.begin() as connection:
            columns = {
                row[1] for row in connection.execute(sa.text("PRAGMA table_info(regimens)"))
            }
        assert "allowed_actions" not in columns
    finally:
        engine.dispose()


def _v2_plan(
    variant_id: uuid.UUID,
    *,
    anchor_date: str,
    prescribed: tuple[str, str] = ("1", "tablet"),
    consumed: tuple[str, str] = ("1", "tablet"),
) -> dict[str, object]:
    """The exact shape ``upgrade()`` writes, with the two knobs under test."""

    return {
        "version": 2,
        "inventory_consuming_actions": ["taken"],
        "dose_variants": [
            {
                "variant_id": str(variant_id),
                "label": "Default dose",
                "prescribed_quantity": prescribed[0],
                "prescribed_unit": prescribed[1],
                "inventory_quantity": consumed[0],
                "inventory_unit": consumed[1],
            }
        ],
        "rules": [
            {
                "kind": "calendar",
                "rule_id": str(uuid.uuid4()),
                "dose_variant_id": str(variant_id),
                "local_times": ["08:00"],
                "recurrence": {
                    "kind": "daily",
                    "anchor_date": anchor_date,
                    "interval": 1,
                    "weekdays": [],
                    "specific_dates": [],
                    "on_days": None,
                    "off_days": None,
                },
                "included_dates": [],
                "excluded_dates": [],
                "active_from": None,
                "active_until": None,
                "ambiguous_time_policy": "earlier",
            }
        ],
    }


def _seed_v1_fixed_regimen(engine, tables, *, start_at: datetime) -> uuid.UUID:
    regimen_id = uuid.uuid4()
    with engine.begin() as connection:
        household_id, profile_id, medication_id = _seed_household(connection, tables)
        connection.execute(
            tables["regimens"].insert().values(
                id=regimen_id,
                household_id=household_id,
                profile_id=profile_id,
                medication_id=medication_id,
                status="active",
                schedule_rule={
                    "kind": "fixed",
                    "local_times": ["08:00"],
                    "weekdays": [0, 1, 2, 3, 4, 5, 6],
                    "ambiguous_time_policy": "earlier",
                },
                home_timezone="Asia/Kolkata",
                timezone_behavior="home",
                dose_quantity=Decimal("1"),
                dose_unit="tablet",
                start_at=start_at,
                created_at=start_at,
            )
        )
    return regimen_id


def _rewrite_plan(engine, regimen_id: uuid.UUID, plan: dict[str, object]) -> None:
    v2_regimens = sa.table(
        "regimens", sa.column("id", sa.Uuid()), sa.column("schedule_rule", sa.JSON())
    )
    with engine.begin() as connection:
        connection.execute(
            v2_regimens.update().where(v2_regimens.c.id == regimen_id).values(schedule_rule=plan)
        )


def test_downgrading_a_split_prescribed_and_consumed_dose_refuses(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """V1 holds one dose amount per regimen, in regimens.dose_quantity/unit.

    Separating the prescribed amount from the amount drawn from stock is the
    V2-only capability this PR introduces, so a variant prescribing 10 mg
    while consuming 2 tablets cannot be written back to that single V1 pair.
    The V1 columns carry the *prescribed* figure, so the rolled-back server
    administers correctly but would consume 10 mg from stock for a dose that
    actually costs 2 tablets. Refuse rather than drop the half V1 cannot keep.
    """

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        start_at = datetime(2026, 1, 1, tzinfo=UTC)
        regimen_id = _seed_v1_fixed_regimen(engine, tables, start_at=start_at)
        command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")
        variant_id = uuid.uuid4()

        _rewrite_plan(
            engine,
            regimen_id,
            _v2_plan(
                variant_id,
                anchor_date="2026-01-01",
                prescribed=("10", "mg"),
                consumed=("2", "tablet"),
            ),
        )
        with pytest.raises(RuntimeError, match=str(regimen_id)):
            command.downgrade(migrate.alembic_config(url), _PRE_V2_REVISION)

        # A gate, not a dead end: once the two amounts agree again the same
        # installation downgrades. Everything else about the plan is unchanged.
        _rewrite_plan(engine, regimen_id, _v2_plan(variant_id, anchor_date="2026-01-01"))
        command.downgrade(migrate.alembic_config(url), _PRE_V2_REVISION)

        v1 = sa.table(
            "regimens", sa.column("id", sa.Uuid()), sa.column("schedule_rule", sa.JSON())
        )
        with engine.begin() as connection:
            restored = connection.execute(
                sa.select(v1.c.schedule_rule).where(v1.c.id == regimen_id)
            ).scalar_one()
        assert restored["kind"] == "fixed"
    finally:
        engine.dispose()


def test_downgrading_a_recurrence_anchored_after_the_start_refuses(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """CalendarRecurrence.includes() rejects every date before anchor_date.

    A regimen starting 1 Jan whose daily recurrence is anchored 10 Jan emits
    nothing on 1-9 Jan under V2. The V1 fixed rule has nowhere to record that
    lower bound and emits from the regimen's start_at, so downgrading silently
    invents nine days of doses. The upgrade anchors on the regimen's own
    start, so a migrated regimen still round-trips.
    """

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        start_at = datetime(2026, 1, 1, tzinfo=UTC)
        regimen_id = _seed_v1_fixed_regimen(engine, tables, start_at=start_at)
        command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")
        variant_id = uuid.uuid4()

        _rewrite_plan(engine, regimen_id, _v2_plan(variant_id, anchor_date="2026-01-10"))
        with pytest.raises(RuntimeError, match=str(regimen_id)):
            command.downgrade(migrate.alembic_config(url), _PRE_V2_REVISION)

        # Anchored on the start date it describes, the same plan has an exact
        # V1 form and downgrades. 2026-01-01T00:00Z is 05:30 on 1 Jan in
        # Asia/Kolkata, so the regimen's local start date is 2026-01-01.
        _rewrite_plan(engine, regimen_id, _v2_plan(variant_id, anchor_date="2026-01-01"))
        command.downgrade(migrate.alembic_config(url), _PRE_V2_REVISION)

        v1 = sa.table(
            "regimens", sa.column("id", sa.Uuid()), sa.column("schedule_rule", sa.JSON())
        )
        with engine.begin() as connection:
            restored = connection.execute(
                sa.select(v1.c.schedule_rule).where(v1.c.id == regimen_id)
            ).scalar_one()
        assert restored["kind"] == "fixed"
        assert restored["weekdays"] == [0, 1, 2, 3, 4, 5, 6]
    finally:
        engine.dispose()


def _seed_early_resolution(
    connection, tables, *, days_early: int
) -> tuple[uuid.UUID, uuid.UUID, datetime]:
    """Seed one V1 fixed regimen whose dose was logged ``days_early`` early.

    V1's schedule endpoint served windows up to 62 days wide and its dose
    endpoint accepted whatever occurrence_id that window returned, so this is
    an ordinary supported history: the caregiver saw next week's dose, gave it
    ahead of time, and logged it against that future slot.
    """

    household_id, profile_id, medication_id = _seed_household(connection, tables)
    regimen_id = uuid.uuid4()
    now = datetime.now(UTC)
    start_at = now - timedelta(days=30)
    connection.execute(
        tables["regimens"].insert().values(
            id=regimen_id,
            household_id=household_id,
            profile_id=profile_id,
            medication_id=medication_id,
            status="active",
            schedule_rule={
                "kind": "fixed",
                "local_times": ["08:00"],
                "weekdays": [0, 1, 2, 3, 4, 5, 6],
                "ambiguous_time_policy": "earlier",
            },
            home_timezone="Asia/Kolkata",
            timezone_behavior="home",
            dose_quantity=Decimal("1"),
            dose_unit="tablet",
            start_at=start_at,
            created_at=start_at,
        )
    )

    zone = ZoneInfo("Asia/Kolkata")
    nominal = datetime.combine(
        now.astimezone(zone).date() + timedelta(days=days_early), time(8, 0)
    )
    scheduled_at = _resolve_local_time(nominal, zone, "earlier").astimezone(UTC)
    legacy_occurrence_id = _legacy_fixed_id(regimen_id, nominal, "Asia/Kolkata", scheduled_at)

    stock_lot_id = uuid.uuid4()
    connection.execute(
        tables["stock_lots"].insert().values(
            id=stock_lot_id,
            household_id=household_id,
            medication_id=medication_id,
            canonical_unit="tablet",
            quantity=Decimal("30"),
            created_at=start_at,
        )
    )
    dose_event_id = uuid.uuid4()
    connection.execute(
        tables["dose_events"].insert().values(
            id=dose_event_id,
            household_id=household_id,
            profile_id=profile_id,
            regimen_id=regimen_id,
            occurrence_id=legacy_occurrence_id,
            action="taken",
            # Recorded now, resolving a slot days_early days from now: this is
            # the skew the mapping horizon has to reach across.
            occurred_at=now,
            recorded_at=now,
            device_id=uuid.uuid4(),
            device_sequence=1,
        )
    )
    connection.execute(
        tables["inventory_transactions"].insert().values(
            id=uuid.uuid4(),
            household_id=household_id,
            stock_lot_id=stock_lot_id,
            dose_event_id=dose_event_id,
            transaction_type="consume",
            quantity_delta=Decimal("-1"),
            canonical_unit="tablet",
            occurred_at=now,
            created_at=now,
        )
    )
    return regimen_id, dose_event_id, nominal


def test_a_dose_resolved_days_before_its_slot_keeps_its_authoritative_state(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """An early resolution must migrate to the slot it actually resolved.

    The mapping sweep used to stop two days past the newest event, so a dose
    given more than two days ahead of its scheduled instant matched nothing,
    was quarantined under its raw client-supplied ID, and came back after
    upgrade as an unresolved canonical occurrence -- while its V1 inventory
    consumption had already been applied. Logging that occurrence again would
    decrement the same stock a second time, which is precisely the double
    consumption Schedule V2 exists to prevent.
    """

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as connection:
            regimen_id, dose_event_id, nominal = _seed_early_resolution(
                connection, tables, days_early=10
            )

        command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")

        with engine.begin() as connection:
            v2_dose_events = sa.table(
                "dose_events",
                sa.column("id", sa.Uuid()),
                sa.column("occurrence_id", sa.Uuid()),
                sa.column("nominal_slot", sa.String()),
                sa.column("inventory_status", sa.String()),
            )
            migrated = connection.execute(
                sa.select(
                    v2_dose_events.c.occurrence_id,
                    v2_dose_events.c.nominal_slot,
                    v2_dose_events.c.inventory_status,
                ).where(v2_dose_events.c.id == dose_event_id)
            ).one()

            # Matched to its real slot, not quarantined under the raw ID.
            assert migrated.nominal_slot == nominal.isoformat()
            rule_id = _derived_id(regimen_id, "default-rule")
            variant_id = _derived_id(regimen_id, "default-variant")
            assert migrated.occurrence_id == _calendar_occurrence_id(
                regimen_id, rule_id, nominal.isoformat(), str(variant_id)
            )
            # The V1 consumption is carried over as applied, so the live
            # service will not consume for this occurrence again.
            assert migrated.inventory_status == "applied"

            states = sa.table(
                "occurrence_states",
                sa.column("occurrence_id", sa.Uuid()),
                sa.column("action", sa.String()),
                sa.column("inventory_status", sa.String()),
            )
            state = connection.execute(sa.select(states)).one()
            assert state.occurrence_id == migrated.occurrence_id
            assert state.action == "taken"
            assert state.inventory_status == "applied"
    finally:
        engine.dispose()


def test_a_dose_resolved_far_beyond_the_v1_window_width_still_maps(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """V1 limited a schedule window's WIDTH, never how far ahead it started.

    `GET /api/v1/schedule` rejected only `window_end - window_start > 62 days`,
    so a supported client could ask for a one-day window 400 days out, receive
    that occurrence ID, and resolve the dose immediately. An earlier version of
    this fix measured 62 days from the event instant and quarantined exactly
    that case -- which left the canonical future occurrence unresolved while
    the V1 consumption had already been applied, so the same dose could
    decrement stock twice. The sweep now reaches as far as its work budget
    allows, so this maps.
    """

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as connection:
            regimen_id, dose_event_id, nominal = _seed_early_resolution(
                connection, tables, days_early=400
            )

        command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")

        with engine.begin() as connection:
            v2_dose_events = sa.table(
                "dose_events",
                sa.column("id", sa.Uuid()),
                sa.column("occurrence_id", sa.Uuid()),
                sa.column("nominal_slot", sa.String()),
                sa.column("inventory_status", sa.String()),
            )
            migrated = connection.execute(
                sa.select(
                    v2_dose_events.c.occurrence_id,
                    v2_dose_events.c.nominal_slot,
                    v2_dose_events.c.inventory_status,
                ).where(v2_dose_events.c.id == dose_event_id)
            ).one()
            assert migrated.nominal_slot == nominal.isoformat()
            rule_id = _derived_id(regimen_id, "default-rule")
            variant_id = _derived_id(regimen_id, "default-variant")
            assert migrated.occurrence_id == _calendar_occurrence_id(
                regimen_id, rule_id, nominal.isoformat(), str(variant_id)
            )
            assert migrated.inventory_status == "applied"
    finally:
        engine.dispose()


def test_an_untrusted_legacy_id_cannot_spend_another_regimens_reach(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """A bad UUIDv4 row must not consume the bounded search for valid slots.

    V1 scheduled occurrence IDs were UUIDv5 values. An arbitrary UUIDv4 in a
    scheduled row cannot match a generated V1 slot, so the migration should
    quarantine that row directly and preserve its search allocation for later
    regimens. Otherwise one early row can use the household-wide budget and
    leave a valid future dose under a second regimen unmapped.
    """

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as connection:
            _first_regimen, invalid_event_id, _ = _seed_early_resolution(
                connection, tables, days_early=0
            )
            untrusted_id = uuid.uuid4()
            connection.execute(
                tables["dose_events"]
                .update()
                .where(tables["dose_events"].c.id == invalid_event_id)
                .values(occurrence_id=untrusted_id)
            )
            _second_regimen, valid_event_id, valid_nominal = _seed_early_resolution(
                connection, tables, days_early=70
            )

        command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")

        v2_events = sa.table(
            "dose_events",
            sa.column("id", sa.Uuid()),
            sa.column("nominal_slot", sa.String()),
            sa.column("inventory_status", sa.String()),
        )
        with engine.begin() as connection:
            invalid = connection.execute(
                sa.select(v2_events.c.nominal_slot, v2_events.c.inventory_status).where(
                    v2_events.c.id == invalid_event_id
                )
            ).one()
            valid = connection.execute(
                sa.select(v2_events.c.nominal_slot, v2_events.c.inventory_status).where(
                    v2_events.c.id == valid_event_id
                )
            ).one()

        assert invalid.nominal_slot == f"legacy_unmapped:{untrusted_id}"
        assert invalid.inventory_status == "needs_stock_reconciliation"
        assert valid.nominal_slot == valid_nominal.isoformat()
        assert valid.inventory_status == "applied"
    finally:
        engine.dispose()


def _seed_upgraded_household_with_attention(
    url: str, tables: dict[str, sa.TableClause], engine, *, status: str
) -> uuid.UUID:
    """Upgrade a clean V1 household, then mark one occurrence as suspect.

    ``status`` is set directly rather than through the migration so the only
    reason the downgrade can refuse is the attention state itself --
    ``conversion_error`` in particular is never produced by upgrade(), only by
    the running V2 service, so it stands for a discrepancy that arose after
    the upgrade and exists nowhere in the V1 data.
    """

    with engine.begin() as connection:
        household_id, profile_id, medication_id = _seed_household(connection, tables)
        regimen_id = uuid.uuid4()
        start_at = datetime(2026, 1, 1, tzinfo=UTC)
        connection.execute(
            tables["regimens"].insert().values(
                id=regimen_id,
                household_id=household_id,
                profile_id=profile_id,
                medication_id=medication_id,
                status="active",
                schedule_rule={
                    "kind": "fixed",
                    "local_times": ["08:00"],
                    "weekdays": [0, 1, 2, 3, 4, 5, 6],
                    "ambiguous_time_policy": "earlier",
                },
                home_timezone="Asia/Kolkata",
                timezone_behavior="home",
                dose_quantity=Decimal("1"),
                dose_unit="tablet",
                start_at=start_at,
                created_at=start_at,
            )
        )
        nominal = datetime(2026, 1, 2, 8, 0)
        zone = ZoneInfo("Asia/Kolkata")
        scheduled_at = _resolve_local_time(nominal, zone, "earlier").astimezone(UTC)
        legacy_occurrence_id = _legacy_fixed_id(
            regimen_id, nominal, "Asia/Kolkata", scheduled_at
        )
        stock_lot_id = uuid.uuid4()
        connection.execute(
            tables["stock_lots"].insert().values(
                id=stock_lot_id,
                household_id=household_id,
                medication_id=medication_id,
                canonical_unit="tablet",
                quantity=Decimal("30"),
                created_at=start_at,
            )
        )
        dose_event_id = uuid.uuid4()
        connection.execute(
            tables["dose_events"].insert().values(
                id=dose_event_id,
                household_id=household_id,
                profile_id=profile_id,
                regimen_id=regimen_id,
                occurrence_id=legacy_occurrence_id,
                action="taken",
                occurred_at=scheduled_at,
                recorded_at=scheduled_at,
                device_id=uuid.uuid4(),
                device_sequence=1,
            )
        )
        connection.execute(
            tables["inventory_transactions"].insert().values(
                id=uuid.uuid4(),
                household_id=household_id,
                stock_lot_id=stock_lot_id,
                dose_event_id=dose_event_id,
                transaction_type="consume",
                quantity_delta=Decimal("-1"),
                canonical_unit="tablet",
                occurred_at=scheduled_at,
                created_at=scheduled_at,
            )
        )

    command.upgrade(migrate.alembic_config(url), "f6c2d8a9b410")

    states = sa.table(
        "occurrence_states",
        sa.column("occurrence_id", sa.Uuid()),
        sa.column("inventory_status", sa.String()),
    )
    with engine.begin() as connection:
        # The clean upgrade leaves nothing outstanding, so the refusal below
        # can only come from the state this line creates.
        assert not list(
            connection.scalars(
                sa.select(states.c.occurrence_id).where(
                    states.c.inventory_status.in_(_UNRESOLVED_INVENTORY_STATUSES)
                )
            )
        )
        connection.execute(states.update().values(inventory_status=status))
    return legacy_occurrence_id


def test_downgrade_refuses_while_a_dose_inventory_state_is_unresolved(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """The attention queue is the only record that a stock count is wrong.

    downgrade() drops occurrence_states and dose_events.inventory_status, and
    V1 has no equivalent anywhere, so rolling back would not fix the
    discrepancy -- it would delete the sole indication that one exists and
    leave the household dispensing against a number nobody knows is wrong.
    """

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        _seed_upgraded_household_with_attention(
            url, tables, engine, status="conversion_error"
        )
        with pytest.raises(RuntimeError, match="unresolved inventory state"):
            command.downgrade(migrate.alembic_config(url), _PRE_V2_REVISION)
    finally:
        engine.dispose()


def test_downgrade_still_succeeds_once_inventory_attention_is_cleared(
    pre_v2_db: tuple[str, dict[str, sa.TableClause]],
) -> None:
    """Positive control for the refusal above.

    Once a manager has corrected the stock and marked each item reconciled,
    the same database downgrades and restores its V1 occurrence identity, so
    the preflight blocks an unreviewed rollback rather than rollback itself.
    """

    url, tables = pre_v2_db
    engine = create_engine(url, future=True)
    try:
        legacy_occurrence_id = _seed_upgraded_household_with_attention(
            url, tables, engine, status="conversion_error"
        )
        assert _clear_inventory_attention(engine)

        command.downgrade(migrate.alembic_config(url), _PRE_V2_REVISION)
        with engine.begin() as connection:
            restored = connection.execute(
                sa.select(tables["dose_events"].c.occurrence_id)
            ).scalar_one()
            assert restored == legacy_occurrence_id
    finally:
        engine.dispose()
