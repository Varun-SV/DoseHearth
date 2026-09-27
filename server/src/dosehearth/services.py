"""Application services joining stored household data to the domain engine.

The modules under ``dosehearth.domain`` stay pure: they know nothing about
sessions, storage, or HTTP. This layer loads records, hands them to the domain
functions, and persists the results.
"""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from dosehearth.access_models import ProfileAccessGrant
from dosehearth.domain.inventory import (
    ConversionError,
    ConversionGraph,
    InsufficientStockError,
    UnitConversion,
    consume_confirmed_dose,
    forecast_runout,
)
from dosehearth.domain.inventory import StockLot as DomainStockLot
from dosehearth.domain.scheduling import (
    Occurrence,
    PrnDecision,
    evaluate_prn_policy,
    generate_calendar_occurrences,
    generate_interval_occurrences,
    generate_relative_occurrences,
)
from dosehearth.domain.scheduling import RoutineAnchor as DomainRoutineAnchor
from dosehearth.migrations.versions.f6c2d8a9b410_schedule_v2_and_dose_integrity import (
    _legacy_fixed_id,
    _legacy_interval_id,
)
from dosehearth.models import (
    Account,
    AuditEvent,
    AuthSession,
    CaregiverAlert,
    DoseEvent,
    Household,
    InventoryTransaction,
    Medication,
    Membership,
    NotificationDelivery,
    NotificationSettings,
    OccurrenceState,
    Profile,
    PushSubscription,
    Regimen,
    ReminderInteraction,
    ReminderState,
    RoutineAnchor,
    RoutineAnchorOverride,
    RoutineEvent,
    StockLot,
    TravelContext,
)
from dosehearth.schemas import (
    CalendarScheduleRuleV2,
    DoseVariantInput,
    ElapsedScheduleRuleV2,
    PrnScheduleRuleV2,
    RelativeScheduleRuleV2,
    ReminderPolicy,
    SchedulePlanV2,
)

NOT_MEDICAL_ADVICE = "Forecast from recorded inventory and regimen only; it is not medical advice."


class ServiceError(Exception):
    """A domain-level failure that maps to a 4xx response."""

    def __init__(self, message: str, *, status_code: int = 422) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class ScheduledDose:
    occurrence: Occurrence
    regimen: Regimen
    profile: Profile
    medication: Medication
    dose_variant: DoseVariantInput
    status: str
    recorded_action: str | None
    recorded_at: datetime | None
    resolution_revision: int
    inventory_status: str
    reminder_status: str
    reminder_revision: int
    reminder_re_alert_count: int
    reminder_next_alert_at: datetime | None


@dataclass(frozen=True, slots=True)
class RecordedDose:
    event: DoseEvent
    inventory_applied: bool
    duplicate: bool


@dataclass(frozen=True, slots=True)
class RecordedReminderInteraction:
    interaction: ReminderInteraction
    state: ReminderState
    duplicate: bool


@dataclass(frozen=True, slots=True)
class ReminderAdvanceResult:
    scanned_occurrences: int = 0
    alerts_created: int = 0
    alerts_resolved: int = 0
    deliveries_queued: int = 0


@dataclass(frozen=True, slots=True)
class ProposedTravelContext:
    """A travel context a caller is considering but has not persisted.

    Projecting with one lets a preview run the *same* segmentation the
    persisted read runs, instead of approximating it by applying the proposed
    zone uniformly across the window. The two differ wherever segmentation
    matters -- most visibly at an eastward boundary, where a slot falls
    through both segments and only the home-zone fallback keeps it alive.
    """

    timezone: str
    effective_from: datetime
    effective_until: datetime | None


@dataclass(frozen=True, slots=True)
class ResolvedDoseOccurrence:
    occurrence_id: UUID
    kind: str
    rule_id: UUID
    variant: DoseVariantInput
    scheduled_at: datetime | None
    nominal_slot: str | None


def parse_schedule_plan(raw: dict[str, Any]) -> SchedulePlanV2:
    """Parse the persisted, versioned schedule document."""

    try:
        return SchedulePlanV2.model_validate(raw)
    except ValueError as error:
        raise ServiceError("stored regimen has an invalid Schedule Model V2 document") from error


def parse_reminder_policy(raw: dict[str, Any] | None) -> ReminderPolicy:
    try:
        return ReminderPolicy.model_validate(raw or {})
    except ValueError as error:
        raise ServiceError("stored regimen has an invalid reminder policy") from error


def conversion_graph(medication: Medication) -> ConversionGraph:
    return ConversionGraph(
        [
            UnitConversion(
                from_unit=str(item["from_unit"]),
                to_unit=str(item["to_unit"]),
                multiplier=Decimal(str(item["multiplier"])),
            )
            for item in medication.unit_conversions or []
        ]
    )


def occurrences_for_regimen(
    session: Session,
    regimen: Regimen,
    window_start: datetime,
    window_end: datetime,
    *,
    travel_timezone: str | None = None,
    now: datetime | None = None,
    schedule_plan: SchedulePlanV2 | None = None,
    proposed_travel_context: ProposedTravelContext | None = None,
) -> list[Occurrence]:
    """Generate occurrences for one regimen, clamped to its validity period.

    PRN regimens deliberately produce nothing: an as-needed medicine has no
    scheduled instant, and inventing one would create false "missed" doses.

    ``now`` is the caller's own "as of" instant, forwarded to relative-rule
    generation so a routine event logged for an already-concluded day can't
    retime an occurrence the caller is about to display or persist against
    (see ``generate_relative_occurrences``). Callers should pass the same
    instant they attribute the result to.

    ``proposed_travel_context`` projects a travel-local regimen as if that
    context were already persisted alongside the stored ones, so a caller can
    see exactly what saving it would produce.
    """

    plan = schedule_plan or parse_schedule_plan(regimen.schedule_rule)

    effective_start = max(window_start, regimen.start_at)
    effective_end = window_end
    for boundary in (regimen.end_at, regimen.stopped_at):
        if boundary is not None:
            effective_end = min(effective_end, boundary)
    if effective_end <= effective_start:
        return []

    try:
        if regimen.timezone_behavior == "travel_local" and travel_timezone is None:
            # A local slot whose home-zone and travel-zone instants straddle
            # a context boundary must resolve the same way no matter where
            # the caller's window happens to start or end -- otherwise a
            # narrower query can silently "resurrect" a slot as a later,
            # unresolved travel instant after a wider query already settled
            # it on the earlier home instant. Resolve segments against a
            # timeline padded well past the requested window (covering the
            # full range of real UTC offsets), then filter to the requested
            # window only once every candidate has been generated.
            padding = timedelta(days=2)
            by_id: dict[UUID, Occurrence] = {}
            for segment_start, segment_end, timezone in _travel_segments(
                session,
                regimen,
                effective_start - padding,
                effective_end + padding,
                proposed=proposed_travel_context,
            ):
                for occurrence in _generate_plan_occurrences(
                    session,
                    regimen,
                    plan,
                    segment_start,
                    segment_end,
                    travel_timezone=timezone,
                    now=now,
                ):
                    existing = by_id.get(occurrence.occurrence_id)
                    if existing is None or occurrence.scheduled_at < existing.scheduled_at:
                        by_id[occurrence.occurrence_id] = occurrence


            # Travelling east compresses the day, and a slot can fall through
            # every segment. Each segment only keeps occurrences landing
            # inside its own [start, end) window, so when the travel zone is
            # ahead of home, a slot's travel-zone instant can land *before*
            # the context boundary while its home-zone instant lands *after*
            # it: the home segment ends too early to claim it and the travel
            # segment starts too late. Neither claims it, and the dose
            # disappears outright -- no occurrence id, so no reminder, no
            # missed marker, and no way to record it, because
            # _resolve_dose_occurrence regenerates candidates from here too.
            # (Travelling west is the mirror image and produces a duplicate
            # instead, which the earliest-wins merge above already settles.)
            #
            # Fall back to the regimen's home zone for any slot no segment
            # claimed. That is the same baseline this projection already uses
            # wherever no persisted context covers the time, it is
            # deterministic, and it keeps the dose live and reminder-able
            # rather than silently dropping it. Callers that would rather see
            # nothing than a home-zone reading ask for
            # omit_unresolved_travel_local instead. setdefault means this only
            # ever fills genuine gaps: occurrence ids are derived from the
            # nominal local slot, not the instant, so a slot any segment
            # already resolved keeps that resolution untouched.
            for occurrence in _generate_plan_occurrences(
                session,
                regimen,
                plan,
                effective_start - padding,
                effective_end + padding,
                travel_timezone=regimen.home_timezone,
                now=now,
            ):
                by_id.setdefault(occurrence.occurrence_id, occurrence)
            return sorted(
                (
                    occurrence
                    for occurrence in by_id.values()
                    if effective_start <= occurrence.scheduled_at < effective_end
                ),
                key=lambda item: (item.scheduled_at, str(item.rule_id)),
            )
        return _generate_plan_occurrences(
            session,
            regimen,
            plan,
            effective_start,
            effective_end,
            travel_timezone=travel_timezone,
            now=now,
        )
    except ValueError as error:
        raise ServiceError(str(error)) from error


def _generate_plan_occurrences(
    session: Session,
    regimen: Regimen,
    plan: SchedulePlanV2,
    window_start: datetime,
    window_end: datetime,
    *,
    travel_timezone: str | None,
    now: datetime | None = None,
) -> list[Occurrence]:
    occurrences: list[Occurrence] = []
    for rule in plan.rules:
        if isinstance(rule, PrnScheduleRuleV2):
            continue
        if isinstance(rule, CalendarScheduleRuleV2):
            occurrences.extend(
                generate_calendar_occurrences(
                    regimen.id,
                    rule.to_domain(regimen.home_timezone, regimen.timezone_behavior),
                    window_start,
                    window_end,
                    travel_timezone=travel_timezone,
                )
            )
            continue
        if isinstance(rule, RelativeScheduleRuleV2):
            occurrences.extend(
                generate_relative_occurrences(
                    regimen.id,
                    rule.to_domain(regimen.home_timezone, regimen.timezone_behavior),
                    load_routine_anchor(
                        session,
                        regimen.household_id,
                        regimen.profile_id,
                        rule,
                    ),
                    window_start,
                    window_end,
                    travel_timezone=travel_timezone,
                    now=now,
                )
            )
            continue
        assert isinstance(rule, ElapsedScheduleRuleV2)
        occurrences.extend(
            generate_interval_occurrences(
                regimen.id,
                rule.to_domain(),
                window_start,
                window_end,
            )
        )
    return sorted(occurrences, key=lambda item: (item.scheduled_at, str(item.rule_id)))


