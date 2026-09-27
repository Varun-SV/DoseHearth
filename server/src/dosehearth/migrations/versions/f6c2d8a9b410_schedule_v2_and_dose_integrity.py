"""schedule v2, routine anchors, and occurrence reconciliation

Revision ID: f6c2d8a9b410
Revises: d31a7b2c4e90
Create Date: 2026-08-21 14:10:00.000000
"""

# Alembic can execute revisions without registering them in sys.modules.
# Keep dataclass annotations eager so Python does not need that module lookup.

import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

import sqlalchemy as sa
from alembic import op

import dosehearth.db

revision: str = "f6c2d8a9b410"
down_revision: str | None = "d31a7b2c4e90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEDULE_NAMESPACE = uuid.UUID("956d9a52-f891-5f89-9cb8-e4fbb3a35f3d")
_MAX_LEGACY_INTERVAL_CANDIDATES = 2_000_000
# The travel-zone sweep below costs (days of history x ~498 IANA zones), and it
# runs to completion whenever even one occurrence ID cannot be matched -- the
# ordinary case, since a V1 occurrence_id was client-supplied and never verified
# against the regimen's projection. Unbounded, three travel_local regimens with
# ~2.5 years of history took 82s for a single household, against 0.18s for the
# equivalent home-timezone regimen. env.py wraps the whole upgrade in one
# transaction and ensure_current() runs it at server startup, so that lets a
# large household exceed a container start timeout, roll back, and retry the
# identical slow path on every boot with no way out.
#
# The horizon each sweep runs to is max(migration_now, ...), so the window is
# the regimen's whole history up to the day the migration happens to run: the
# cost grows the longer an installation waits to upgrade.
#
# This is one budget for the entire upgrade rather than one per regimen, so a
# household with ten travel regimens cannot multiply it. At ~15us per candidate
# it bounds the speculative work to roughly 15s for the whole migration, which
# leaves ample headroom over a realistic single-regimen sweep (~125k candidates
# for eight months of daily history across all 498 zones) while still cutting
# off the unbounded case. Every regimen keeps its full, unbudgeted home-zone
# scan, which is the projection that actually matches non-travel doses; only
# the speculative other-zone search draws on this. An ID the budget does not
# reach is quarantined and flagged needs_stock_reconciliation for a human,
# exactly as an unmatchable ID already was.
_MAX_LEGACY_TRAVEL_ZONE_CANDIDATES = 1_000_000

# A V1 client could resolve a scheduled dose long before its slot arrived, so
# the sweeps below have to look *past* the newest event to find the slot it
# resolved. How far past is not a matter of taste -- it is decided by what the
# V1 API could actually issue:
#
#   * occurrences_for_regimen() clamped every projection to
#     min(window_end, end_at, stopped_at). For a regimen carrying either
#     boundary that is an EXACT upper bound: V1 could not mint an occurrence ID
#     beyond it, so sweeping to it and stopping is complete, not a guess.
#   * For an open-ended active regimen there is no such bound. V1's schedule
#     endpoint limited only the WIDTH of a window (MAX_WINDOW = 62 days), never
#     how far ahead it could start, so a client could legitimately ask for a
#     one-day window years out and resolve that dose immediately. No finite
#     horizon covers that, and an unbounded sweep is exactly the startup-timeout
#     hazard the interval cap below exists to prevent.
#
# So: sweep to the regimen's own boundary when it has one, and otherwise as far
# as a fixed work budget reaches. An ID past that still takes the quarantine
# path -- preserved under its own identity and flagged
# needs_stock_reconciliation for a human -- rather than being lost or aborting
# the upgrade. That residue is stated plainly here because the alternative,
# pretending a round number is "every slot a client could have shown", is what
# made the previous two-day horizon look correct while it silently quarantined
# every dose given more than two days early.
#
# The budget is expressed in days for the calendar sweep and divided fairly
# among fixed regimens that need mapping, so a short interval does not shrink
# the reach into uselessness and an early regimen cannot starve a later one.
# ~110 years of daily slots costs 40k hashes for one one-slot-a-day regimen;
# the total across all fixed regimens remains bounded by this same budget.
_MAX_LEGACY_SWEEP_DAYS = 40_000
_LEGACY_EARLY_RESOLUTION_WINDOW = timedelta(days=62)


@dataclass(frozen=True, slots=True)
class _LegacyRegimen:
    regimen_id: uuid.UUID
    schedule_rule: dict[str, object]
    start_at: datetime
    home_timezone: str
    timezone_behavior: str
    # An invalid zone on a stopped legacy record is normalized only to make
    # its V2 document parseable.  Its historical scheduled IDs cannot safely
    # be reprojected through that substitute zone.
    timezone_untrusted: bool
    rule_id: uuid.UUID
    variant_id: uuid.UUID
    # min(end_at, stopped_at) -- the instant past which V1's
    # occurrences_for_regimen() clamped this regimen's projection, and so the
    # last slot for which a legacy occurrence_id can exist. None means the
    # regimen was open-ended and no exact bound is available.
    projection_bound: datetime | None


def _allocate_legacy_reach_budgets(
    legacy_regimens: dict[uuid.UUID, _LegacyRegimen],
    targets_by_regimen: dict[uuid.UUID, set[uuid.UUID]],
) -> dict[uuid.UUID, list[int]]:
    """Reserve a deterministic part of the total work budget per fixed plan."""

    regimen_ids = sorted(
        (
            regimen_id
            for regimen_id in targets_by_regimen
            if legacy_regimens[regimen_id].schedule_rule.get("kind") == "fixed"
            and not legacy_regimens[regimen_id].timezone_untrusted
        ),
        key=str,
    )
    if len(regimen_ids) > _MAX_LEGACY_SWEEP_DAYS:
        raise RuntimeError(
            "cannot migrate legacy schedules: there are more fixed regimens than "
            "the bounded occurrence-mapping work budget can safely allocate"
        )
    base, extra = divmod(_MAX_LEGACY_SWEEP_DAYS, max(1, len(regimen_ids)))
    return {
        regimen_id: [base + int(index < extra)]
        for index, regimen_id in enumerate(regimen_ids)
    }


