from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from math import ceil
from uuid import UUID, uuid5
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

OCCURRENCE_NAMESPACE = UUID("956d9a52-f891-5f89-9cb8-e4fbb3a35f3d")


class TimezoneBehavior(StrEnum):
    HOME = "home"
    TRAVEL_LOCAL = "travel_local"
    ELAPSED = "elapsed"


class AmbiguousTimePolicy(StrEnum):
    EARLIER = "earlier"
    LATER = "later"


class CalendarRecurrenceKind(StrEnum):
    DAILY = "daily"
    WEEKLY = "weekly"
    SPECIFIC_DATES = "specific_dates"
    CYCLE = "cycle"


@dataclass(frozen=True, slots=True)
class CalendarRecurrence:
    """A recurrence expressed in calendar dates, never elapsed hours."""

    kind: CalendarRecurrenceKind
    anchor_date: date | None = None
    interval: int = 1
    weekdays: frozenset[int] = frozenset()
    specific_dates: frozenset[date] = frozenset()
    on_days: int | None = None
    off_days: int | None = None

    def __post_init__(self) -> None:
        if self.interval <= 0:
            raise ValueError("calendar recurrence interval must be positive")
        if any(day < 0 or day > 6 for day in self.weekdays):
            raise ValueError("weekdays must contain values from 0 to 6")
        if self.kind is CalendarRecurrenceKind.DAILY and self.anchor_date is None:
            raise ValueError("daily recurrence requires anchor_date")
        if self.kind is CalendarRecurrenceKind.WEEKLY:
            if self.anchor_date is None:
                raise ValueError("weekly recurrence requires anchor_date")
            if not self.weekdays:
                raise ValueError("weekly recurrence requires at least one weekday")
        if self.kind is CalendarRecurrenceKind.SPECIFIC_DATES and not self.specific_dates:
            raise ValueError("specific-date recurrence requires at least one date")
        if self.kind is CalendarRecurrenceKind.CYCLE:
            if self.anchor_date is None:
                raise ValueError("cycle recurrence requires anchor_date")
            if self.on_days is None or self.on_days <= 0:
                raise ValueError("cycle recurrence requires positive on_days")
            if self.off_days is None or self.off_days <= 0:
                raise ValueError("cycle recurrence requires positive off_days")

    def includes(self, candidate: date) -> bool:
        if self.kind is CalendarRecurrenceKind.SPECIFIC_DATES:
            return candidate in self.specific_dates

        assert self.anchor_date is not None
        delta_days = (candidate - self.anchor_date).days
        if delta_days < 0:
            return False
        if self.kind is CalendarRecurrenceKind.DAILY:
            return delta_days % self.interval == 0
        if self.kind is CalendarRecurrenceKind.WEEKLY:
            return candidate.weekday() in self.weekdays and (delta_days // 7) % self.interval == 0

        assert self.on_days is not None and self.off_days is not None
        cycle_length = self.on_days + self.off_days
        return delta_days % cycle_length < self.on_days


@dataclass(frozen=True, slots=True)
class CalendarLocalRule:
    rule_id: UUID
    local_times: tuple[time, ...]
    recurrence: CalendarRecurrence
    home_timezone: str
    timezone_behavior: TimezoneBehavior = TimezoneBehavior.HOME
    included_dates: frozenset[date] = frozenset()
    excluded_dates: frozenset[date] = frozenset()
    active_from: date | None = None
    active_until: date | None = None
    ambiguous_time_policy: AmbiguousTimePolicy = AmbiguousTimePolicy.EARLIER
    dose_variant: str = "default"

    def __post_init__(self) -> None:
        if not self.local_times:
            raise ValueError("at least one local time is required")
        if any(moment.tzinfo is not None for moment in self.local_times):
            raise ValueError("local times must not include tzinfo")
        if self.timezone_behavior is TimezoneBehavior.ELAPSED:
            raise ValueError("calendar rules cannot use elapsed behavior")
        if self.active_from and self.active_until and self.active_until < self.active_from:
            raise ValueError("active_until cannot be before active_from")
        if self.included_dates & self.excluded_dates:
            raise ValueError("a date cannot be both included and excluded")

    def includes(self, candidate: date) -> bool:
        if self.active_from is not None and candidate < self.active_from:
            return False
        if self.active_until is not None and candidate > self.active_until:
            return False
        if candidate in self.excluded_dates:
            return False
        return candidate in self.included_dates or self.recurrence.includes(candidate)


@dataclass(frozen=True, slots=True)
class RoutineAnchor:
    anchor_id: UUID
    label: str
    default_local_time: time
    overrides: tuple[tuple[date, time | None], ...] = ()
    actual_events: tuple[datetime, ...] = ()

    def __post_init__(self) -> None:
        if not self.label.strip():
            raise ValueError("routine anchor label cannot be empty")
        if self.default_local_time.tzinfo is not None:
            raise ValueError("routine anchor time must not include tzinfo")
        dates = [item[0] for item in self.overrides]
        if len(dates) != len(set(dates)):
            raise ValueError("routine anchor overrides must have unique dates")
        if any(value is not None and value.tzinfo is not None for _, value in self.overrides):
            raise ValueError("routine anchor override times must not include tzinfo")
        for event in self.actual_events:
            _require_aware(event, "routine anchor actual event")

    def time_on(
        self,
        candidate: date,
        zone: ZoneInfo | None = None,
        *,
        now: datetime | None = None,
    ) -> time | None:
        # An actual event only retimes a day that has not concluded yet
        # relative to `now`: a still-open day may legitimately want its
        # not-yet-fired occurrence to follow the routine as it actually
        # unfolds, but once a day is in the past, letting a late or
        # backfilled event rewrite it would retroactively move an
        # occurrence whose planned instant the household already acted on
        # (via a resolved dose or a prior schedule read), while its
        # identity -- anchored to `anchor_id` + `candidate` -- stays the
        # same. Requiring both `zone` and `now` keeps that check exact:
        # without an explicit "as of" instant there's no in-the-past to
        # compare against, so the safe planned/override value is used.
        if zone is not None and now is not None and candidate >= now.astimezone(zone).date():
            actual = sorted(
                event.astimezone(zone)
                for event in self.actual_events
                if event.astimezone(zone).date() == candidate
            )
            if actual:
                return actual[0].time().replace(tzinfo=None)
        return dict(self.overrides).get(candidate, self.default_local_time)


@dataclass(frozen=True, slots=True)
class RelativeLocalRule:
    rule_id: UUID
    anchor_id: UUID
    offset: timedelta
    recurrence: CalendarRecurrence
    home_timezone: str
    timezone_behavior: TimezoneBehavior = TimezoneBehavior.HOME
    included_dates: frozenset[date] = frozenset()
    excluded_dates: frozenset[date] = frozenset()
    active_from: date | None = None
    active_until: date | None = None
    ambiguous_time_policy: AmbiguousTimePolicy = AmbiguousTimePolicy.EARLIER
    dose_variant: str = "default"

    def __post_init__(self) -> None:
        if self.timezone_behavior is TimezoneBehavior.ELAPSED:
            raise ValueError("relative rules cannot use elapsed behavior")
        if self.active_from and self.active_until and self.active_until < self.active_from:
            raise ValueError("active_until cannot be before active_from")
        if self.included_dates & self.excluded_dates:
            raise ValueError("a date cannot be both included and excluded")

    def includes(self, candidate: date) -> bool:
        if self.active_from is not None and candidate < self.active_from:
            return False
        if self.active_until is not None and candidate > self.active_until:
            return False
        if candidate in self.excluded_dates:
            return False
        return candidate in self.included_dates or self.recurrence.includes(candidate)


@dataclass(frozen=True, slots=True)
class FixedLocalRule:
    rule_id: UUID
    local_times: tuple[time, ...]
    home_timezone: str
    timezone_behavior: TimezoneBehavior = TimezoneBehavior.HOME
    weekdays: frozenset[int] = frozenset(range(7))
    ambiguous_time_policy: AmbiguousTimePolicy = AmbiguousTimePolicy.EARLIER
    dose_variant: str = "default"

    def __post_init__(self) -> None:
        if not self.local_times:
            raise ValueError("at least one local time is required")
        if any(moment.tzinfo is not None for moment in self.local_times):
            raise ValueError("local times must not include tzinfo")
        if not self.weekdays or any(day < 0 or day > 6 for day in self.weekdays):
            raise ValueError("weekdays must contain ISO-compatible values from 0 to 6")
        if self.timezone_behavior is TimezoneBehavior.ELAPSED:
            raise ValueError("fixed local rules cannot use elapsed behavior")


@dataclass(frozen=True, slots=True)
class IntervalRule:
    rule_id: UUID
    anchor_utc: datetime
    every: timedelta
    dose_variant: str = "default"

    def __post_init__(self) -> None:
        _require_aware(self.anchor_utc, "anchor_utc")
        if self.every <= timedelta(0):
            raise ValueError("interval must be positive")


@dataclass(frozen=True, slots=True)
class Occurrence:
    occurrence_id: UUID
    rule_id: UUID
    scheduled_at: datetime
    nominal_local: datetime | None
    timezone: str | None
    dose_variant: str
    nominal_slot: str | None = None


@dataclass(frozen=True, slots=True)
class PrnPolicy:
    max_doses: int
    rolling_window: timedelta
    minimum_interval: timedelta | None = None

    def __post_init__(self) -> None:
        if self.max_doses <= 0:
            raise ValueError("max_doses must be positive")
        if self.rolling_window <= timedelta(0):
            raise ValueError("rolling_window must be positive")
        if self.minimum_interval is not None and self.minimum_interval < timedelta(0):
            raise ValueError("minimum_interval cannot be negative")


@dataclass(frozen=True, slots=True)
class PrnDecision:
    permitted: bool
    next_permitted_at: datetime | None
    reason: str | None


def generate_fixed_occurrences(
    regimen_version_id: UUID,
    rule: FixedLocalRule,
    window_start: datetime,
    window_end: datetime,
    *,
    travel_timezone: str | None = None,
) -> list[Occurrence]:
    """Generate fixed-time occurrences in the half-open UTC interval [start, end)."""

    start_utc, end_utc = _validated_window(window_start, window_end)
    zone_name = _effective_zone(rule, travel_timezone)
    zone = _zone(zone_name)

    first_date = start_utc.astimezone(zone).date() - timedelta(days=1)
    final_date = end_utc.astimezone(zone).date() + timedelta(days=1)
    occurrences: list[Occurrence] = []

    current = first_date
    while current <= final_date:
        if current.weekday() in rule.weekdays:
            for local_time in sorted(rule.local_times):
                nominal = datetime.combine(current, local_time)
                aware = _resolve_local_time(nominal, zone, rule.ambiguous_time_policy)
                scheduled_utc = aware.astimezone(UTC)
                if start_utc <= scheduled_utc < end_utc:
                    occurrences.append(
                        Occurrence(
                            occurrence_id=_fixed_occurrence_id(
                                regimen_version_id,
                                rule,
                                nominal,
                            ),
                            rule_id=rule.rule_id,
                            scheduled_at=scheduled_utc,
                            nominal_local=nominal,
                            timezone=zone_name,
                            dose_variant=rule.dose_variant,
                            nominal_slot=nominal.isoformat(),
                        )
                    )
        current += timedelta(days=1)

    return sorted(occurrences, key=lambda occurrence: occurrence.scheduled_at)


def generate_calendar_occurrences(
    regimen_version_id: UUID,
    rule: CalendarLocalRule,
    window_start: datetime,
    window_end: datetime,
    *,
    travel_timezone: str | None = None,
) -> list[Occurrence]:
    """Generate recurrences tied to logical local calendar slots."""

    start_utc, end_utc = _validated_window(window_start, window_end)
    zone_name = _effective_zone(rule, travel_timezone)
    zone = _zone(zone_name)
    first_date = start_utc.astimezone(zone).date() - timedelta(days=1)
    final_date = end_utc.astimezone(zone).date() + timedelta(days=1)
    occurrences: list[Occurrence] = []

    for candidate in iter_dates(first_date, final_date):
        if not rule.includes(candidate):
            continue
        for local_time in sorted(rule.local_times):
            nominal = datetime.combine(candidate, local_time)
            aware = _resolve_local_time(nominal, zone, rule.ambiguous_time_policy)
            scheduled_utc = aware.astimezone(UTC)
            if start_utc <= scheduled_utc < end_utc:
                slot = nominal.isoformat()
                occurrences.append(
                    Occurrence(
                        occurrence_id=_calendar_occurrence_id(
                            regimen_version_id,
                            rule.rule_id,
                            slot,
                            rule.dose_variant,
                        ),
                        rule_id=rule.rule_id,
                        scheduled_at=scheduled_utc,
                        nominal_local=nominal,
                        timezone=zone_name,
                        dose_variant=rule.dose_variant,
                        nominal_slot=slot,
                    )
                )
    return sorted(occurrences, key=lambda occurrence: occurrence.scheduled_at)


def generate_relative_occurrences(
    regimen_version_id: UUID,
    rule: RelativeLocalRule,
    anchor: RoutineAnchor,
    window_start: datetime,
    window_end: datetime,
    *,
    travel_timezone: str | None = None,
    now: datetime | None = None,
) -> list[Occurrence]:
    """Generate occurrences relative to a planned routine anchor.

    The anchor date, not the shifted UTC instant, is the logical slot. This is
    important for a reminder such as "30 minutes before dinner": moving the
    planned dinner time changes delivery metadata without turning it into a
    different prescribed occurrence.

    ``now`` bounds how far an actual routine event (see
    ``RoutineAnchor.time_on``) may retime an occurrence: only a day that
    has not concluded relative to ``now`` is eligible. Callers generating
    a live or about-to-be-persisted view should pass their own notion of
    "now" (or the instant the result will be attributed to); omitting it
    disables actual-event retiming rather than risk it silently.
    """

    if anchor.anchor_id != rule.anchor_id:
        raise ValueError("relative rule references a different routine anchor")
    start_utc, end_utc = _validated_window(window_start, window_end)
    zone_name = _effective_zone(rule, travel_timezone)
    zone = _zone(zone_name)
    first_date = start_utc.astimezone(zone).date() - timedelta(days=2)
    final_date = end_utc.astimezone(zone).date() + timedelta(days=2)
    occurrences: list[Occurrence] = []

    for anchor_date in iter_dates(first_date, final_date):
        if not rule.includes(anchor_date):
            continue
        anchor_time = anchor.time_on(anchor_date, zone, now=now)
        if anchor_time is None:
            continue
        if now is not None:
            # time_on()'s own in-the-past guard only compares calendar
            # dates, which this rule's offset can defeat: an anchor planned
            # for 08:00 with a -30min offset is already due at 07:30, so a
            # same-day actual event recorded later (e.g. breakfast logged
            # at 10:00) must not retime that already-due occurrence out
            # from under a household that may have already acted on it.
            # Freeze to the planned (override/default, non-actual) time
            # whenever ITS OWN offset-adjusted instant has already passed,
            # regardless of what a later actual event on the same day says.
            planned_time = anchor.time_on(anchor_date)
            if planned_time is not None:
                planned_nominal = datetime.combine(anchor_date, planned_time) + rule.offset
                planned_aware = _resolve_local_time(
                    planned_nominal, zone, rule.ambiguous_time_policy
                )
                if planned_aware.astimezone(UTC) <= now:
                    anchor_time = planned_time
        nominal = datetime.combine(anchor_date, anchor_time) + rule.offset
        aware = _resolve_local_time(nominal, zone, rule.ambiguous_time_policy)
        scheduled_utc = aware.astimezone(UTC)
        if start_utc <= scheduled_utc < end_utc:
            slot = f"{anchor.anchor_id}:{anchor_date.isoformat()}"
            occurrences.append(
                Occurrence(
                    occurrence_id=_calendar_occurrence_id(
                        regimen_version_id,
                        rule.rule_id,
                        slot,
                        rule.dose_variant,
                    ),
                    rule_id=rule.rule_id,
                    scheduled_at=scheduled_utc,
                    nominal_local=nominal,
                    timezone=zone_name,
                    dose_variant=rule.dose_variant,
                    nominal_slot=slot,
                )
            )
    return sorted(occurrences, key=lambda occurrence: occurrence.scheduled_at)


def generate_interval_occurrences(
    regimen_version_id: UUID,
    rule: IntervalRule,
    window_start: datetime,
    window_end: datetime,
) -> list[Occurrence]:
    """Generate elapsed-time occurrences anchored to an absolute instant."""

    start_utc, end_utc = _validated_window(window_start, window_end)
    anchor = rule.anchor_utc.astimezone(UTC)
    interval_microseconds = _timedelta_microseconds(rule.every)
    offset_microseconds = _timedelta_microseconds(start_utc - anchor)
    first_index = max(0, ceil(offset_microseconds / interval_microseconds))

    occurrences: list[Occurrence] = []
    index = first_index
    while True:
        scheduled_at = anchor + (rule.every * index)
        if scheduled_at >= end_utc:
            break
        if scheduled_at >= start_utc:
            key = f"{regimen_version_id}:{rule.rule_id}:interval:{index}:{rule.dose_variant}"
            occurrences.append(
                Occurrence(
                    occurrence_id=uuid5(OCCURRENCE_NAMESPACE, key),
                    rule_id=rule.rule_id,
                    scheduled_at=scheduled_at,
                    nominal_local=None,
                    timezone=None,
                    dose_variant=rule.dose_variant,
                    nominal_slot=f"interval:{index}",
                )
            )
        index += 1

    return occurrences


def evaluate_prn_policy(
    policy: PrnPolicy,
    confirmed_doses: Iterable[datetime],
    requested_at: datetime,
) -> PrnDecision:
    """Enforce clinician-entered PRN limits without making a clinical recommendation.

    Checked against confirmed doses on both sides of ``requested_at``, not
    only those recorded before it: an offline sync or a correction can
    insert a dose earlier than doses that are already confirmed, and that
    backdated insertion must not be allowed to violate the interval or
    rolling-window limits against doses that already exist after it.
    """

    _require_aware(requested_at, "requested_at")
    requested_utc = requested_at.astimezone(UTC)
    doses = sorted(dose.astimezone(UTC) for dose in confirmed_doses if _is_aware(dose))
    prior = [dose for dose in doses if dose <= requested_utc]
    later = [dose for dose in doses if dose > requested_utc]

    candidates: list[tuple[datetime, str]] = []
    if policy.minimum_interval:
        if prior:
            interval_ready = prior[-1] + policy.minimum_interval
            if requested_utc < interval_ready:
                candidates.append((interval_ready, "minimum_interval"))
        if later and later[0] - requested_utc < policy.minimum_interval:
            # A confirmed dose already exists too soon after the requested
            # time. There is no future instant at which this exact
            # (possibly backdated) request becomes valid, so no meaningful
            # next_permitted_at exists for this branch.
            candidates.append((later[0], "minimum_interval"))

    def _window_exceeded(window_end: datetime) -> bool:
        window_start = window_end - policy.rolling_window
        count = sum(1 for dose in doses if window_start < dose <= window_end)
        return count + 1 > policy.max_doses

    if _window_exceeded(requested_utc):
        window_start = requested_utc - policy.rolling_window
        in_window = [dose for dose in prior if dose > window_start]
        limit_ready = in_window[-policy.max_doses] + policy.rolling_window
        candidates.append((limit_ready, "rolling_limit"))
    elif violated_later := next(
        (
            dose
            for dose in later
            if dose - requested_utc < policy.rolling_window and _window_exceeded(dose)
        ),
        None,
    ):
        # Inserting requested_utc would overflow a rolling window that ends
        # at an already-confirmed later dose. No amount of shifting this
        # request forward changes that dose's own history, so the reported
        # instant is that dose's own timestamp rather than a genuine
        # next_permitted_at.
        candidates.append((violated_later, "rolling_limit"))

    if not candidates:
        return PrnDecision(permitted=True, next_permitted_at=None, reason=None)

    next_at, reason = max(candidates, key=lambda candidate: candidate[0])
    return PrnDecision(permitted=False, next_permitted_at=next_at, reason=reason)


def _effective_zone(
    rule: FixedLocalRule | CalendarLocalRule | RelativeLocalRule,
    travel_timezone: str | None,
) -> str:
    if rule.timezone_behavior is TimezoneBehavior.TRAVEL_LOCAL:
        if not travel_timezone:
            raise ValueError("travel_timezone is required for travel_local behavior")
        return travel_timezone
    return rule.home_timezone


def _resolve_local_time(
    nominal: datetime,
    zone: ZoneInfo,
    ambiguous_policy: AmbiguousTimePolicy,
) -> datetime:
    candidates = _valid_local_candidates(nominal, zone)
    if not candidates:
        # Move a nonexistent wall time forward to the first valid local minute.
        shifted = nominal
        for _ in range(180):
            shifted += timedelta(minutes=1)
            candidates = _valid_local_candidates(shifted, zone)
            if candidates:
                break
        else:
            raise ValueError(f"could not resolve local time {nominal!s} in {zone.key}")

    ordered = sorted(candidates, key=lambda candidate: candidate.astimezone(UTC))
    return ordered[0] if ambiguous_policy is AmbiguousTimePolicy.EARLIER else ordered[-1]


def _valid_local_candidates(nominal: datetime, zone: ZoneInfo) -> list[datetime]:
    candidates: dict[datetime, datetime] = {}
    for fold in (0, 1):
        aware = nominal.replace(tzinfo=zone, fold=fold)
        utc_value = aware.astimezone(UTC)
        round_trip = utc_value.astimezone(zone).replace(tzinfo=None)
        if round_trip == nominal:
            candidates[utc_value] = aware
    return list(candidates.values())


def _fixed_occurrence_id(
    regimen_version_id: UUID,
    rule: FixedLocalRule,
    nominal: datetime,
) -> UUID:
    key = f"{regimen_version_id}:{rule.rule_id}:fixed:{nominal.isoformat()}:{rule.dose_variant}"
    return uuid5(OCCURRENCE_NAMESPACE, key)


def _calendar_occurrence_id(
    regimen_version_id: UUID,
    rule_id: UUID,
    nominal_slot: str,
    dose_variant: str,
) -> UUID:
    key = f"{regimen_version_id}:{rule_id}:calendar:{nominal_slot}:{dose_variant}"
    return uuid5(OCCURRENCE_NAMESPACE, key)


def _validated_window(window_start: datetime, window_end: datetime) -> tuple[datetime, datetime]:
    _require_aware(window_start, "window_start")
    _require_aware(window_end, "window_end")
    start_utc = window_start.astimezone(UTC)
    end_utc = window_end.astimezone(UTC)
    if end_utc <= start_utc:
        raise ValueError("window_end must be after window_start")
    return start_utc, end_utc


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError as error:
        raise ValueError(f"unknown IANA timezone: {name}") from error


def _is_aware(value: datetime) -> bool:
    return value.tzinfo is not None and value.utcoffset() is not None


def _require_aware(value: datetime, field_name: str) -> None:
    if not _is_aware(value):
        raise ValueError(f"{field_name} must be timezone-aware")


def _timedelta_microseconds(value: timedelta) -> int:
    return ((value.days * 86_400) + value.seconds) * 1_000_000 + value.microseconds


def iter_dates(start: date, end: date) -> Iterable[date]:
    """Small public helper for schedule conformance fixtures."""

    current = start
    while current <= end:
        yield current
        current += timedelta(days=1)