def _travel_segments(
    session: Session,
    regimen: Regimen,
    window_start: datetime,
    window_end: datetime,
    *,
    proposed: ProposedTravelContext | None = None,
) -> list[tuple[datetime, datetime, str]]:
    stored = list(
        session.scalars(
            select(TravelContext)
            .where(
                TravelContext.household_id == regimen.household_id,
                TravelContext.profile_id == regimen.profile_id,
                TravelContext.effective_from < window_end,
                or_(
                    TravelContext.effective_until.is_(None),
                    TravelContext.effective_until > window_start,
                ),
            )
            .order_by(TravelContext.effective_from)
        )
    )
    contexts: list[TravelContext | ProposedTravelContext] = list(stored)
    if proposed is not None and proposed.effective_from < window_end and (
        proposed.effective_until is None or proposed.effective_until > window_start
    ):
        # Callers only offer a proposal they have already checked for overlap
        # against the stored contexts, so position is decided by start alone.
        contexts.append(proposed)
        contexts.sort(key=lambda item: item.effective_from)
    segments: list[tuple[datetime, datetime, str]] = []
    cursor = window_start
    for context in contexts:
        context_start = max(cursor, context.effective_from)
        if cursor < context_start:
            segments.append((cursor, context_start, regimen.home_timezone))
        context_end = min(window_end, context.effective_until or window_end)
        if context_start < context_end:
            segments.append((context_start, context_end, context.timezone))
            cursor = context_end
        if cursor >= window_end:
            break
    if cursor < window_end:
        segments.append((cursor, window_end, regimen.home_timezone))
    return segments


def load_routine_anchor(
    session: Session,
    household_id: UUID,
    profile_id: UUID,
    rule: RelativeScheduleRuleV2,
) -> DomainRoutineAnchor:
    anchor = session.scalar(
        select(RoutineAnchor).where(
            RoutineAnchor.id == rule.routine_anchor_id,
            RoutineAnchor.household_id == household_id,
            RoutineAnchor.profile_id == profile_id,
        )
    )
    if anchor is None:
        raise ServiceError(
            f"relative schedule references missing routine anchor {rule.routine_anchor_id}"
        )
    overrides = session.scalars(
        select(RoutineAnchorOverride)
        .where(
            RoutineAnchorOverride.household_id == household_id,
            RoutineAnchorOverride.routine_anchor_id == anchor.id,
        )
        .order_by(RoutineAnchorOverride.local_date)
    )
    actual_events = list(session.scalars(
        select(RoutineEvent).where(
            RoutineEvent.household_id == household_id,
            RoutineEvent.profile_id == profile_id,
            RoutineEvent.routine_anchor_id == anchor.id,
        )
    ))
    return DomainRoutineAnchor(
        anchor_id=anchor.id,
        label=anchor.label,
        default_local_time=anchor.default_local_time,
        overrides=tuple((item.local_date, item.local_time) for item in overrides),
        actual_events=tuple(event.occurred_at for event in actual_events),
        actual_event_recorded_at=tuple(event.created_at for event in actual_events),
    )


def build_schedule(
    session: Session,
    household_id: UUID,
    window_start: datetime,
    window_end: datetime,
    *,
    profile_id: UUID | None = None,
    profile_ids: set[UUID] | None = None,
    now: datetime | None = None,
) -> list[ScheduledDose]:
    """Return every scheduled dose in the window with its recorded outcome."""

    moment = now or datetime.now(UTC)
    statement = select(Regimen).where(
        Regimen.household_id == household_id,
        Regimen.start_at < window_end,
        or_(Regimen.end_at.is_(None), Regimen.end_at > window_start),
        or_(Regimen.stopped_at.is_(None), Regimen.stopped_at > window_start),
    )
    if profile_id is not None:
        statement = statement.where(Regimen.profile_id == profile_id)
    if profile_ids is not None:
        if not profile_ids:
            return []
        statement = statement.where(Regimen.profile_id.in_(profile_ids))
    regimens = list(session.scalars(statement))
    if not regimens:
        return []

    events_by_occurrence = _events_by_occurrence(session, household_id, regimens)
    states_by_occurrence = _states_by_occurrence(session, household_id, regimens)
    reminder_states_by_occurrence = _reminder_states_by_occurrence(
        session, household_id, regimens
    )

    scheduled: list[ScheduledDose] = []
    for regimen in regimens:
        plan = parse_schedule_plan(regimen.schedule_rule)
        for occurrence in occurrences_for_regimen(
            session, regimen, window_start, window_end, now=moment
        ):
            event = events_by_occurrence.get(occurrence.occurrence_id)
            state = states_by_occurrence.get(occurrence.occurrence_id)
            reminder_state = reminder_states_by_occurrence.get(occurrence.occurrence_id)
            scheduled.append(
                ScheduledDose(
                    occurrence=occurrence,
                    regimen=regimen,
                    profile=regimen.profile,
                    medication=regimen.medication,
                    dose_variant=plan.variant(occurrence.dose_variant),
                    status=_status_for(
                        occurrence,
                        event,
                        moment,
                        parse_reminder_policy(regimen.reminder_policy),
                    ),
                    recorded_action=event.action if event else None,
                    recorded_at=event.recorded_at if event else None,
                    resolution_revision=event.revision if event else 0,
                    inventory_status=(state.inventory_status if state else "not_required"),
                    reminder_status=(reminder_state.status if reminder_state else "pending"),
                    reminder_revision=(reminder_state.revision if reminder_state else 0),
                    reminder_re_alert_count=(
                        reminder_state.re_alert_count if reminder_state else 0
                    ),
                    reminder_next_alert_at=(
                        reminder_state.next_alert_at if reminder_state else None
                    ),
                )
            )

    scheduled.sort(key=lambda item: (item.occurrence.scheduled_at, item.profile.display_name))
    return scheduled


def _events_by_occurrence(
    session: Session, household_id: UUID, regimens: list[Regimen]
) -> dict[UUID, DoseEvent]:
    events = session.scalars(
        select(DoseEvent)
        .join(OccurrenceState, OccurrenceState.current_event_id == DoseEvent.id)
        .where(
            DoseEvent.household_id == household_id,
            DoseEvent.regimen_id.in_([regimen.id for regimen in regimens]),
        )
    )
    return {event.occurrence_id: event for event in events}


def _states_by_occurrence(
    session: Session, household_id: UUID, regimens: list[Regimen]
) -> dict[UUID, OccurrenceState]:
    states = session.scalars(
        select(OccurrenceState).where(
            OccurrenceState.household_id == household_id,
            OccurrenceState.regimen_id.in_([regimen.id for regimen in regimens]),
        )
    )
    return {state.occurrence_id: state for state in states}


def _reminder_states_by_occurrence(
    session: Session, household_id: UUID, regimens: list[Regimen]
) -> dict[UUID, ReminderState]:
    states = session.scalars(
        select(ReminderState).where(
            ReminderState.household_id == household_id,
            ReminderState.regimen_id.in_([regimen.id for regimen in regimens]),
        )
    )
    return {state.occurrence_id: state for state in states}


def _status_for(
    occurrence: Occurrence,
    event: DoseEvent | None,
    moment: datetime,
    policy: ReminderPolicy,
) -> str:
    if event is not None:
        return event.action
    if occurrence.scheduled_at > moment:
        return "upcoming"
    if moment - occurrence.scheduled_at <= timedelta(minutes=policy.due_grace_minutes):
        return "due"
    return "overdue"


def check_prn(
    session: Session,
    regimen: Regimen,
    requested_at: datetime,
    *,
    rule_id: UUID | None = None,
) -> PrnDecision:
    """Evaluate a PRN regimen's prescriber-entered limits."""

    if requested_at < regimen.start_at or any(
        boundary is not None and requested_at >= boundary
        for boundary in (regimen.end_at, regimen.stopped_at)
    ):
        raise ServiceError("PRN check is outside the regimen effective period")

    rule = _select_prn_rule(parse_schedule_plan(regimen.schedule_rule), rule_id)
    return evaluate_prn_policy(
        rule.to_domain(),
        _effective_taken_times(session, regimen, rule_id=rule.rule_id),
        requested_at,
    )


def _select_prn_rule(
    plan: SchedulePlanV2,
    rule_id: UUID | None,
) -> PrnScheduleRuleV2:
    candidates = [item for item in plan.rules if isinstance(item, PrnScheduleRuleV2)]
    if rule_id is not None:
        candidates = [item for item in candidates if item.rule_id == rule_id]
    if not candidates:
        raise ServiceError("regimen does not contain the requested as-needed (PRN) rule")
    if len(candidates) > 1:
        raise ServiceError("rule_id is required when a regimen contains multiple PRN rules")
    return candidates[0]


def _effective_taken_times(
    session: Session,
    regimen: Regimen,
    *,
    rule_id: UUID,
    excluding_occurrence_id: UUID | None = None,
) -> list[datetime]:
    # PRN limits describe actual administrations, not one display label.
    # A prescription can explicitly make another outcome (for example, "vomited")
    # inventory-consuming; that outcome must count toward its maximum and
    # minimum interval exactly as "taken" does.
    consuming_actions = parse_schedule_plan(regimen.schedule_rule).inventory_consuming_actions
    statement = (
        select(DoseEvent.occurred_at)
        .join(OccurrenceState, OccurrenceState.current_event_id == DoseEvent.id)
        .where(
            OccurrenceState.household_id == regimen.household_id,
            OccurrenceState.regimen_id == regimen.id,
            OccurrenceState.action.in_(consuming_actions),
            DoseEvent.rule_id == rule_id,
        )
    )
    if excluding_occurrence_id is not None:
        statement = statement.where(
            OccurrenceState.occurrence_id != excluding_occurrence_id
        )
    return list(session.scalars(statement))