@dataclass(frozen=True, slots=True)
class _MigratedOccurrence:
    occurrence_id: uuid.UUID
    scheduled_at: datetime
    nominal_slot: str


def _derived_id(regimen_id: uuid.UUID | str, label: str) -> uuid.UUID:
    return uuid.uuid5(_SCHEDULE_NAMESPACE, f"{regimen_id}:{label}")


def _uuid(value: uuid.UUID | str) -> uuid.UUID:
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


def _legacy_prn_id(nominal_slot: object) -> uuid.UUID | None:
    """The raw V1 occurrence ID recorded in a PRN row's ``prn:`` label.

    Returns None when the label is missing or unparseable, so downgrade()
    leaves such a row's identity alone rather than guessing at one.
    """

    if not isinstance(nominal_slot, str) or not nominal_slot.startswith("prn:"):
        return None
    try:
        return uuid.UUID(nominal_slot.removeprefix("prn:"))
    except ValueError:
        return None


def _legacy_zone(regimen_id: uuid.UUID, zone_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(zone_name)
    except ZoneInfoNotFoundError as error:
        raise RuntimeError(
            f"cannot migrate regimen {regimen_id}: home_timezone {zone_name!r} is not a "
            "known IANA timezone"
        ) from error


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


def _earliest_boundary(*values: object) -> datetime | None:
    """The earliest real datetime among ``values``, or None if there is none."""

    moments = [_aware_datetime(value) for value in values if isinstance(value, datetime)]
    return min(moments) if moments else None


def _sweep_horizon(regimen: _LegacyRegimen, event_horizon: datetime) -> datetime:
    """How far past the newest event this regimen's slots can be searched.

    ``event_horizon`` already covers the events themselves. Beyond it, the
    regimen's own projection boundary is an exact stop when it has one; an
    open-ended regimen instead gets the fixed day budget, which is a bound on
    work rather than a claim about what V1 could issue. See
    ``_MAX_LEGACY_SWEEP_DAYS``.
    """

    budgeted = event_horizon + timedelta(days=_MAX_LEGACY_SWEEP_DAYS)
    if regimen.projection_bound is None:
        return budgeted
    # Never search past the boundary (no slot can exist there), and never past
    # the budget either -- end_at is caller-supplied and can be centuries out.
    return min(budgeted, max(event_horizon, regimen.projection_bound))


def _map_legacy_fixed_occurrences(
    regimen: _LegacyRegimen,
    target_ids: set[uuid.UUID],
    horizon: datetime,
    event_horizon: datetime,
    travel_budget: list[int],
    reach_budget: list[int],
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
    # The home timezone is the regimen's actual projection, so the days that
    # cover its own history are always scanned in full. Two budgets bound the
    # speculative work on top of that: travel_budget for the other-zone sweep
    # (see _MAX_LEGACY_TRAVEL_ZONE_CANDIDATES) and this regimen's allocated
    # reach_budget for days past the newest event (see
    # _MAX_LEGACY_SWEEP_DAYS). Reach is allocated before processing any rows,
    # so an earlier regimen with an unmappable ID cannot consume the later
    # regimens' search allowance.
    event_horizon_utc = event_horizon.astimezone(UTC)
    for zone_name in zone_names:
        if not unresolved:
            break
        speculative = zone_name != regimen.home_timezone
        if speculative and travel_budget[0] <= 0:
            break
        zone = ZoneInfo(zone_name)
        current = start_utc.astimezone(zone).date() - timedelta(days=1)
        final = horizon_utc.astimezone(zone).date() + timedelta(days=1)
        # Days at or before this one cover the regimen's own history and are
        # always scanned; days after it are the speculative forward reach and
        # draw on the shared budget.
        reach_from = event_horizon_utc.astimezone(zone).date()
        while current <= final and unresolved:
            if speculative and travel_budget[0] <= 0:
                break
            beyond_events = current > reach_from
            if beyond_events and reach_budget[0] <= 0:
                break
            if current.weekday() in weekdays:
                if beyond_events:
                    reach_budget[0] -= 1
                for local_time in local_times:
                    if speculative:
                        travel_budget[0] -= 1
                    nominal = datetime.combine(current, local_time)
                    aware = _resolve_local_time(nominal, zone, policy)
                    scheduled_at = aware.astimezone(UTC)
                    if scheduled_at < start_utc or scheduled_at > horizon_utc:
                        continue
                    # V1's occurrence ID was derived from whatever
                    # precision local_time actually had (its
                    # time.fromisoformat validator accepted seconds), so
                    # matching an existing row's ID requires the exact,
                    # possibly seconds-bearing nominal. But
                    # CalendarScheduleRuleV2 canonicalizes local_times to
                    # minute precision on every read, so the live app will
                    # always project this same slot at minute precision --
                    # the new V2 ID and scheduled_at must be derived from
                    # that canonical instant instead, or a migrated taken
                    # event would never resolve to the occurrence the app
                    # actually displays going forward.
                    legacy_id = _legacy_fixed_id(
                        regimen.regimen_id,
                        nominal,
                        zone_name,
                        scheduled_at,
                    )
                    if legacy_id not in unresolved:
                        continue
                    canonical_local_time = local_time.replace(second=0, microsecond=0)
                    canonical_nominal = datetime.combine(current, canonical_local_time)
                    canonical_scheduled_at = _resolve_local_time(
                        canonical_nominal, zone, policy
                    ).astimezone(UTC)
                    nominal_slot = canonical_nominal.isoformat()
                    mappings[legacy_id] = _MigratedOccurrence(
                        occurrence_id=_v2_calendar_id(regimen, nominal_slot),
                        scheduled_at=canonical_scheduled_at,
                        nominal_slot=nominal_slot,
                    )
                    unresolved.remove(legacy_id)
            current += timedelta(days=1)

    if (
        unresolved
        and reach_budget[0] <= 0
        and horizon_utc > event_horizon_utc
    ):
        # A row whose identity may be a legitimate far-future V1 slot must not
        # be quarantined just because this regimen exhausted its fair share of
        # the bounded search. The canonical V2 occurrence could otherwise be
        # exposed as unresolved while its old event already consumed stock.
        # Abort the transaction so the operator can raise the work budget or
        # otherwise resolve this installation before upgrading.
        raise RuntimeError(
            f"cannot migrate regimen {regimen.regimen_id}: legacy occurrence mapping "
            "exhausted its bounded work allocation while IDs remain unresolved; "
            "the upgrade was aborted instead of quarantining a possibly valid dose"
        )

    # A V1 dose event's occurrence_id was client-supplied and never verified
    # against the regimen's actual projection, so a row can exist whose ID
    # was never produced by this search. Aborting the whole upgrade for one
    # unmappable row would block every other household's migration; the
    # caller quarantines these by their own original ID instead.
    return mappings


def _map_legacy_interval_occurrences(
    regimen: _LegacyRegimen,
    target_ids: set[uuid.UUID],
    horizon: datetime,
    event_horizon: datetime,
) -> dict[uuid.UUID, _MigratedOccurrence]:
    raw = regimen.schedule_rule
    anchor = _aware_datetime(raw["anchor_utc"]).astimezone(UTC)  # type: ignore[arg-type,index]
    every = timedelta(hours=float(Decimal(str(raw["every_hours"]))))  # type: ignore[index]
    interval_us = _timedelta_microseconds(every)
    if interval_us <= 0:
        # Malformed beyond anything this projection can enumerate. Quarantine
        # this regimen's events rather than aborting -- see the cap below.
        return {}

    offset_us = _timedelta_microseconds(regimen.start_at.astimezone(UTC) - anchor)
    first_index = max(0, -(-offset_us // interval_us)) if offset_us > 0 else 0
    horizon_utc = horizon.astimezone(UTC)
    horizon_us = _timedelta_microseconds(horizon_utc - anchor)
    last_index = horizon_us // interval_us if horizon_us >= 0 else -1
    # The cap below is about a regimen whose OWN history is pathological, so
    # measure it against the events rather than the forward reach. A long reach
    # on a short interval multiplies into a lot of indices, and refusing the
    # whole regimen for that would quarantine ordinary hourly schedules that
    # migrate fine today.
    event_us = _timedelta_microseconds(event_horizon.astimezone(UTC) - anchor)
    event_last_index = event_us // interval_us if event_us >= 0 else -1
    candidate_count = max(0, event_last_index - first_index + 1)
    if candidate_count > _MAX_LEGACY_INTERVAL_CANDIDATES:
        # V1 only required every_hours > 0, so a single decimal/unit slip
        # (every_hours=0.0005, say) produces tens of millions of candidates.
        # Raising here propagated out of upgrade() and aborted the one shared
        # transaction for the WHOLE database -- on the multi-tenant Postgres
        # profile that is every household on the server, none of which have
        # anything wrong with them. Return no mappings instead, so this
        # regimen's events are quarantined by the caller under their own IDs
        # and flagged needs_stock_reconciliation, exactly as every other
        # unmappable row in this migration is.
        return {}

    # Search forward past the events, but never more indices than the cap.
    reach_limit = first_index + _MAX_LEGACY_INTERVAL_CANDIDATES - 1
    last_index = min(last_index, max(event_last_index, reach_limit))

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

    # See the matching comment in _map_legacy_fixed_occurrences: an
    # unresolved ID is quarantined by the caller rather than aborting the
    # migration for every other household.
    return mappings


def _map_legacy_scheduled_occurrences(
    regimen: _LegacyRegimen,
    target_ids: set[uuid.UUID],
    event_horizon: datetime,
    travel_budget: list[int],
    reach_budget: list[int],
) -> dict[uuid.UUID, _MigratedOccurrence]:
    horizon = _sweep_horizon(regimen, event_horizon)
    kind = str(regimen.schedule_rule.get("kind"))
    if kind == "fixed":
        return _map_legacy_fixed_occurrences(
            regimen, target_ids, horizon, event_horizon, travel_budget, reach_budget
        )
    if kind == "interval":
        return _map_legacy_interval_occurrences(
            regimen, target_ids, horizon, event_horizon
        )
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
        sa.column("status", sa.String()),
        sa.column("start_at", dosehearth.db.UtcDateTime()),
        sa.column("end_at", dosehearth.db.UtcDateTime()),
        sa.column("stopped_at", dosehearth.db.UtcDateTime()),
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
        home_timezone = str(row["home_timezone"])
        timezone_untrusted = False
        try:
            home_zone = _legacy_zone(regimen_id, home_timezone)
        except RuntimeError:
            # A stopped legacy regimen cannot produce another dose, so a
            # historical invalid zone should not strand the whole household at
            # startup. Preserve its raw dose history through the existing
            # quarantine path and normalize the inactive row to UTC solely so
            # the V2 document remains parseable. Active records still fail
            # clearly rather than silently changing an ongoing schedule.
            if row["status"] != "stopped":
                raise
            home_timezone = "UTC"
            timezone_untrusted = True
            home_zone = ZoneInfo(home_timezone)
            connection.execute(
                regimens.update()
                .where(regimens.c.id == row["id"])
                .values(home_timezone=home_timezone)
            )
        legacy_regimens[regimen_id] = _LegacyRegimen(
            regimen_id=regimen_id,
            schedule_rule=dict(raw),
            start_at=start_at,
            home_timezone=home_timezone,
            timezone_behavior=row["timezone_behavior"],
            timezone_untrusted=timezone_untrusted,
            rule_id=rule_id,
            variant_id=variant_id,
            projection_bound=_earliest_boundary(row["end_at"], row["stopped_at"]),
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
            anchor_date = start_at.astimezone(home_zone).date().isoformat()
            # A V1 fixed schedule's weekday list was interpreted through a
            # frozenset and so could validly contain duplicates (e.g.
            # [0, 0, 2]); the V2 CalendarRecurrenceInput schema rejects
            # them outright, so copying the raw list unchanged would leave
            # the migrated regimen unparsable.
            weekdays = sorted(set(raw.get("weekdays", range(7))))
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
            # V1's time.fromisoformat validator accepted seconds-bearing
            # values (e.g. "08:00:30"); CalendarScheduleRuleV2 canonicalizes
            # local_times to minute precision on every read, so storing the
            # raw value would leave the persisted document silently
            # inconsistent with what every read of it actually produces.
            canonical_local_times = [
                time.fromisoformat(str(item)).replace(second=0, microsecond=0).isoformat(
                    timespec="minutes"
                )
                for item in raw["local_times"]
            ]
            # Two distinct second-precision V1 slots (e.g. 08:00:10 and
            # 08:00:20) can canonicalize to the same minute. Writing that
            # collision through would leave a `local_times` list with a
            # duplicate entry, and CalendarScheduleRuleV2 rejects duplicate
            # local_times on every read -- the regimen would upgrade
            # successfully and then fail to load at all. There is no V2
            # representation for two sub-minute-distinct slots (V2 local
            # times are always minute precision), so this can only be
            # surfaced, not silently resolved.
            if len(canonical_local_times) != len(set(canonical_local_times)):
                raise RuntimeError(
                    f"cannot migrate legacy regimen {regimen_id}: local times "
                    f"{raw['local_times']!r} collapse to duplicate minute-precision "
                    f"values {canonical_local_times!r}"
                )
            rule = {
                "kind": "calendar",
                "rule_id": str(rule_id),
                "dose_variant_id": str(variant_id),
                "local_times": canonical_local_times,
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
        legacy_occurrence_id = _uuid(row["occurrence_id"])
        # V1 scheduled IDs were generated with UUIDv5. Other versions cannot
        # be a schedule projection identity, so leave those client-supplied
        # values for the normal quarantine path instead of spending speculative
        # search work trying to prove an impossible match.
        if legacy_occurrence_id.version == 5:
            targets_by_regimen[regimen_id].add(legacy_occurrence_id)
        horizon = max(
            migration_now,
            _aware_datetime(row["occurred_at"]),
            _aware_datetime(row["recorded_at"]),
        ) + _LEGACY_EARLY_RESOLUTION_WINDOW
        horizon_by_regimen[regimen_id] = max(
            horizon_by_regimen.get(regimen_id, regimen.start_at),
            horizon,
        )

    mappings_by_regimen: dict[
        uuid.UUID, dict[uuid.UUID, _MigratedOccurrence]
    ] = {}
    travel_budget = [_MAX_LEGACY_TRAVEL_ZONE_CANDIDATES]
    # Keep the total speculative home-zone search bounded while reserving a
    # deterministic share for every regimen. A single open-ended regimen with
    # an unmatchable UUIDv5 ID must not starve a later regimen whose legitimate
    # V1 slot is close to its own event horizon. Exhaustion with a plausible ID
    # still unresolved aborts the migration instead of creating an ambiguous
    # event that could leave its canonical V2 occurrence independently open.
    reach_budgets = _allocate_legacy_reach_budgets(
        legacy_regimens, targets_by_regimen
    )
    for regimen_id, target_ids in targets_by_regimen.items():
        regimen = legacy_regimens[regimen_id]
        if regimen.timezone_untrusted:
            # A stopped legacy row with an invalid IANA zone was normalized to
            # UTC solely to preserve an operable V2 document.  Using UTC to
            # derive historical scheduled IDs would assert facts the source
            # data cannot support, so let every scheduled event take the
            # existing legacy_unmapped quarantine path below.
            mappings_by_regimen[regimen_id] = {}
            continue
        mappings_by_regimen[regimen_id] = _map_legacy_scheduled_occurrences(
            regimen,
            target_ids,
            horizon_by_regimen[regimen_id],
            travel_budget,
            reach_budgets.get(regimen_id, [_MAX_LEGACY_SWEEP_DAYS]),
        )

    # occurrence_id on a V1 dose event was client-supplied and never
    # verified against the regimen's own schedule projection, so a row can
    # carry an ID this migration's projection search never produces (see
    # _map_legacy_fixed_occurrences / _map_legacy_interval_occurrences).
    # Such rows are quarantined under their original ID instead of
    # aborting the migration for every other household.
    quarantined_row_ids: set[uuid.UUID] = set()
    normalized: list[tuple[sa.RowMapping, str, uuid.UUID, datetime | None, str]] = []
    for row in rows:
        regimen_id = _uuid(row["regimen_id"])
        regimen = legacy_regimens[regimen_id]
        legacy_occurrence_id = _uuid(row["occurrence_id"])
        if regimen.schedule_rule.get("kind") == "prn":
            occurrence_kind = "prn"
            # A V1 PRN occurrence_id was generated by the client for an
            # unscheduled administration and only ever had to be unique
            # within its own regimen. Two regimens in one household that
            # happen to reuse the same raw UUID must not collide under the
            # (household_id, occurrence_id, revision) constraint the V2
            # schema enforces below, and must not have their revision
            # streams, OccurrenceState rows, or PRN limit accounting merged
            # by the grouping this function does by occurrence_id -- one
            # regimen's administrations would vanish from the other's
            # history and its PRN ceiling could then be exceeded. Store a
            # regimen-scoped identity, exactly as the quarantine path below
            # does; nominal_slot keeps the original raw ID so downgrade()
            # can restore it verbatim.
            occurrence_id = _derived_id(regimen_id, f"prn:{legacy_occurrence_id}")
            scheduled_at = None
            nominal_slot = f"prn:{legacy_occurrence_id}"
        else:
            occurrence_kind = "scheduled"
            migrated = mappings_by_regimen.get(regimen_id, {}).get(legacy_occurrence_id)
            if migrated is None:
                quarantined_row_ids.add(_uuid(row["id"]))
                # The raw legacy_occurrence_id was client-supplied and only
                # ever guaranteed unique within its own regimen's schedule,
                # never checked against any other regimen's. Two regimens
                # that happen to reuse the same raw UUID must not collide
                # under the (household_id, occurrence_id, revision) unique
                # constraint the V2 schema enforces below, nor have their
                # histories merged by the grouping this function does by
                # occurrence_id -- so the identity actually stored is
                # derived from (regimen_id, legacy_occurrence_id) rather
                # than the unscoped raw ID.
                occurrence_id = _derived_id(regimen_id, f"legacy_unmapped:{legacy_occurrence_id}")
                scheduled_at = None
                nominal_slot = f"legacy_unmapped:{legacy_occurrence_id}"
            else:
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

    # The migrated single-revision-per-occurrence view can represent at most
    # one applied "taken" consumption for an occurrence. V1 never reversed a
    # consumption on correction, so either a "taken" corrected away and never
    # taken again leaves that consumption unreversed, or a "taken" corrected
    # away and then taken again applies a second, unreconciled consumption
    # -- in both cases the ledger no longer matches what the occurrence's
    # final action implies. Flag the final (current) revision for manual
    # reconciliation instead of silently reporting a state -- "not_required"
    # or a lone "applied" -- that would let a future correction consume or
    # skip stock that was already accounted for differently.
    final_by_key: dict[tuple[uuid.UUID, uuid.UUID], tuple[uuid.UUID, str]] = {}
    applied_taken_count: defaultdict[tuple[uuid.UUID, uuid.UUID], int] = defaultdict(int)
    for row, _occurrence_kind, occurrence_id, _scheduled_at, _nominal_slot in normalized:
        key = (_uuid(row["household_id"]), occurrence_id)
        final_by_key[key] = (_uuid(row["id"]), row["action"])
        if row["action"] == "taken" and row["id"] in applied_ids:
            applied_taken_count[key] += 1
    unreconciled_final_ids = {
        final_id
        for key, (final_id, final_action) in final_by_key.items()
        if applied_taken_count[key] != (1 if final_action == "taken" else 0)
    }

    revisions: defaultdict[tuple[uuid.UUID, uuid.UUID], int] = defaultdict(int)
    for row, occurrence_kind, occurrence_id, scheduled_at, nominal_slot in normalized:
        household_id = _uuid(row["household_id"])
        key = (household_id, occurrence_id)
        revisions[key] += 1
        row_id = _uuid(row["id"])
        if row_id in unreconciled_final_ids:
            inventory_status = "needs_stock_reconciliation"
        elif row["action"] == "taken":
            # A quarantined row's occurrence_id is its own original,
            # unverified ID rather than one this migration proved belongs
            # to the regimen's schedule, so a recorded "applied" transaction
            # against it cannot be trusted to represent this occurrence.
            inventory_status = (
                "applied"
                if row["id"] in applied_ids and row_id not in quarantined_row_ids
                else "needs_stock_reconciliation"
            )
        else:
            inventory_status = "not_required"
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


def _regimen_local_start_date(home_timezone: object, start_at: object) -> date | None:
    """A regimen's start as a date in its own home timezone.

    ``None`` when that timezone does not resolve on this build. Callers treat
    that as "no V1 form" rather than comparing an anchor against a guessed
    boundary -- a downgrade is not the place to invent a clinical date.
    """

    try:
        zone = ZoneInfo(str(home_timezone))
    except (ZoneInfoNotFoundError, ValueError):
        return None
    if not isinstance(start_at, datetime):
        return None
    moment = start_at if start_at.tzinfo is not None else start_at.replace(tzinfo=UTC)
    return moment.astimezone(zone).date()


def _exact_amount(value: object) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (ArithmeticError, ValueError):
        return None


def _v1_schedule_from_v2(
    plan: dict[str, object], start_local_date: date | None
) -> dict[str, object] | None:
    """Reverse exactly what ``_upgrade_schedule_documents`` can produce.

    A regimen this migration migrated always ends up with a single V2 rule
    of kind "calendar" (daily/weekly recurrence, no extra dates or active
    window), "elapsed_interval", or "prn" -- the direct image of a V1
    "fixed", "interval", or "prn" schedule_rule. That mapping has no other
    inputs, so it is exactly invertible. A regimen created after the
    upgrade using genuinely V2-only shape (multiple rules, "relative",
    included/excluded dates, an active window, ...) has no V1 form; this
    returns ``None`` for those and the caller leaves them untouched.
    """

    if set(plan.get("inventory_consuming_actions", ["taken"])) != {"taken"}:
        return None
    rules = plan.get("rules")
    if not isinstance(rules, list) or len(rules) != 1:
        return None
    rule = rules[0]

    # V1 carries exactly one dose amount per regimen, in regimens.dose_quantity
    # /dose_unit. V2's whole point is that the prescribed amount and the amount
    # drawn from stock are separate ("10 mg" administered, "2 tablet"
    # consumed), and nothing in V1 can hold that second number. The upgrade
    # only ever writes the two equal, so a migrated regimen round-trips; a
    # regimen created afterwards can diverge, and writing it back to a single
    # V1 pair silently drops whichever half V1 cannot keep -- here, the
    # inventory amount, so the rolled-back server consumes the prescribed
    # figure from stock instead. A plan with several variants, or whose rule
    # points at a variant other than the one the V1 columns were written from,
    # is unrepresentable for the same reason.
    variants = plan.get("dose_variants")
    if not isinstance(variants, list) or len(variants) != 1:
        return None
    variant = variants[0]
    if not isinstance(variant, dict):
        return None
    if str(rule.get("dose_variant_id")) != str(variant.get("variant_id")):
        return None
    if str(variant.get("prescribed_unit")) != str(variant.get("inventory_unit")):
        return None
    prescribed = _exact_amount(variant.get("prescribed_quantity"))
    consumed = _exact_amount(variant.get("inventory_quantity"))
    if prescribed is None or consumed is None or prescribed != consumed:
        return None

    kind = rule.get("kind")
    if kind == "calendar":
        recurrence = rule.get("recurrence") or {}
        # A V1 fixed rule repeats every day, or every week on its weekdays.
        # It has nowhere to record a stride, so a recurrence interval above 1
        # has no V1 form at all: converting it anyway would quietly turn
        # every-other-day dosing into daily, or biweekly into weekly, and the
        # downgrade would report success. Anything that is not exactly the
        # integer 1 (including a value we cannot recognise) is treated as
        # having no V1 form so the caller refuses rather than guesses.
        interval = recurrence.get("interval", 1)
        if interval is None:
            interval = 1
        if isinstance(interval, bool) or interval != 1:
            return None
        if (
            recurrence.get("kind") not in {"daily", "weekly"}
            or rule.get("included_dates")
            or rule.get("excluded_dates")
            or rule.get("active_from") is not None
            or rule.get("active_until") is not None
        ):
            return None
        # CalendarRecurrence.includes() refuses any date before anchor_date, so
        # an anchor later than the regimen's start is a real lower bound: V2
        # emits nothing in between. A V1 "fixed" rule has nowhere to record
        # one and starts emitting at the regimen's start_at, so downgrading
        # such a regimen silently invents doses across that gap. The upgrade
        # anchors on the regimen's own start, so migrated regimens round-trip.
        anchor = recurrence.get("anchor_date")
        if anchor is not None:
            if start_local_date is None:
                return None
            try:
                anchored_on = date.fromisoformat(str(anchor))
            except ValueError:
                return None
            if anchored_on > start_local_date:
                return None

        weekdays = (
            list(range(7))
            if recurrence["kind"] == "daily"
            else list(recurrence.get("weekdays", []))
        )
        return {
            "kind": "fixed",
            "local_times": rule["local_times"],
            "weekdays": weekdays,
            "ambiguous_time_policy": rule.get("ambiguous_time_policy", "earlier"),
        }
    if kind == "elapsed_interval":
        every_hours = Decimal(str(rule["every_minutes"])) / Decimal(60)
        return {
            "kind": "interval",
            "anchor_utc": rule["anchor_utc"],
            "every_hours": str(every_hours),
        }
    if kind == "prn":
        return {
            "kind": "prn",
            "max_doses": rule["max_doses"],
            "rolling_window_hours": rule["rolling_window_hours"],
            "minimum_interval_hours": rule.get("minimum_interval_hours"),
        }
    return None


def _reject_v2_only_schedule_plans() -> None:
    """Refuse to downgrade past a regimen whose schedule has no V1 form.

    A regimen created or edited after the upgrade can use a genuinely
    V2-only shape -- multiple rules, a relative rule, included/excluded
    dates, an active window -- that ``_v1_schedule_from_v2`` cannot
    invert. Leaving its schedule_rule untouched while the rest of the
    downgrade proceeds to drop the V2-only tables and restore the V1
    application schema would let it fall through silently: the old
    application expects a top-level "kind" in schedule_rule, so reads of
    that regimen fail only after the rollback has already completed.
    """

    connection = op.get_bind()
    regimens = sa.table(
        "regimens",
        sa.column("id", sa.Uuid()),
        sa.column("schedule_rule", sa.JSON()),
        sa.column("home_timezone", sa.Text()),
        sa.column("start_at", dosehearth.db.UtcDateTime()),
    )
    incompatible_ids = [
        _uuid(row["id"])
        for row in connection.execute(sa.select(regimens)).mappings()
        if _v1_schedule_from_v2(
            row["schedule_rule"],
            _regimen_local_start_date(row["home_timezone"], row["start_at"]),
        )
        is None
    ]
    if incompatible_ids:
        ids = ", ".join(str(item) for item in sorted(incompatible_ids, key=str))
        raise RuntimeError(
            f"cannot downgrade: regimens {ids} use a schedule or dose shape that has "
            "no V1 form -- multiple rules, a relative rule, included/excluded dates, "
            "an active window, a recurrence interval above 1, a recurrence anchored "
            "later than the regimen's start, more than one dose variant, or a dose "
            "variant whose prescribed amount differs from the amount drawn from "
            "stock; reconcile or delete these regimens before downgrading"
        )


def _downgrade_schedule_documents() -> dict[uuid.UUID, dict[str, object]]:
    connection = op.get_bind()
    regimens = sa.table(
        "regimens",
        sa.column("id", sa.Uuid()),
        sa.column("schedule_rule", sa.JSON()),
        sa.column("home_timezone", sa.Text()),
        sa.column("start_at", dosehearth.db.UtcDateTime()),
    )
    restored: dict[uuid.UUID, dict[str, object]] = {}
    for row in connection.execute(sa.select(regimens)).mappings():
        v1_rule = _v1_schedule_from_v2(
            row["schedule_rule"],
            _regimen_local_start_date(row["home_timezone"], row["start_at"]),
        )
        if v1_rule is None:
            continue
        regimen_id = _uuid(row["id"])
        restored[regimen_id] = v1_rule
        connection.execute(
            regimens.update().where(regimens.c.id == row["id"]).values(schedule_rule=v1_rule)
        )
    return restored


def _downgrade_dose_event_occurrence_ids(v1_schedules: dict[uuid.UUID, dict[str, object]]) -> None:
    """Recompute each migrated dose event's original legacy occurrence_id.

    PRN occurrence identity was never remapped by ``upgrade()``, so those
    rows are skipped. A quarantined row (``upgrade()`` could not match its
    occurrence_id against the regimen's own schedule projection) has no
    ``scheduled_at`` to recompute from at all -- its original, unverified
    client-supplied ID is instead recovered verbatim from its
    ``legacy_unmapped:`` nominal_slot label. A "fixed"-kind, non
    travel-local regimen resolves against exactly one timezone (its own
    home_timezone), so its legacy ID is exactly recoverable from the still-
    present nominal_slot/scheduled_at columns. A travel-local "fixed"
    regimen's occurrences were originally resolved against whichever IANA
    zone was in effect for that dose at record time; that zone is not
    recorded anywhere in the V2 data, so it cannot be safely guessed back --
    this refuses rather than write a plausible-looking but wrong legacy
    occurrence_id.
    """

    connection = op.get_bind()
    dose_events = sa.table(
        "dose_events",
        sa.column("id", sa.Uuid()),
        sa.column("regimen_id", sa.Uuid()),
        sa.column("occurrence_id", sa.Uuid()),
        sa.column("occurrence_kind", sa.String()),
        sa.column("scheduled_at", dosehearth.db.UtcDateTime()),
        sa.column("nominal_slot", sa.String()),
    )
    regimens = sa.table(
        "regimens",
        sa.column("id", sa.Uuid()),
        sa.column("home_timezone", sa.Text()),
        sa.column("timezone_behavior", sa.String()),
    )
    regimen_meta = {
        _uuid(row["id"]): (row["home_timezone"], row["timezone_behavior"])
        for row in connection.execute(sa.select(regimens)).mappings()
    }
    for row in connection.execute(sa.select(dose_events)).mappings():
        regimen_id = _uuid(row["regimen_id"])
        if row["occurrence_kind"] == "prn":
            # upgrade() stores PRN identities scoped to the regimen because
            # the raw V1 ID was only ever unique within one. Restore that raw
            # ID from the label, the way quarantined scheduled rows are
            # restored. A PRN dose recorded after the upgrade already carries
            # its own raw ID and its label simply repeats it, so this is a
            # no-op there. The V2-only uniqueness constraint has already been
            # dropped by the caller, so two regimens restoring the same raw
            # ID -- a valid V1 state -- is accepted.
            legacy_prn_id = _legacy_prn_id(row["nominal_slot"])
            if legacy_prn_id is not None and legacy_prn_id != _uuid(row["occurrence_id"]):
                connection.execute(
                    dose_events.update()
                    .where(dose_events.c.id == row["id"])
                    .values(occurrence_id=legacy_prn_id)
                )
            continue
        v1_rule = v1_schedules.get(regimen_id)
        if v1_rule is None:
            continue
        nominal_slot = str(row["nominal_slot"])
        if nominal_slot.startswith("legacy_unmapped:"):
            # Quarantined on upgrade: scheduled_at is intentionally null
            # (upgrade() never resolved it against the regimen's own
            # projection), so there is nothing to recompute from. Restore
            # the original, unverified client-supplied ID verbatim from the
            # label instead of the regimen-scoped ID upgrade() substituted
            # for it.
            connection.execute(
                dose_events.update()
                .where(dose_events.c.id == row["id"])
                .values(
                    occurrence_id=uuid.UUID(nominal_slot.removeprefix("legacy_unmapped:"))
                )
            )
            continue
        scheduled_at = _aware_datetime(row["scheduled_at"])
        if v1_rule["kind"] == "interval":
            index = int(str(row["nominal_slot"]).removeprefix("interval:"))
            legacy_id = _legacy_interval_id(regimen_id, index, scheduled_at)
        else:
            home_timezone, timezone_behavior = regimen_meta[regimen_id]
            if timezone_behavior == "travel_local":
                raise RuntimeError(
                    f"cannot downgrade dose event {row['id']}: the travel timezone "
                    "originally resolved for this fixed, travel-local occurrence is "
                    "not recoverable from the migrated data; reconcile or delete "
                    "this dose event before downgrading"
                )
            nominal = datetime.fromisoformat(str(row["nominal_slot"]))
            legacy_id = _legacy_fixed_id(regimen_id, nominal, home_timezone, scheduled_at)
        connection.execute(
            dose_events.update().where(dose_events.c.id == row["id"]).values(occurrence_id=legacy_id)
        )


_V1_INCOMPATIBLE_ACTIONS = ("held", "vomited", "other")


def _reject_v2_only_dose_actions() -> None:
    """Refuse to downgrade past a dose event recorded with a V2-only action.

    "held", "vomited", and "other" have no V1 equivalent -- there is no
    honest translation into the old ('taken', 'skipped', 'refused',
    'missed') vocabulary that would not misrepresent what was actually
    recorded (e.g. "vomited" is not "refused"). Recreating the old check
    constraint below without first ruling these out would let a native SQL
    constraint-violation error abort the downgrade with no indication of
    which rows are the problem; this raises a clear, actionable error
    instead, matching the travel-local occurrence_id refusal above.
    """

    connection = op.get_bind()
    dose_events = sa.table(
        "dose_events",
        sa.column("id", sa.Uuid()),
        sa.column("action", sa.String()),
    )
    incompatible_ids = list(
        connection.scalars(
            sa.select(dose_events.c.id).where(dose_events.c.action.in_(_V1_INCOMPATIBLE_ACTIONS))
        )
    )
    if incompatible_ids:
        ids = ", ".join(str(item) for item in sorted(incompatible_ids, key=str))
        raise RuntimeError(
            "cannot downgrade: dose events "
            f"{ids} were recorded with an action ({', '.join(_V1_INCOMPATIBLE_ACTIONS)}) "
            "that does not exist in the V1 schema; reconcile or delete these dose "
            "events before downgrading"
        )


def _reject_revised_prn_history() -> None:
    events = sa.table(
        "dose_events", sa.column("regimen_id", sa.Uuid()),
        sa.column("occurrence_kind", sa.String()), sa.column("revision", sa.Integer()),
    )
    revised = op.get_bind().scalar(
        sa.select(events.c.regimen_id).where(
            events.c.occurrence_kind == "prn", events.c.revision > 1
        ).limit(1)
    )
    if revised is not None:
        raise RuntimeError(
            "cannot downgrade: revised PRN history requires occurrence_states; "
            "V1 would count superseded administrations toward PRN limits"
        )


_UNRESOLVED_INVENTORY_STATUSES = (
    "needs_stock_reconciliation",
    "conversion_error",
    "compensation_error",
)


def _reject_unresolved_inventory_attention() -> None:
    """Refuse to roll back while a dose's stock count is known to be wrong.

    ``needs_stock_reconciliation``, ``conversion_error``, and
    ``compensation_error`` are not bookkeeping detail: each one records that
    this build could not make the ledger agree with the dose that was logged,
    so the physical count and the stored count differ by an amount only a
    human can settle. The ``occurrence_states`` row is the whole of that
    warning -- it is what ``GET /api/v1/doses/attention`` lists and what the
    manager's dashboard queue is built from.

    The downgrade below drops that table and every event's
    ``inventory_status`` column. V1 has neither, and no V1 surface reports a
    suspect count, so rolling back would not fix the stock discrepancy; it
    would only delete the one place the discrepancy was still visible, and the
    installation would go on dispensing against a number nobody knows is
    wrong. Refusing here, while POST
    /api/v1/doses/attention/{occurrence_id}/mark-reconciled can still clear
    each item, keeps the decision with the operator instead of making it
    silently on their behalf.
    """

    connection = op.get_bind()
    states = sa.table(
        "occurrence_states",
        sa.column("household_id", sa.Uuid()),
        sa.column("occurrence_id", sa.Uuid()),
        sa.column("inventory_status", sa.String()),
    )
    outstanding = list(
        connection.execute(
            sa.select(
                states.c.household_id,
                states.c.occurrence_id,
                states.c.inventory_status,
            )
            .where(states.c.inventory_status.in_(_UNRESOLVED_INVENTORY_STATUSES))
            .order_by(states.c.household_id, states.c.occurrence_id)
        ).mappings()
    )
    if not outstanding:
        return
    # A household that has gone unattended can accumulate a lot of these, and
    # an error naming every one of them is unreadable in a container log.
    shown = outstanding[:10]
    detail = ", ".join(
        f"{row['occurrence_id']} ({row['inventory_status']})" for row in shown
    )
    if len(outstanding) > len(shown):
        detail += f", and {len(outstanding) - len(shown)} more"
    raise RuntimeError(
        f"cannot downgrade: {len(outstanding)} dose occurrence(s) still have an "
        f"unresolved inventory state -- {detail}. Dropping occurrence_states "
        "would erase the only record that these stock counts are suspect. "
        "Correct the stock and clear each one with POST "
        "/api/v1/doses/attention/{occurrence_id}/mark-reconciled while still "
        "running this build, then downgrade"
    )


def _reject_unresolvable_household_timezones() -> None:
    """Refuse to roll back past the only route that can repair a bad timezone.

    An installation configured before the setup endpoint validated the value
    can hold a ``default_timezone`` this build cannot resolve. On V2 that is
    survivable: inventory forecasting returns a deterministic 409 naming the
    value, and a manager repairs it through PUT /api/v1/household/timezone.

    The V1 build has neither. Its forecast path calls ZoneInfo() on the stored
    value with no handling and returns a 500, and no endpoint exists to change
    it -- so a rollback would strand the installation with a broken forecast
    and no supported way out short of editing the database by hand. Refusing
    here, while the repair route still exists, is the only point at which the
    operator can still act.
    """

    connection = op.get_bind()
    households = sa.table(
        "households",
        sa.column("id", sa.Uuid()),
        sa.column("name", sa.String()),
        sa.column("default_timezone", sa.String()),
    )
    for row in connection.execute(sa.select(households)).mappings():
        value = row["default_timezone"]
        try:
            ZoneInfo(str(value))
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise RuntimeError(
                f"cannot downgrade household {row['id']}: its stored timezone "
                f"{value!r} is not a known IANA timezone, and the V1 build has no "
                "way to repair it -- set a valid household timezone with "
                "PUT /api/v1/household/timezone while still running this build, "
                "then downgrade"
            ) from error


def downgrade() -> None:
    _reject_unresolvable_household_timezones()
    _reject_unresolved_inventory_attention()
    _reject_revised_prn_history()
    _reject_v2_only_dose_actions()
    # Reverse the schedule_rule rewrite and dose-event occurrence remapping
    # this migration's upgrade() performed, before the V2-only columns and
    # tables they depend on are dropped below. The previous (V1)
    # application expects a top-level "kind" in schedule_rule and
    # generates occurrence identities from it directly, so leaving the
    # V2-rewritten values in place would break schedule parsing and orphan
    # existing dose history after rollback. A regimen created after the
    # upgrade using genuinely V2-only shape has no V1 form at all, so that
    # is refused outright rather than silently left in an unreadable state.
    _reject_v2_only_schedule_plans()
    v1_schedules = _downgrade_schedule_documents()
    # A quarantined row's original raw occurrence_id is restored verbatim
    # from nominal_slot, but that raw ID was only ever unique within its own
    # V1 regimen -- two different regimens legitimately reusing it (both
    # now revision 1 under their own restored ID) is a valid V1 state that
    # V2's (household_id, occurrence_id, revision) constraint forbids. Drop
    # that V2-only constraint before writing V1-shaped identities back, not
    # after.
    with op.batch_alter_table("dose_events") as batch_op:
        batch_op.drop_constraint("dose_events_occurrence_revision_key", type_="unique")
    _downgrade_dose_event_occurrence_ids(v1_schedules)
    _reject_v2_only_dose_actions()

    with op.batch_alter_table("inventory_transactions") as batch_op:
        batch_op.drop_constraint("inventory_transactions_reverses_fkey", type_="foreignkey")
        batch_op.drop_column("reverses_transaction_id")

    op.drop_index("occurrence_states_household_attention_idx", table_name="occurrence_states")
    op.drop_table("occurrence_states")
    with op.batch_alter_table("dose_events") as batch_op:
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
