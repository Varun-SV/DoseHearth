"""Request-scoped schedule projection helpers for explicit travel context.

The core scheduling service intentionally requires explicit travel context for
``travel_local`` fixed regimens. Travel-zone changes are not inferred from a
transient device clock setting. A verified travel zone is always bound to one
explicit profile so a multi-profile request can never project several people
through the same travel context accidentally.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from dosehearth.models import Regimen, TravelContext
from dosehearth.services import (
    ScheduledDose,
    _events_by_occurrence,
    _reminder_states_by_occurrence,
    _states_by_occurrence,
    _status_for,
    occurrences_for_regimen,
    parse_reminder_policy,
    parse_schedule_plan,
)


def _project_regimens(
    session: Session,
    household_id: UUID,
    regimens: list[Regimen],
    window_start: datetime,
    window_end: datetime,
    *,
    travel_timezone: str | None = None,
    now: datetime | None = None,
) -> list[ScheduledDose]:
    if not regimens:
        return []

    moment = now or datetime.now(UTC)
    events_by_occurrence = _events_by_occurrence(session, household_id, regimens)
    states_by_occurrence = _states_by_occurrence(session, household_id, regimens)
    reminder_states_by_occurrence = _reminder_states_by_occurrence(
        session, household_id, regimens
    )
    scheduled: list[ScheduledDose] = []
    for regimen in regimens:
        plan = parse_schedule_plan(regimen.schedule_rule)
        for occurrence in occurrences_for_regimen(
            session,
            regimen,
            window_start,
            window_end,
            travel_timezone=travel_timezone,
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


def build_schedule_with_travel_timezone(
    session: Session,
    household_id: UUID,
    window_start: datetime,
    window_end: datetime,
    *,
    travel_timezone: str,
    profile_id: UUID,
    now: datetime | None = None,
) -> list[ScheduledDose]:
    """Build one profile's schedule using its explicitly verified travel zone."""

    regimens = list(
        session.scalars(
            select(Regimen).where(
                Regimen.household_id == household_id,
                Regimen.profile_id == profile_id,
                Regimen.start_at < window_end,
                or_(Regimen.end_at.is_(None), Regimen.end_at > window_start),
                or_(Regimen.stopped_at.is_(None), Regimen.stopped_at > window_start),
            )
        )
    )
    return _project_regimens(
        session,
        household_id,
        regimens,
        window_start,
        window_end,
        travel_timezone=travel_timezone,
        now=now,
    )


def build_schedule_omitting_unresolved_travel_local(
    session: Session,
    household_id: UUID,
    window_start: datetime,
    window_end: datetime,
    *,
    profile_id: UUID | None = None,
    profile_ids: set[UUID] | None = None,
    now: datetime | None = None,
) -> list[ScheduledDose]:
    """Project schedules that do not require missing travel context.

    This is used only by read-only surfaces that explicitly opt into a partial
    Today projection. A ``travel_local`` regimen is omitted only when its
    profile has no verified travel context covering this window at all --
    its current wall-clock zone is then genuinely unknown. A profile with a
    persisted, applicable ``TravelContext`` is resolved the normal way, the
    same as every other schedule surface; home and elapsed schedules remain
    visible either way, including schedules belonging to the same profile.
    """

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

    candidates = list(session.scalars(statement))
    travel_local_profile_ids = {
        regimen.profile_id
        for regimen in candidates
        if regimen.timezone_behavior == "travel_local"
    }
    resolved_profile_ids: set[UUID] = set()
    if travel_local_profile_ids:
        resolved_profile_ids = set(
            session.scalars(
                select(TravelContext.profile_id)
                .where(
                    TravelContext.household_id == household_id,
                    TravelContext.profile_id.in_(travel_local_profile_ids),
                    TravelContext.effective_from < window_end,
                    or_(
                        TravelContext.effective_until.is_(None),
                        TravelContext.effective_until > window_start,
                    ),
                )
                .distinct()
            )
        )
    regimens = [
        regimen
        for regimen in candidates
        if regimen.timezone_behavior != "travel_local"
        or regimen.profile_id in resolved_profile_ids
    ]
    return _project_regimens(
        session,
        household_id,
        regimens,
        window_start,
        window_end,
        now=now,
    )