def _match_legacy_occurrence_id(
    regimen: Regimen, candidates: list[Occurrence], occurrence_id: UUID
) -> Occurrence | None:
    """Resolve a dose action carrying the pre-upgrade V1 occurrence identity.

    A client that queued a dose offline before this household's schedule
    was migrated from V1 to V2 replays it, when it finally reconnects,
    against the identity V1 would have derived -- the migration never
    rewrites it, since the action was never recorded server-side to begin
    with. Recomputing what that legacy identity would be for each of
    today's freshly generated candidates (using the same derivation the
    migration itself uses to recover history, see
    ``f6c2d8a9b410_schedule_v2_and_dose_integrity``) lets a late replay
    still resolve instead of a permanent 422.

    Travel-local regimens are skipped: V1 never persisted which IANA zone
    was actually in effect for a given dose, so there is nothing reliable
    to recompute a fixed-time legacy identity against (the migration
    refuses the same case for the same reason).
    """

    if regimen.timezone_behavior == "travel_local":
        return None
    for occurrence in candidates:
        if occurrence.nominal_local is not None:
            legacy_id = _legacy_fixed_id(
                regimen.id,
                occurrence.nominal_local,
                occurrence.timezone or regimen.home_timezone,
                occurrence.scheduled_at,
            )
        elif occurrence.nominal_slot is not None and occurrence.nominal_slot.startswith(
            "interval:"
        ):
            index = int(occurrence.nominal_slot.removeprefix("interval:"))
            legacy_id = _legacy_interval_id(regimen.id, index, occurrence.scheduled_at)
        else:
            continue
        if legacy_id == occurrence_id:
            return occurrence
    return None


def _resolve_dose_occurrence(
    session: Session,
    regimen: Regimen,
    *,
    occurrence_id: UUID,
    occurrence_kind: str | None,
    rule_id: UUID | None,
    dose_variant_id: UUID | None,
    scheduled_at: datetime | None,
    occurred_at: datetime,
    current_event: DoseEvent | None,
) -> ResolvedDoseOccurrence:
    plan = parse_schedule_plan(regimen.schedule_rule)

    if current_event is not None:
        if current_event.regimen_id != regimen.id:
            raise ServiceError("occurrence belongs to a different regimen", status_code=409)
        return ResolvedDoseOccurrence(
            occurrence_id=current_event.occurrence_id,
            kind=current_event.occurrence_kind,
            rule_id=current_event.rule_id,
            variant=plan.variant(current_event.dose_variant_id),
            scheduled_at=current_event.scheduled_at,
            nominal_slot=current_event.nominal_slot,
        )

    scheduled_rules = [
        item for item in plan.rules if not isinstance(item, PrnScheduleRuleV2)
    ]
    if occurrence_kind == "prn" or (occurrence_kind is None and not scheduled_rules):
        # Scheduled identities are UUIDv5 values derived from a logical slot.
        # A PRN administration has no predetermined slot, so an offline client
        # deliberately creates a fresh UUIDv4. Requiring the UUID version keeps
        # the two identity spaces disjoint.
        if occurrence_id.version != 4:
            raise ServiceError("PRN occurrence_id must be a freshly generated UUIDv4")
        # A V1 PRN occurrence_id was only ever unique within its own regimen,
        # so the schedule-V2 migration stores it under a regimen-scoped
        # identity and keeps the raw ID in nominal_slot. A device that queued
        # this administration offline before the upgrade still replays the raw
        # V1 UUID. Resolving it back to the migrated identity is what stops
        # that replay from opening a second, parallel history for a dose the
        # migration already carried across -- the same remapping the scheduled
        # path does in _legacy_scheduled_occurrence. Scoped to this regimen,
        # so two regimens that reused one raw ID stay independent.
        migrated = session.scalar(
            select(DoseEvent)
            .where(
                DoseEvent.regimen_id == regimen.id,
                DoseEvent.occurrence_kind == "prn",
                DoseEvent.nominal_slot == f"prn:{occurrence_id}",
                DoseEvent.occurrence_id != occurrence_id,
            )
            .order_by(DoseEvent.revision.desc())
            .limit(1)
        )
        if migrated is not None:
            return ResolvedDoseOccurrence(
                occurrence_id=migrated.occurrence_id,
                kind="prn",
                rule_id=migrated.rule_id,
                variant=plan.variant(migrated.dose_variant_id),
                scheduled_at=None,
                nominal_slot=migrated.nominal_slot,
            )
        if occurred_at < regimen.start_at or any(
            boundary is not None and occurred_at >= boundary
            for boundary in (regimen.end_at, regimen.stopped_at)
        ):
            raise ServiceError("PRN administration is outside the regimen effective period")
        prn_rule = _select_prn_rule(plan, rule_id)
        if dose_variant_id is not None and dose_variant_id != prn_rule.dose_variant_id:
            raise ServiceError("dose_variant_id does not match the selected PRN rule")
        return ResolvedDoseOccurrence(
            occurrence_id=occurrence_id,
            kind="prn",
            rule_id=prn_rule.rule_id,
            variant=plan.variant(prn_rule.dose_variant_id),
            scheduled_at=None,
            nominal_slot=f"prn:{occurrence_id}",
        )

    center = scheduled_at or occurred_at
    candidates = occurrences_for_regimen(
        session,
        regimen,
        center - timedelta(days=4),
        center + timedelta(days=4),
        now=occurred_at,
    )
    occurrence = next(
        (item for item in candidates if item.occurrence_id == occurrence_id),
        None,
    )
    if occurrence is None:
        occurrence = _match_legacy_occurrence_id(regimen, candidates, occurrence_id)
    if occurrence is None:
        raise ServiceError(
            "occurrence_id is not a generated occurrence for this regimen; "
            "scheduled clients should also supply scheduled_at",
            status_code=422,
        )
    if rule_id is not None and rule_id != occurrence.rule_id:
        raise ServiceError("rule_id does not match the generated occurrence")
    if dose_variant_id is not None and str(dose_variant_id) != occurrence.dose_variant:
        raise ServiceError("dose_variant_id does not match the generated occurrence")
    return ResolvedDoseOccurrence(
        occurrence_id=occurrence.occurrence_id,
        kind="scheduled",
        rule_id=occurrence.rule_id,
        variant=plan.variant(occurrence.dose_variant),
        # Client metadata is only a search hint. Persist the server-regenerated
        # instant so a forged value, stale travel context, or tzdb change never
        # becomes authoritative occurrence metadata.
        scheduled_at=occurrence.scheduled_at,
        nominal_slot=occurrence.nominal_slot,
    )


def reserve_regimen_mutation(
    session: Session,
    household_id: UUID,
    regimen_id: UUID,
) -> None:
    """Reserve the regimen's write serialization point.

    PostgreSQL holds a row lock. SQLite ignores ``FOR UPDATE``, so its
    self-assignment UPDATE deliberately acquires SQLite's single-writer
    reservation before any mutable dose decision reads current state. A
    competing stale reader cannot silently promote to a second writer; it is
    returned as a retryable conflict instead.
    """

    try:
        if session.get_bind().dialect.name == "sqlite":
            session.execute(
                update(Regimen)
                .where(
                    Regimen.id == regimen_id,
                    Regimen.household_id == household_id,
                )
                .values(status=Regimen.status)
            )
        else:
            session.execute(
                select(Regimen.id)
                .where(
                    Regimen.id == regimen_id,
                    Regimen.household_id == household_id,
                )
                .with_for_update()
            ).first()
    except OperationalError as error:
        raise ServiceError(
            "another regimen update is in progress; refresh and retry",
            status_code=409,
        ) from error


def lock_regimen_mutation(
    session: Session,
    household_id: UUID,
    regimen_id: UUID,
) -> Regimen:
    """Reserve and refresh one regimen before deriving a mutable schedule."""

    reserve_regimen_mutation(session, household_id, regimen_id)
    regimen = session.scalar(
        select(Regimen)
        .where(
            Regimen.id == regimen_id,
            Regimen.household_id == household_id,
        )
        .execution_options(populate_existing=True)
    )
    if regimen is None:
        raise ServiceError("regimen not found", status_code=404)
    return regimen

