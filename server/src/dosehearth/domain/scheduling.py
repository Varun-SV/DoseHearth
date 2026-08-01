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
                                zone_name,
                                scheduled_utc,
                            ),
                            rule_id=rule.rule_id,
                            scheduled_at=scheduled_utc,
                            nominal_local=nominal,
                            timezone=zone_name,
                            dose_variant=rule.dose_variant,
                        )
                    )
        current += timedelta(days=1)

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
            key = (
                f"{regimen_version_id}:{rule.rule_id}:interval:{index}:"
                f"{scheduled_at.isoformat()}:{rule.dose_variant}"
            )
            occurrences.append(
                Occurrence(
                    occurrence_id=uuid5(OCCURRENCE_NAMESPACE, key),
                    rule_id=rule.rule_id,
                    scheduled_at=scheduled_at,
                    nominal_local=None,
                    timezone=None,
                    dose_variant=rule.dose_variant,
                )
            )
        index += 1

    return occurrences


def evaluate_prn_policy(
    policy: PrnPolicy,
    confirmed_doses: Iterable[datetime],
    requested_at: datetime,
) -> PrnDecision:
    """Enforce clinician-entered PRN limits without making a clinical recommendation."""

    _require_aware(requested_at, "requested_at")
    requested_utc = requested_at.astimezone(UTC)
    prior = sorted(
        dose.astimezone(UTC)
        for dose in confirmed_doses
        if _is_aware(dose) and dose.astimezone(UTC) <= requested_utc
    )

    candidates: list[tuple[datetime, str]] = []
    if policy.minimum_interval and prior:
        interval_ready = prior[-1] + policy.minimum_interval
        if requested_utc < interval_ready:
            candidates.append((interval_ready, "minimum_interval"))

    window_start = requested_utc - policy.rolling_window
    in_window = [dose for dose in prior if dose > window_start]
    if len(in_window) >= policy.max_doses:
        limit_ready = in_window[-policy.max_doses] + policy.rolling_window
        candidates.append((limit_ready, "rolling_limit"))

    if not candidates:
        return PrnDecision(permitted=True, next_permitted_at=None, reason=None)

    next_at, reason = max(candidates, key=lambda candidate: candidate[0])
    return PrnDecision(permitted=False, next_permitted_at=next_at, reason=reason)


def _effective_zone(rule: FixedLocalRule, travel_timezone: str | None) -> str:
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
    zone_name: str,
    scheduled_utc: datetime,
) -> UUID:
    key = (
        f"{regimen_version_id}:{rule.rule_id}:fixed:{nominal.isoformat()}:"
        f"{zone_name}:{scheduled_utc.isoformat()}:{rule.dose_variant}"
    )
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