def record_dose(
    session: Session,
    *,
    household_id: UUID,
    actor_account_id: UUID | None,
    regimen: Regimen,
    occurrence_id: UUID,
    occurrence_kind: str | None,
    rule_id: UUID | None,
    dose_variant_id: UUID | None,
    scheduled_at: datetime | None,
    expected_revision: int,
    action: str,
    occurred_at: datetime,
    device_id: UUID,
    device_sequence: int,
    note: str | None = None,
    event_id: UUID | None = None,
) -> RecordedDose:
    """Record a dose action and, for a confirmed dose, consume stock.

    Idempotent on ``(household_id, device_id, device_sequence)`` so an offline
    client replaying its outbox cannot double-log a dose.
    """

    # Reserve the same regimen serialization point as reminder advancement
    # before either idempotency read, including a first dose with no state row.
    regimen = lock_regimen_mutation(session, household_id, regimen.id)
    existing_by_id = session.get(DoseEvent, event_id) if event_id is not None else None
    if existing_by_id is not None:
        same_request = (
            existing_by_id.household_id == household_id
            and existing_by_id.device_id == device_id
            and existing_by_id.regimen_id == regimen.id
            and existing_by_id.occurrence_id == occurrence_id
            and (
                occurrence_kind is None
                or existing_by_id.occurrence_kind == occurrence_kind
            )
            and (rule_id is None or existing_by_id.rule_id == rule_id)
            and (
                dose_variant_id is None
                or existing_by_id.dose_variant_id == dose_variant_id
            )
            and existing_by_id.action == action
            and existing_by_id.occurred_at.astimezone(UTC)
            == occurred_at.astimezone(UTC)
            and existing_by_id.note == note
        )
        if not same_request:
            raise ServiceError(
                "event ID was already used with a different dose-event payload",
                status_code=409,
            )
        return RecordedDose(
            event=existing_by_id,
            inventory_applied=existing_by_id.inventory_status
            in {"applied", "compensated"},
            duplicate=True,
        )

    if regimen.allowed_actions is not None and action not in regimen.allowed_actions:
        raise ServiceError(
            f"action {action!r} is not permitted for this regimen; "
            f"allowed actions are {sorted(regimen.allowed_actions)}"
        )

    existing = session.scalar(
        select(DoseEvent).where(
            DoseEvent.household_id == household_id,
            DoseEvent.device_id == device_id,
            DoseEvent.device_sequence == device_sequence,
        )
    )
    if existing is not None:
        if existing.regimen_id == regimen.id and existing.occurrence_id != occurrence_id:
            # A replay may still carry its pre-upgrade alias. Compare the
            # canonical slot without treating a changed sequence payload as
            # a new write or making invalid aliases bypass the conflict check.
            with suppress(ServiceError):
                occurrence_id = _resolve_dose_occurrence(
                    session, regimen, occurrence_id=occurrence_id,
                    occurrence_kind=occurrence_kind, rule_id=rule_id,
                    dose_variant_id=dose_variant_id, scheduled_at=scheduled_at,
                    occurred_at=occurred_at, current_event=None,
                ).occurrence_id
        same_request = (
            existing.regimen_id == regimen.id
            and existing.occurrence_id == occurrence_id
            and (occurrence_kind is None or existing.occurrence_kind == occurrence_kind)
            and (rule_id is None or existing.rule_id == rule_id)
            and (dose_variant_id is None or existing.dose_variant_id == dose_variant_id)
            and existing.action == action
            and existing.occurred_at.astimezone(UTC) == occurred_at.astimezone(UTC)
            and existing.note == note
            and existing.revision == expected_revision + 1
        )
        if not same_request:
            raise ServiceError(
                "device sequence was already used with a different dose-event payload",
                status_code=409,
            )
        return RecordedDose(
            event=existing,
            inventory_applied=existing.inventory_status in {"applied", "compensated"},
            duplicate=True,
        )

    state = session.scalar(
        select(OccurrenceState)
        .where(
            OccurrenceState.household_id == household_id,
            OccurrenceState.occurrence_id == occurrence_id,
        )
        .with_for_update()
    )
    current_event = session.get(DoseEvent, state.current_event_id) if state is not None else None
    resolved = _resolve_dose_occurrence(
        session,
        regimen,
        occurrence_id=occurrence_id,
        occurrence_kind=occurrence_kind,
        rule_id=rule_id,
        dose_variant_id=dose_variant_id,
        scheduled_at=scheduled_at,
        occurred_at=occurred_at,
        current_event=current_event,
    )
    if resolved.occurrence_id != occurrence_id:
        # V1 and V2 are names for the same logical dose. Lock and update the
        # canonical state so both clients share revisions and stock effects.
        occurrence_id = resolved.occurrence_id
        state = session.scalar(
            select(OccurrenceState).where(
                OccurrenceState.household_id == household_id,
                OccurrenceState.occurrence_id == occurrence_id,
            ).with_for_update()
        )
        current_event = session.get(DoseEvent, state.current_event_id) if state else None
        if current_event is not None:
            resolved = _resolve_dose_occurrence(
                session, regimen, occurrence_id=occurrence_id,
                occurrence_kind=occurrence_kind, rule_id=rule_id,
                dose_variant_id=dose_variant_id, scheduled_at=scheduled_at,
                occurred_at=occurred_at, current_event=current_event,
            )
    current_revision = state.revision if state is not None else 0
    if expected_revision != current_revision:
        raise ServiceError(
            f"occurrence revision conflict: expected {expected_revision}, "
            f"current revision is {current_revision}",
            status_code=409,
        )

    plan = parse_schedule_plan(regimen.schedule_rule)
    consuming_actions = plan.inventory_consuming_actions
    if action in consuming_actions and resolved.kind == "prn":
        # PRN administrations use distinct occurrence IDs.  The regimen lock
        # above therefore serializes this rule-wide check with every other
        # consuming PRN administration and with relative-routine rewrites.
        prn_rule = _select_prn_rule(plan, resolved.rule_id)
        decision = evaluate_prn_policy(
            prn_rule.to_domain(),
            _effective_taken_times(
                session,
                regimen,
                rule_id=resolved.rule_id,
                excluding_occurrence_id=occurrence_id,
            ),
            occurred_at,
        )
        if not decision.permitted:
            next_at = (
                decision.next_permitted_at.isoformat()
                if decision.next_permitted_at
                else "unknown"
            )
            raise ServiceError(
                "this dose exceeds the recorded as-needed limit "
                f"({decision.reason}); next permitted at {next_at}",
                status_code=409,
            )

    event = DoseEvent(
        id=event_id or uuid4(),
        household_id=household_id,
        profile_id=regimen.profile_id,
        regimen_id=regimen.id,
        occurrence_id=occurrence_id,
        occurrence_kind=resolved.kind,
        rule_id=resolved.rule_id,
        dose_variant_id=resolved.variant.variant_id,
        scheduled_at=resolved.scheduled_at,
        nominal_slot=resolved.nominal_slot,
        action=action,
        revision=current_revision + 1,
        supersedes_event_id=current_event.id if current_event is not None else None,
        inventory_status="not_required",
        occurred_at=occurred_at,
        recorded_at=datetime.now(UTC),
        recorded_by=actor_account_id,
        device_id=device_id,
        device_sequence=device_sequence,
        note=note,
    )
    session.add(event)
    _flush_dose_transition(session)

    previous_action = current_event.action if current_event is not None else None
    consumes = action in consuming_actions
    previously_consumed = previous_action in consuming_actions
    if consumes and not previously_consumed:
        event.inventory_status = _consume_for_dose(
            session,
            household_id,
            regimen,
            resolved.variant,
            event,
        )
    elif not consumes and previously_consumed:
        event.inventory_status = _compensate_for_dose(
            session,
            household_id,
            occurrence_id,
            event,
            previous_inventory_status=(
                state.inventory_status if state is not None else "not_required"
            ),
        )
    elif consumes and state is not None:
        event.inventory_status = state.inventory_status

    if state is None:
        state = OccurrenceState(
            household_id=household_id,
            profile_id=regimen.profile_id,
            regimen_id=regimen.id,
            occurrence_id=occurrence_id,
            current_event_id=event.id,
            revision=event.revision,
            action=event.action,
            inventory_status=event.inventory_status,
        )
        session.add(state)
    else:
        state.current_event_id = event.id
        state.revision = event.revision
        state.action = event.action
        state.inventory_status = event.inventory_status

    _resolve_reminder_after_dose(session, household_id, occurrence_id, event.recorded_at)

    session.add(
        AuditEvent(
            household_id=household_id,
            actor_account_id=actor_account_id,
            event_type="dose.recorded",
            target_type="dose_event",
            target_id=event.id,
            details={
                "action": action,
                "regimen_id": str(regimen.id),
                "revision": event.revision,
                "supersedes_event_id": (
                    str(event.supersedes_event_id) if event.supersedes_event_id else None
                ),
                "inventory_status": event.inventory_status,
            },
        )
    )
    _flush_dose_transition(session)
    return RecordedDose(
        event=event,
        inventory_applied=event.inventory_status in {"applied", "compensated"},
        duplicate=False,
    )


def _resolve_reminder_after_dose(
    session: Session,
    household_id: UUID,
    occurrence_id: UUID,
    resolved_at: datetime,
) -> None:
    reminder = session.scalar(
        select(ReminderState)
        .where(
            ReminderState.household_id == household_id,
            ReminderState.occurrence_id == occurrence_id,
        )
        .with_for_update()
    )
    if reminder is not None:
        if reminder.status != "resolved":
            reminder.revision += 1
        reminder.status = "resolved"
        reminder.next_alert_at = None
        reminder.snoozed_until = None
        reminder.updated_at = resolved_at

    alert = session.scalar(
        select(CaregiverAlert)
        .where(
            CaregiverAlert.household_id == household_id,
            CaregiverAlert.occurrence_id == occurrence_id,
        )
        .with_for_update()
    )
    if alert is None or alert.status == "resolved":
        return
    alert.status = "resolved"
    alert.resolved_at = resolved_at
    alert.updated_at = resolved_at
    for delivery in session.scalars(
        select(NotificationDelivery).where(
            NotificationDelivery.alert_id == alert.id,
            NotificationDelivery.status == "pending",
        )
    ):
        delivery.status = "cancelled"
        delivery.last_error = "alert resolved before delivery"


def _scheduled_occurrence_for_reminder(
    session: Session,
    regimen: Regimen,
    occurrence_id: UUID,
    scheduled_at: datetime,
    *,
    now: datetime,
) -> Occurrence:
    candidates = occurrences_for_regimen(
        session,
        regimen,
        scheduled_at - timedelta(days=4),
        scheduled_at + timedelta(days=4),
        now=now,
    )
    occurrence = next(
        (item for item in candidates if item.occurrence_id == occurrence_id),
        None,
    )
    if occurrence is None:
        raise ServiceError(
            "occurrence_id is not a generated scheduled occurrence for this regimen",
            status_code=422,
        )
    return occurrence


def record_reminder_interaction(
    session: Session,
    *,
    household_id: UUID,
    actor_account_id: UUID,
    regimen: Regimen,
    occurrence_id: UUID,
    scheduled_at: datetime,
    expected_revision: int,
    interaction: str,
    snooze_until: datetime | None,
    occurred_at: datetime,
    device_id: UUID,
    device_sequence: int,
    event_id: UUID | None = None,
) -> RecordedReminderInteraction:
    """Persist a reminder action without resolving the medicine occurrence."""

    existing_by_id = (
        session.get(ReminderInteraction, event_id) if event_id is not None else None
    )
    if existing_by_id is not None:
        same_request = (
            existing_by_id.household_id == household_id
            and existing_by_id.device_id == device_id
            and existing_by_id.regimen_id == regimen.id
            and existing_by_id.occurrence_id == occurrence_id
            and existing_by_id.interaction == interaction
            and existing_by_id.occurred_at.astimezone(UTC)
            == occurred_at.astimezone(UTC)
            and (
                (existing_by_id.snooze_until is None and snooze_until is None)
                or (
                    existing_by_id.snooze_until is not None
                    and snooze_until is not None
                    and existing_by_id.snooze_until.astimezone(UTC)
                    == snooze_until.astimezone(UTC)
                )
            )
        )
        if not same_request:
            raise ServiceError(
                "event ID was already used with a different reminder payload",
                status_code=409,
            )
        state = session.scalar(
            select(ReminderState).where(
                ReminderState.household_id == household_id,
                ReminderState.occurrence_id == occurrence_id,
            )
        )
        if state is None:
            raise ServiceError("reminder state is missing", status_code=409)
        return RecordedReminderInteraction(existing_by_id, state, True)

    existing = session.scalar(
        select(ReminderInteraction).where(
            ReminderInteraction.household_id == household_id,
            ReminderInteraction.device_id == device_id,
            ReminderInteraction.device_sequence == device_sequence,
        )
    )
    if existing is not None:
        same_request = (
            existing.regimen_id == regimen.id
            and existing.occurrence_id == occurrence_id
            and existing.interaction == interaction
            and existing.occurred_at.astimezone(UTC) == occurred_at.astimezone(UTC)
            and (
                (existing.snooze_until is None and snooze_until is None)
                or (
                    existing.snooze_until is not None
                    and snooze_until is not None
                    and existing.snooze_until.astimezone(UTC)
                    == snooze_until.astimezone(UTC)
                )
            )
        )
        if not same_request:
            raise ServiceError(
                "device sequence was already used with a different reminder payload",
                status_code=409,
            )
        state = session.scalar(
            select(ReminderState).where(
                ReminderState.household_id == household_id,
                ReminderState.occurrence_id == occurrence_id,
            )
        )
        if state is None:
            raise ServiceError("reminder state is missing", status_code=409)
        return RecordedReminderInteraction(existing, state, True)

    occurrence = _scheduled_occurrence_for_reminder(
        session,
        regimen,
        occurrence_id,
        scheduled_at,
        now=occurred_at,
    )
    state = session.scalar(
        select(ReminderState)
        .where(
            ReminderState.household_id == household_id,
            ReminderState.occurrence_id == occurrence_id,
        )
        .with_for_update()
    )
    current_revision = state.revision if state is not None else 0
    if expected_revision != current_revision:
        raise ServiceError(
            f"reminder revision conflict: expected {expected_revision}, "
            f"current revision is {current_revision}",
            status_code=409,
        )

    row = ReminderInteraction(
        id=event_id or uuid4(),
        household_id=household_id,
        profile_id=regimen.profile_id,
        regimen_id=regimen.id,
        occurrence_id=occurrence_id,
        scheduled_at=occurrence.scheduled_at,
        interaction=interaction,
        snooze_until=snooze_until,
        occurred_at=occurred_at,
        recorded_by=actor_account_id,
        device_id=device_id,
        device_sequence=device_sequence,
    )
    session.add(row)
    session.flush()

    dose_state = session.scalar(
        select(OccurrenceState.id).where(
            OccurrenceState.household_id == household_id,
            OccurrenceState.occurrence_id == occurrence_id,
        )
    )
    policy = parse_reminder_policy(regimen.reminder_policy)
    next_alert_at: datetime | None = None
    re_alert_count = state.re_alert_count if state is not None else 0
    terminal_status = (
        state.status
        if state is not None and state.status in {"acknowledged", "resolved"}
        else None
    )
    status = "resolved" if dose_state is not None else (terminal_status or "due")
    if dose_state is not None or terminal_status is not None:
        next_alert_at = None
    elif interaction == "snoozed":
        status = "snoozed"
        next_alert_at = snooze_until
    elif interaction == "re_alerted":
        re_alert_count += 1
        if re_alert_count < policy.max_re_alerts:
            next_alert_at = occurred_at + timedelta(
                minutes=policy.re_alert_interval_minutes
            )
    elif re_alert_count < policy.max_re_alerts:
        next_alert_at = occurred_at + timedelta(minutes=policy.re_alert_interval_minutes)
    state_snoozed_until = snooze_until if status == "snoozed" else None

    if state is None:
        state = ReminderState(
            household_id=household_id,
            profile_id=regimen.profile_id,
            regimen_id=regimen.id,
            occurrence_id=occurrence_id,
            scheduled_at=occurrence.scheduled_at,
            status=status,
            revision=1,
            re_alert_count=re_alert_count,
            next_alert_at=next_alert_at,
            snoozed_until=state_snoozed_until,
            last_interaction_id=row.id,
        )
        session.add(state)
    else:
        state.status = status
        state.revision += 1
        state.re_alert_count = re_alert_count
        state.next_alert_at = next_alert_at
        state.snoozed_until = state_snoozed_until
        state.last_interaction_id = row.id
    record_audit(
        session,
        household_id,
        actor_account_id,
        "reminder.interaction_recorded",
        "reminder_interaction",
        row.id,
        {
            "occurrence_id": str(occurrence_id),
            "interaction": interaction,
            "revision": state.revision,
        },
    )
    try:
        session.flush()
    except IntegrityError as error:
        session.rollback()
        raise ServiceError(
            "another device changed this reminder; refresh and retry",
            status_code=409,
        ) from error
    return RecordedReminderInteraction(row, state, False)


def _subscription_can_receive(
    session: Session,
    subscription: PushSubscription,
    alert: CaregiverAlert,
    moment: datetime,
) -> bool:
    if not _subscription_session_is_usable(session, subscription, moment):
        return False
    membership = session.scalar(
        select(Membership).where(
            Membership.household_id == subscription.household_id,
            Membership.account_id == subscription.account_id,
        )
    )
    account = session.get(Account, subscription.account_id)
    if (
        membership is None
        or not membership.is_current(moment)
        or account is None
        or not account.is_active
    ):
        return False
    if membership.role == "manager":
        return True
    if membership.role != "caregiver":
        return False
    grant = session.scalar(
        select(ProfileAccessGrant).where(
            ProfileAccessGrant.household_id == subscription.household_id,
            ProfileAccessGrant.account_id == subscription.account_id,
            ProfileAccessGrant.profile_id == alert.profile_id,
            ProfileAccessGrant.revoked_at.is_(None),
            ProfileAccessGrant.valid_from <= moment,
            or_(
                ProfileAccessGrant.expires_at.is_(None),
                ProfileAccessGrant.expires_at > moment,
            ),
        )
    )
    return bool(
        grant
        and "view_attention" in grant.actions
        and "doses" in grant.record_categories
    )


def _subscription_session_is_usable(
    session: Session,
    subscription: PushSubscription,
    moment: datetime,
) -> bool:
    """Keep a push grant within the session that registered the device."""

    if subscription.auth_session_id is None:
        return False
    auth_session = session.get(AuthSession, subscription.auth_session_id)
    return bool(
        auth_session
        and auth_session.account_id == subscription.account_id
        and auth_session.household_id == subscription.household_id
        and auth_session.is_usable(moment)
    )


def _add_delivery(
    session: Session,
    alert: CaregiverAlert,
    channel: str,
    recipient_key: str,
    moment: datetime,
    *,
    error: str | None = None,
) -> bool:
    existing = session.scalar(
        select(NotificationDelivery).where(
            NotificationDelivery.alert_id == alert.id,
            NotificationDelivery.channel == channel,
            NotificationDelivery.recipient_key == recipient_key,
        )
    )
    if existing is not None:
        if error is None and existing.status == "failed" and existing.attempts == 0:
            existing.status = "pending"
            existing.next_attempt_at = moment
            existing.last_error = None
            return True
        return False
    session.add(
        NotificationDelivery(
            household_id=alert.household_id,
            alert_id=alert.id,
            channel=channel,
            recipient_key=recipient_key,
            status="failed" if error else "pending",
            attempts=0,
            next_attempt_at=moment,
            last_error=error,
        )
    )
    return error is None


def _cancel_configuration_placeholder(
    session: Session,
    alert: CaregiverAlert,
    channel: str,
) -> None:
    """Retire the durable warning once a channel has real destinations.

    A missing configuration is persisted as a failed delivery so it remains
    visible in Delivery health. Once the operator fixes that channel, the
    placeholder must not remain as a retryable phantom recipient alongside
    the newly queued real deliveries.
    """

    placeholder = session.scalar(
        select(NotificationDelivery).where(
            NotificationDelivery.alert_id == alert.id,
            NotificationDelivery.channel == channel,
            NotificationDelivery.recipient_key == "configuration-missing",
        )
    )
    if placeholder is not None and placeholder.status == "failed":
        placeholder.status = "cancelled"
        placeholder.last_error = "configuration resolved; real destinations queued"


def _queue_alert_deliveries(
    session: Session,
    alert: CaregiverAlert,
    policy: ReminderPolicy,
    moment: datetime,
) -> int:
    settings = session.get(NotificationSettings, alert.household_id)
    queued = 0
    if "push" in policy.channels:
        push_ready = bool(
            settings
            and settings.relay_mode != "disabled"
            and settings.relay_url
        )
        subscriptions = [
            item
            for item in session.scalars(
                select(PushSubscription).where(
                    PushSubscription.household_id == alert.household_id,
                    PushSubscription.enabled.is_(True),
                )
            )
            if _subscription_can_receive(session, item, alert, moment)
        ]
        if push_ready and subscriptions:
            _cancel_configuration_placeholder(session, alert, "push")
            for subscription in subscriptions:
                queued += int(
                    _add_delivery(
                        session,
                        alert,
                        "push",
                        subscription.opaque_handle,
                        moment,
                    )
                )
        else:
            _add_delivery(
                session,
                alert,
                "push",
                "configuration-missing",
                moment,
                error=(
                    "push relay is not configured"
                    if not push_ready
                    else "no authorized push subscriptions"
                ),
            )

    if "smtp" in policy.channels:
        smtp_ready = bool(
            settings
            and settings.smtp_enabled
            and settings.smtp_host
            and settings.smtp_from_address
            and settings.smtp_recipients
        )
        if smtp_ready and settings is not None:
            _cancel_configuration_placeholder(session, alert, "smtp")
            for recipient in settings.smtp_recipients:
                queued += int(
                    _add_delivery(session, alert, "smtp", recipient, moment)
                )
        else:
            _add_delivery(
                session,
                alert,
                "smtp",
                "configuration-missing",
                moment,
                error="SMTP delivery is not fully configured",
            )

    if "webhook" in policy.channels:
        webhook_ready = bool(
            settings and settings.webhook_enabled and settings.webhook_url
        )
        if webhook_ready and settings is not None and settings.webhook_url is not None:
            _cancel_configuration_placeholder(session, alert, "webhook")
            queued += int(
                _add_delivery(
                    session,
                    alert,
                    "webhook",
                    settings.webhook_url,
                    moment,
                )
            )
        else:
            _add_delivery(
                session,
                alert,
                "webhook",
                "configuration-missing",
                moment,
                error="webhook delivery is not configured",
            )
    return queued


def advance_reminders(
    session: Session,
    household_id: UUID,
    *,
    now: datetime | None = None,
) -> ReminderAdvanceResult:
    """Advance unresolved occurrences into the caregiver Attention inbox."""

    moment = now or datetime.now(UTC)
    # Take locks in a stable order before touching reminder or alert rows.
    # Dose recording uses the same lock order and cannot race an escalation
    # created from a projection that predates the committed dose outcome.
    list(session.scalars(select(Regimen.id).where(
        Regimen.household_id == household_id,
    ).order_by(Regimen.id).with_for_update()))
    alerts_resolved = 0
    open_alerts = list(
        session.scalars(
            select(CaregiverAlert).where(
                CaregiverAlert.household_id == household_id,
                CaregiverAlert.status != "resolved",
            )
        )
    )
    resolved_ids = set(
        session.scalars(
            select(OccurrenceState.occurrence_id).where(
                OccurrenceState.household_id == household_id,
                OccurrenceState.occurrence_id.in_(
                    [item.occurrence_id for item in open_alerts]
                ),
            )
        )
    ) if open_alerts else set()
    for alert in open_alerts:
        if alert.occurrence_id in resolved_ids:
            _resolve_reminder_after_dose(
                session, household_id, alert.occurrence_id, moment
            )
            alerts_resolved += 1

    household = session.get(Household, household_id)
    # A server that was down, or had the reminder worker disabled, for
    # longer than the usual 8-day lookback would otherwise permanently
    # skip occurrences from the start of the outage: no ReminderState was
    # persisted for them while offline, and every later tick looks back
    # only 8 days from its own "now". Widening the window to the last
    # point reminders were actually advanced through closes that gap; it
    # narrows back to the normal 8 days once ticks catch up.
    default_window_start = moment - timedelta(days=8)
    window_start = default_window_start
    if household is not None and household.reminders_advanced_through is not None:
        window_start = min(default_window_start, household.reminders_advanced_through)
    scheduled = build_schedule(
        session,
        household_id,
        window_start,
        moment + timedelta(minutes=1),
        now=moment,
    )
    if household is not None:
        household.reminders_advanced_through = moment
    alerts_created = 0
    deliveries_queued = 0
    for item in scheduled:
        if item.recorded_action is not None:
            continue
        if session.scalar(select(OccurrenceState.current_event_id).where(
            OccurrenceState.household_id == household_id,
            OccurrenceState.occurrence_id == item.occurrence.occurrence_id,
        )) is not None:
            continue
        policy = parse_reminder_policy(item.regimen.reminder_policy)
        if not policy.enabled or item.occurrence.scheduled_at > moment:
            continue

        state = session.scalar(
            select(ReminderState).where(
                ReminderState.household_id == household_id,
                ReminderState.occurrence_id == item.occurrence.occurrence_id,
            )
        )
        if state is None:
            state = ReminderState(
                household_id=household_id,
                profile_id=item.profile.id,
                regimen_id=item.regimen.id,
                occurrence_id=item.occurrence.occurrence_id,
                scheduled_at=item.occurrence.scheduled_at,
                status="due",
                revision=0,
                re_alert_count=0,
                next_alert_at=item.occurrence.scheduled_at
                + timedelta(minutes=policy.re_alert_interval_minutes),
            )
            session.add(state)

        escalation_at = item.occurrence.scheduled_at + timedelta(
            minutes=policy.escalation_after_minutes
        )
        if moment < escalation_at or state.status in {"acknowledged", "resolved"}:
            continue
        was_notified = state.status == "notified"
        if not was_notified:
            state.status = "escalation_due"
        alert = session.scalar(
            select(CaregiverAlert).where(
                CaregiverAlert.household_id == household_id,
                CaregiverAlert.occurrence_id == item.occurrence.occurrence_id,
            )
        )
        if alert is None:
            alert = CaregiverAlert(
                household_id=household_id,
                profile_id=item.profile.id,
                regimen_id=item.regimen.id,
                occurrence_id=item.occurrence.occurrence_id,
                scheduled_at=item.occurrence.scheduled_at,
                status="open",
                reason="unresolved_overdue",
            )
            session.add(alert)
            session.flush()
            alerts_created += 1
            record_audit(
                session,
                household_id,
                None,
                "reminder.escalation_due",
                "caregiver_alert",
                alert.id,
                {"occurrence_id": str(alert.occurrence_id)},
            )
        if alert.status == "open":
            deliveries_queued += _queue_alert_deliveries(
                session, alert, policy, moment
            )
            if not was_notified:
                state.status = "notified"
                state.revision += 1

    session.flush()
    return ReminderAdvanceResult(
        scanned_occurrences=len(scheduled),
        alerts_created=alerts_created,
        alerts_resolved=alerts_resolved,
        deliveries_queued=deliveries_queued,
    )


def _flush_dose_transition(session: Session) -> None:
    try:
        session.flush()
    except (IntegrityError, StaleDataError) as error:
        session.rollback()
        raise ServiceError(
            "another device changed this occurrence or its inventory; refresh and retry",
            status_code=409,
        ) from error


def _effective_profile_zone(regimen: Regimen) -> ZoneInfo:
    """The profile's timezone, or the regimen's already-validated home
    timezone if the profile's is unset or not a recognized IANA name.

    `ProfileCreate.timezone` accepts any string, so a stored value can be
    invalid; `ZoneInfo` raises `ZoneInfoNotFoundError`, a `KeyError`
    subclass that a `ValueError` handler around this call would not catch,
    turning a routine taken-dose request into an 500 that rolls back the
    dose record.
    """

    name = regimen.profile.timezone
    if name:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return ZoneInfo(regimen.home_timezone)


def _zone_at(session: Session, regimen: Regimen, instant: datetime) -> ZoneInfo:
    """The zone that should govern a date-boundary decision at ``instant``.

    A verified travel context active at that moment overrides the profile's
    stored/home timezone: date-only checks like lot expiry must reflect
    where the profile actually is, not where it normally lives, or a dose
    taken near midnight can consume already-expired stock (or reject
    usable stock) depending on which side of the date line the wrong zone
    puts it on.
    """

    context = session.scalar(
        select(TravelContext).where(
            TravelContext.household_id == regimen.household_id,
            TravelContext.profile_id == regimen.profile_id,
            TravelContext.effective_from <= instant,
            or_(
                TravelContext.effective_until.is_(None),
                TravelContext.effective_until > instant,
            ),
        )
    )
    if context is not None:
        try:
            return ZoneInfo(context.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return _effective_profile_zone(regimen)


def _consume_for_dose(
    session: Session,
    household_id: UUID,
    regimen: Regimen,
    variant: DoseVariantInput,
    event: DoseEvent,
) -> str:
    """Decrement stock FEFO for a confirmed dose.

    A stock shortfall does not fail the request. The person took the medicine;
    refusing to record that because our count is stale would lose the clinically
    important fact and leave the log wrong. The dose is recorded and inventory
    is flagged as not applied so the household can reconcile.
    """

    lots = list(
        session.scalars(
            select(StockLot)
            .where(
                StockLot.household_id == household_id,
                StockLot.medication_id == regimen.medication_id,
                StockLot.quantity > 0,
            )
            .order_by(
                StockLot.expires_on.is_(None),
                StockLot.expires_on,
                StockLot.acquired_on.is_(None),
                StockLot.acquired_on,
                StockLot.id,
            )
            .with_for_update()
        )
    )
    if not lots:
        return "needs_stock_reconciliation"

    graph = conversion_graph(regimen.medication)
    domain_lots = [
        DomainStockLot(
            lot_id=lot.id,
            quantity=lot.quantity,
            unit=lot.canonical_unit,
            expires_on=lot.expires_on,
            acquired_on=lot.acquired_on,
        )
        for lot in lots
    ]

    # Expiry is a household inventory decision, not a per-person one. The
    # forecast decides what is still usable in the household timezone, so
    # deciding it here in the profile's or regimen's zone lets the same lot
    # read as expired in one view and usable in the other -- for a dose near
    # local midnight, across zones far enough apart, on the same instant.
    #
    # An unresolvable household timezone cannot fail this call. The docstring
    # above is explicit: the person took the medicine, and inventory trouble
    # never refuses to record that. There is no honest day boundary to use, so
    # the stock is left for the household to reconcile and the repair route
    # (PUT /api/v1/household/timezone) fixes the cause.
    household = session.get(Household, household_id)
    if household is None:
        return "needs_stock_reconciliation"
    try:
        inventory_zone = household_zone(household)
    except ServiceError:
        return "needs_stock_reconciliation"
    try:
        result = consume_confirmed_dose(
            domain_lots,
            variant.inventory_quantity,
            variant.inventory_unit,
            graph,
            as_of=event.occurred_at.astimezone(inventory_zone).date(),
        )
    except InsufficientStockError:
        return "needs_stock_reconciliation"
    except (ConversionError, ValueError):
        return "conversion_error"

    by_id = {lot.id: lot for lot in lots}
    quantity_before = {lot.id: lot.quantity for lot in lots}
    for updated in result.lots:
        by_id[updated.lot_id].quantity = updated.quantity
    for consumption in result.consumed:
        session.add(
            InventoryTransaction(
                household_id=household_id,
                stock_lot_id=consumption.lot_id,
                actor_account_id=event.recorded_by,
                dose_event_id=event.id,
                transaction_type="consume",
                quantity_delta=-consumption.quantity,
                canonical_unit=consumption.unit,
                quantity_before=quantity_before[consumption.lot_id],
                quantity_after=by_id[consumption.lot_id].quantity,
                note=event.note,
                occurred_at=event.occurred_at,
            )
        )
    return "applied"


def _compensate_for_dose(
    session: Session,
    household_id: UUID,
    occurrence_id: UUID,
    event: DoseEvent,
    *,
    previous_inventory_status: str,
) -> str:
    """Reverse every still-effective stock consumption for an occurrence."""

    reversed_ids = set(
        session.scalars(
            select(InventoryTransaction.reverses_transaction_id).where(
                InventoryTransaction.household_id == household_id,
                InventoryTransaction.reverses_transaction_id.is_not(None),
            )
        )
    )
    consumptions = list(
        session.scalars(
            select(InventoryTransaction)
            .join(DoseEvent, DoseEvent.id == InventoryTransaction.dose_event_id)
            .where(
                InventoryTransaction.household_id == household_id,
                InventoryTransaction.transaction_type == "consume",
                DoseEvent.occurrence_id == occurrence_id,
            )
            .order_by(InventoryTransaction.id)
        )
    )
    consumptions = [item for item in consumptions if item.id not in reversed_ids]
    if not consumptions:
        return (
            "not_required"
            if previous_inventory_status
            in {
                "not_required", "needs_stock_reconciliation",
                "conversion_error", "manually_reconciled",
            }
            else "compensation_error"
        )

    lot_ids = [item.stock_lot_id for item in consumptions]
    lots = {
        lot.id: lot
        for lot in session.scalars(
            select(StockLot)
            .where(
                StockLot.household_id == household_id,
                StockLot.id.in_(lot_ids),
            )
            .order_by(StockLot.id)
            .with_for_update()
        )
    }
    if set(lot_ids) != set(lots):
        return "compensation_error"

    for consumption in consumptions:
        lot = lots[consumption.stock_lot_id]
        quantity_before = lot.quantity
        quantity_delta = -consumption.quantity_delta
        lot.quantity += quantity_delta
        session.add(
            InventoryTransaction(
                household_id=household_id,
                stock_lot_id=lot.id,
                actor_account_id=event.recorded_by,
                dose_event_id=event.id,
                reverses_transaction_id=consumption.id,
                transaction_type="correction",
                quantity_delta=quantity_delta,
                canonical_unit=consumption.canonical_unit,
                quantity_before=quantity_before,
                quantity_after=lot.quantity,
                note=event.note or "Compensating correction for dose resolution",
                occurred_at=event.occurred_at,
            )
        )
    return "compensated"


_FORECAST_HORIZON_DAYS = 90
_FORECAST_OCCURRENCE_BUDGET = 20_000
_FORECAST_CHUNK_TARGET_OCCURRENCES = 1_000


def _elapsed_days(delta: timedelta) -> Decimal:
    microseconds = ((delta.days * 86_400) + delta.seconds) * 1_000_000 + delta.microseconds
    return Decimal(microseconds) / Decimal(86_400_000_000)


def _regimen_consumption_events(
    session: Session,
    regimen: Regimen,
    plan: SchedulePlanV2,
    graph: ConversionGraph,
    canonical_unit: str,
    window_start: datetime,
    window_end: datetime,
    *,
    rule_ids: set[UUID] | None = None,
    exclude_resolved: bool = False,
    occurrence_budget: list[int] | None = None,
) -> list[tuple[datetime, Decimal]]:
    """Each of a regimen's scheduled occurrences in the window, as a
    (scheduled_at, canonical-unit quantity) event -- the actual, possibly
    nonuniform, dosing timeline rather than a single averaged rate.

    No ``travel_timezone`` override is passed: a travel-local regimen must
    be projected against its own persisted ``TravelContext`` history, the
    same as ``/schedule/today`` and every other consumer of this schedule,
    not silently pinned to the home zone.
    """

    if all(isinstance(rule, PrnScheduleRuleV2) for rule in plan.rules):
        return []

    # Every caller of this function passes its own forecast "as of" instant
    # as window_start, so it doubles as the reference for time_on()'s
    # in-the-past freeze -- a forecast is inherently forward-looking, so
    # this only matters for today's not-yet-elapsed occurrence, if any.
    if occurrence_budget is None:
        occurrence_budget = [_FORECAST_OCCURRENCE_BUDGET]
    projection_start = max(window_start, regimen.start_at)
    projection_end = window_end
    for boundary in (regimen.end_at, regimen.stopped_at):
        if boundary is not None:
            projection_end = min(projection_end, boundary)
    if projection_end <= projection_start:
        return []

    # Keep each materialized batch small, even for minute-level elapsed
    # schedules. The overall budget prevents a long finite regimen from
    # turning an inventory read into an unbounded event expansion.
    chunk = _forecast_occurrence_chunk(plan)
    resolved_ids = set(
        session.scalars(
            select(OccurrenceState.occurrence_id).where(
                OccurrenceState.household_id == regimen.household_id,
                OccurrenceState.regimen_id == regimen.id,
            )
        )
    ) if exclude_resolved else set()
    events: list[tuple[datetime, Decimal]] = []
    seen_ids: set[UUID] = set()
    cursor = projection_start
    while cursor < projection_end:
        chunk_end = min(cursor + chunk, projection_end)
        occurrences = occurrences_for_regimen(
            session,
            regimen,
            cursor,
            chunk_end,
            now=window_start,
            schedule_plan=plan,
        )
        for occurrence in occurrences:
            if occurrence.occurrence_id in seen_ids:
                continue
            seen_ids.add(occurrence.occurrence_id)
            occurrence_budget[0] -= 1
            if occurrence_budget[0] < 0:
                raise ServiceError(
                    "this schedule has too many occurrences to forecast safely; "
                    "shorten the projection or use a less frequent interval",
                    status_code=409,
                )
            if occurrence.occurrence_id in resolved_ids:
                continue
            if rule_ids is not None and occurrence.rule_id not in rule_ids:
                continue
            variant = plan.variant(occurrence.dose_variant)
            try:
                quantity = graph.convert(
                    variant.inventory_quantity, variant.inventory_unit, canonical_unit
                )
            except ConversionError as error:
                raise ServiceError(str(error)) from error
            events.append((occurrence.scheduled_at, quantity))
        cursor = chunk_end
    return events


def _projected_regimen_daily_use(
    session: Session,
    regimen: Regimen,
    plan: SchedulePlanV2,
    graph: ConversionGraph,
    canonical_unit: str,
    projection_start: datetime,
    *,
    occurrence_budget: list[int] | None = None,
) -> Decimal:
    """Average one selected regimen plan over its effective projection window."""

    window_end = projection_start + timedelta(days=_FORECAST_HORIZON_DAYS)
    events = _regimen_consumption_events(
        session,
        regimen,
        plan,
        graph,
        canonical_unit,
        projection_start,
        window_end,
        occurrence_budget=occurrence_budget,
    )
    if not events:
        return Decimal(0)
    quantity = sum((amount for _, amount in events), start=Decimal(0))
    effective_start = max(projection_start, regimen.start_at)
    effective_end = window_end
    for boundary in (regimen.end_at, regimen.stopped_at):
        if boundary is not None:
            effective_end = min(effective_end, boundary)
    return quantity / _elapsed_days(effective_end - effective_start)


def _forecast_occurrence_chunk(plan: SchedulePlanV2) -> timedelta:
    """Choose a bounded time window that yields about 1,000 occurrences."""

    occurrences_per_day = 0.0
    for rule in plan.rules:
        if isinstance(rule, PrnScheduleRuleV2):
            continue
        if isinstance(rule, ElapsedScheduleRuleV2):
            occurrences_per_day += 1_440 / float(rule.every_minutes)
        elif isinstance(rule, CalendarScheduleRuleV2):
            recurrence = rule.recurrence
            if recurrence.kind == "daily":
                rate = 1 / recurrence.interval
            elif recurrence.kind == "weekly":
                rate = len(recurrence.weekdays) / (7 * recurrence.interval)
            elif recurrence.kind == "cycle":
                rate = recurrence.on_days / (recurrence.on_days + recurrence.off_days)
            else:
                candidates = set(recurrence.specific_dates)
                rate = _listed_date_rate(candidates)
            rate += _listed_date_rate(set(rule.included_dates))
            occurrences_per_day += rate * len(rule.local_times)
        else:
            assert isinstance(rule, RelativeScheduleRuleV2)
            recurrence = rule.recurrence
            if recurrence.kind == "daily":
                occurrences_per_day += 1 / recurrence.interval
            elif recurrence.kind == "weekly":
                occurrences_per_day += len(recurrence.weekdays) / (7 * recurrence.interval)
            elif recurrence.kind == "cycle":
                occurrences_per_day += recurrence.on_days / (
                    recurrence.on_days + recurrence.off_days
                )
            else:
                occurrences_per_day += _listed_date_rate(set(recurrence.specific_dates))
            occurrences_per_day += _listed_date_rate(set(rule.included_dates))

    if occurrences_per_day <= 0:
        return timedelta(days=1)
    seconds = int(86_400 * _FORECAST_CHUNK_TARGET_OCCURRENCES / occurrences_per_day)
    return timedelta(seconds=max(1, min(86_400, seconds)))


def _listed_date_rate(candidates: set[Any]) -> float:
    if not candidates:
        return 0.0
    span = (max(candidates) - min(candidates)).days + 1
    return len(candidates) / span


def projected_daily_use(
    session: Session,
    household_id: UUID,
    medication_id: UUID,
    *,
    profile_ids: set[UUID] | None = None,
    as_of: datetime | None = None,
    continuing_after: datetime | None = None,
) -> Decimal:
    """Canonical-unit daily consumption over a 90-day schedule horizon.

    Derived from the schedule, never from a guess, so a forecast always traces
    back to something the household entered.
    """

    now = as_of or datetime.now(UTC)
    statement = select(Regimen).where(
        Regimen.household_id == household_id,
        Regimen.medication_id == medication_id,
        Regimen.status == "active",
    )
    if profile_ids is not None:
        if not profile_ids:
            return Decimal(0)
        statement = statement.where(Regimen.profile_id.in_(profile_ids))
    regimens = list(session.scalars(statement))
    medication = session.scalar(
        select(Medication).where(
            Medication.id == medication_id,
            Medication.household_id == household_id,
        )
    )
    if medication is None:
        raise ServiceError("medication not found", status_code=404)
    graph = conversion_graph(medication)

    total = Decimal(0)
    occurrence_budget = [_FORECAST_OCCURRENCE_BUDGET]
    for regimen in regimens:
        plan = parse_schedule_plan(regimen.schedule_rule)
        projection_start = now
        selected_plan = plan
        if continuing_after is not None:
            continuing_rules = [
                rule for rule in plan.rules if _rule_needs_unbounded_tail(regimen, rule)
            ]
            if not continuing_rules:
                continue
            selected_plan = plan.model_copy(update={"rules": continuing_rules})
            projection_start = max(continuing_after, regimen.start_at)
        total += _projected_regimen_daily_use(
            session,
            regimen,
            selected_plan,
            graph,
            medication.canonical_unit,
            projection_start,
            occurrence_budget=occurrence_budget,
        )
    return total


def _rule_needs_unbounded_tail(regimen: Regimen, rule: Any) -> bool:
    """Whether a scheduled rule has no eventual effective-period boundary."""

    if isinstance(rule, PrnScheduleRuleV2):
        return False
    if regimen.end_at is not None or regimen.stopped_at is not None:
        return False
    if isinstance(rule, ElapsedScheduleRuleV2):
        return True
    assert isinstance(rule, CalendarScheduleRuleV2 | RelativeScheduleRuleV2)
    return rule.active_until is None and rule.recurrence.kind != "specific_dates"


def _bounded_rule_projection_end(regimen: Regimen, rule: Any) -> datetime | None:
    """Exclusive instant after the last possible occurrence of a finite rule."""

    if isinstance(rule, PrnScheduleRuleV2):
        return None
    boundaries = [item for item in (regimen.end_at, regimen.stopped_at) if item is not None]
    if boundaries:
        return min(boundaries)
    if isinstance(rule, ElapsedScheduleRuleV2):
        return None
    assert isinstance(rule, CalendarScheduleRuleV2 | RelativeScheduleRuleV2)
    last_date = rule.active_until
    if rule.recurrence.kind == "specific_dates":
        candidates = set(rule.recurrence.specific_dates) | set(rule.included_dates)
        if rule.active_from is not None:
            candidates = {item for item in candidates if item >= rule.active_from}
        if rule.active_until is not None:
            candidates = {item for item in candidates if item <= rule.active_until}
        candidates -= set(rule.excluded_dates)
        if not candidates:
            return None
        last_date = max(candidates)
    if last_date is None:
        return None
    # Three UTC days cover every IANA offset plus a relative rule's allowed
    # +/-24-hour routine offset. The generator still applies the exact local
    # active_until and regimen boundaries before emitting an occurrence.
    return datetime.combine(last_date, time.min, tzinfo=UTC) + timedelta(days=3)


def _scheduled_consumption_events(
    session: Session,
    household_id: UUID,
    medication: Medication,
    *,
    profile_ids: set[UUID] | None,
    now: datetime,
) -> tuple[
    list[tuple[datetime, Decimal]],
    bool,
    tuple[tuple[datetime, Decimal], ...],
]:
    """The medication's actual dose timeline over the forecast horizon, for
    simulating runout against the real schedule instead of a flat average.

    Also reports whether any contributing regimen's schedule still has
    occurrences past that horizon and the activation time and rate of each
    unbounded tail. A schedule that has genuinely finished within it --
    specific dates, a taper, an ``active_until`` -- is not mistaken for
    one merely cut off by it.
    """

    if profile_ids is not None and not profile_ids:
        return [], False, ()
    window_end = now + timedelta(days=_FORECAST_HORIZON_DAYS)
    statement = select(Regimen).where(
        Regimen.household_id == household_id,
        Regimen.medication_id == medication.id,
        Regimen.status == "active",
    )
    if profile_ids is not None:
        statement = statement.where(Regimen.profile_id.in_(profile_ids))
    graph = conversion_graph(medication)
    events: list[tuple[datetime, Decimal]] = []
    occurrence_budget = [_FORECAST_OCCURRENCE_BUDGET]
    continues_beyond_horizon = False
    tail_contributions: list[tuple[datetime, Decimal]] = []
    for regimen in session.scalars(statement):
        plan = parse_schedule_plan(regimen.schedule_rule)
        events.extend(
            _regimen_consumption_events(
                session, regimen, plan, graph, medication.canonical_unit, now, window_end,
                exclude_resolved=True,
                occurrence_budget=occurrence_budget,
            )
        )
        unbounded_rules = []
        bounded_rules = []
        bounded_end: datetime | None = None
        for rule in plan.rules:
            if _rule_needs_unbounded_tail(regimen, rule):
                continues_beyond_horizon = True
                unbounded_rules.append(rule)
                continue
            rule_end = _bounded_rule_projection_end(regimen, rule)
            if rule_end is not None and rule_end > window_end:
                bounded_rules.append(rule)
                bounded_end = max(bounded_end or rule_end, rule_end)
        if unbounded_rules:
            activation_at = max(window_end, regimen.start_at)
            rate = _projected_regimen_daily_use(
                session,
                regimen,
                plan.model_copy(update={"rules": unbounded_rules}),
                graph,
                medication.canonical_unit,
                activation_at,
                occurrence_budget=occurrence_budget,
            )
            if rate > 0:
                tail_contributions.append((activation_at, rate))
        if bounded_rules and bounded_end is not None:
            events.extend(
                _regimen_consumption_events(
                    session,
                    regimen,
                    plan.model_copy(update={"rules": bounded_rules}),
                    graph,
                    medication.canonical_unit,
                    window_end,
                    bounded_end,
                    exclude_resolved=True,
                    occurrence_budget=occurrence_budget,
                )
            )
    events.sort(key=lambda item: item[0])
    tail_contributions.sort(key=lambda item: item[0])
    return events, continues_beyond_horizon, tuple(tail_contributions)


def _forecastability(
    session: Session,
    household_id: UUID,
    medication_id: UUID,
    daily: Decimal,
    profile_ids: set[UUID] | None,
    moment: datetime,
    has_future_scheduled: bool,
) -> str:
    statement = select(Regimen).where(
        Regimen.household_id == household_id,
        Regimen.medication_id == medication_id,
        Regimen.status == "active",
    )
    if profile_ids is not None:
        statement = statement.where(Regimen.profile_id.in_(profile_ids))
    # A finite regimen keeps its stored status of "active" until someone
    # explicitly stops it, even after its end_at has passed. Its PRN
    # uncertainty (or scheduled load) must not linger in the forecast
    # forever just because nobody has stopped the row yet.
    plans = [
        parse_schedule_plan(item.schedule_rule)
        for item in session.scalars(statement)
        if all(
            boundary is None or boundary > moment
            for boundary in (item.end_at, item.stopped_at)
        )
    ]
    has_prn = any(
        isinstance(rule, PrnScheduleRuleV2)
        for plan in plans
        for rule in plan.rules
    )
    has_scheduled = any(
        not isinstance(rule, PrnScheduleRuleV2)
        for plan in plans
        for rule in plan.rules
    )
    if has_prn and has_scheduled:
        return "scheduled_only_prn_excluded"
    if has_prn:
        return "prn_not_deterministically_forecastable"
    if daily == 0 and not has_future_scheduled:
        return "no_scheduled_consumption"
    return "deterministic_schedule"


def household_zone(household: Household) -> ZoneInfo:
    """The household's configured timezone, or a deterministic failure.

    The pre-upgrade setup endpoint accepted any string here, so an existing
    installation can carry a value this build cannot resolve -- a zone dropped
    from the tz database, or simply a typo nobody validated. Falling back to
    UTC would silently restate every projected dose time in an installation
    whose whole purpose is an accurate medication record, so the stored value
    is left exactly as it is and the caller is told what a manager must repair.
    """

    try:
        return ZoneInfo(household.default_timezone)
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise ServiceError(
            f"the household timezone {household.default_timezone!r} is not a known "
            "IANA timezone; a manager must set a valid household timezone before "
            "schedules and inventory forecasts can be computed",
            status_code=409,
        ) from error


def forecast_medication(
    session: Session,
    household_id: UUID,
    medication: Medication,
    *,
    expiry_warning_days: int = 30,
    as_of: datetime | None = None,
    profile_ids: set[UUID] | None = None,
) -> dict[str, Any]:
    household = session.get(Household, household_id)
    if household is None:
        raise ServiceError("household not found", status_code=404)
    moment = (as_of or datetime.now(UTC)).astimezone(household_zone(household))
    lots = list(
        session.scalars(
            select(StockLot).where(
                StockLot.household_id == household_id,
                StockLot.medication_id == medication.id,
            )
        )
    )
    domain_lots = [
        DomainStockLot(
            lot_id=lot.id,
            quantity=lot.quantity,
            unit=lot.canonical_unit,
            expires_on=lot.expires_on,
            acquired_on=lot.acquired_on,
        )
        for lot in lots
    ]
    daily = projected_daily_use(
        session, household_id, medication.id, profile_ids=profile_ids, as_of=moment
    )
    horizon_end = moment + timedelta(days=_FORECAST_HORIZON_DAYS)
    (
        scheduled_consumption,
        schedule_continues_beyond_events,
        tail_contributions,
    ) = _scheduled_consumption_events(
        session, household_id, medication, profile_ids=profile_ids, now=moment
    )
    forecastability = _forecastability(
        session,
        household_id,
        medication.id,
        daily,
        profile_ids,
        moment,
        bool(scheduled_consumption) or schedule_continues_beyond_events,
    )

    try:
        result = forecast_runout(
            domain_lots,
            daily,
            medication.canonical_unit,
            conversion_graph(medication),
            as_of=moment,
            expiry_warning_days=expiry_warning_days,
            scheduled_consumption=scheduled_consumption,
            schedule_continues_beyond_events=schedule_continues_beyond_events,
            post_horizon_daily_use_contributions=tail_contributions,
            scheduled_horizon_end=horizon_end,
        )
    except ValueError as error:
        raise ServiceError(str(error)) from error

    return {
        "medication_id": medication.id,
        "usable_quantity": result.usable_quantity,
        "unit": result.unit,
        "projected_daily_use": result.projected_daily_use,
        "days_remaining": result.days_remaining,
        "projected_runout_at": result.projected_runout_at,
        "expired_lot_ids": list(result.expired_lot_ids),
        "expiring_lot_ids": list(result.expiring_lot_ids),
        "forecastability": forecastability,
        "schedule_horizon_days": 90,
        "disclaimer": NOT_MEDICAL_ADVICE,
    }


def record_audit(
    session: Session,
    household_id: UUID,
    actor_account_id: UUID | None,
    event_type: str,
    target_type: str | None = None,
    target_id: UUID | None = None,
    details: dict[str, Any] | None = None,
    *,
    security_mandatory: bool = False,
) -> None:
    session.add(
        AuditEvent(
            household_id=household_id,
            actor_account_id=actor_account_id,
            event_type=event_type,
            target_type=target_type,
            target_id=target_id,
            security_mandatory=security_mandatory,
            details=details or {},
        )
    )
