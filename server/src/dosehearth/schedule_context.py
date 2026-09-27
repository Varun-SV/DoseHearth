"""Request-scoped schedule projection helpers for explicit travel context.

The core scheduling service intentionally requires explicit travel context for
``travel_local`` fixed regimens. Travel-zone changes are not inferred from a
transient device clock setting. A verified travel zone is always bound to one
explicit profile so a multi-profile request can never project several people
through the same travel context accidentally.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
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


def _verified_travel_occurrences(
    session: Session,
    regimen: Regimen,
    window_start: datetime,
    window_end: datetime,
    *,
    now: datetime,
):
    """Project only the parts of a travel-local regimen covered by verified context.

    ``omit_unresolved_travel_local`` is intentionally different from the normal
    schedule projection. Normal reads fall back to the home timezone outside a
    persisted travel context; omit mode must instead leave those uncovered gaps
    out while retaining any segments whose travel timezone has been verified.
    """

    padded_start = window_start - timedelta(days=2)
    padded_end = window_end + timedelta(days=2)
    contexts = list(
        session.scalars(
            select(TravelContext)
            .where(
                TravelContext.household_id == regimen.household_id,
                TravelContext.profile_id == regimen.profile_id,
                TravelContext.effective_from < padded_end,
                or_(
                    TravelContext.effective_until.is_(None),
                    TravelContext.effective_until > padded_start,
                ),
            )
            .order_by(TravelContext.effective_from)
        )
    )
    by_id = {}
    for context in contexts:
        segment_start = max(padded_start, context.effective_from)
        segment_end = min(padded_end, context.effective_until or padded_end)
        if segment_start >= segment_end:
            continue
        for occurrence in occurrences_for_regimen(
            session,
            regimen,
            segment_start,
            segment_end,
            travel_timezone=context.timezone,
            now=now,
        ):
            by_id.setdefault(occurrence.occurrence_id, occurrence)

    # An eastward jump between *contiguous verified* contexts can make one
    # nominal local slot land after the previous segment in its old zone and
    # before the next segment in its new zone. Reconcile only that provable
    # boundary case. Do not apply the ordinary home-zone fallback here: doing
    # so would turn an arbitrary mid-trip or uncovered gap into a misleading
    # verified occurrence.
    for previous, following in zip(contexts, contexts[1:], strict=False):
        boundary = previous.effective_until
        if (
            boundary is None
            or boundary != following.effective_from
            or previous.timezone == following.timezone
        ):
            continue
        prior_candidates = {
            item.occurrence_id: item
            for item in occurrences_for_regimen(
                session, regimen, padded_start, padded_end,
                travel_timezone=previous.timezone, now=now,
            )
        }
        following_candidates = {
            item.occurrence_id: item
            for item in occurrences_for_regimen(
                session, regimen, padded_start, padded_end,
                travel_timezone=following.timezone, now=now,
            )
        }
        for occurrence_id, prior in prior_candidates.items():
            later = following_candidates.get(occurrence_id)
            if (
                occurrence_id in by_id
                or later is None
                or prior.scheduled_at < boundary
                or later.scheduled_at >= boundary
            ):
                continue
            # The retained old-zone instant must fall inside the directly
            # following context, not merely any later verified interval.  If
            # that context ended first, this is an unresolved gap rather than
            # a boundary reconciliation.
            if (
                following.effective_from <= prior.scheduled_at
                and (
                    following.effective_until is None
                    or prior.scheduled_at < following.effective_until
                )
            ):
                by_id[occurrence_id] = prior
    return sorted(
        (item for item in by_id.values() if window_start <= item.scheduled_at < window_end),
        key=lambda item: (item.scheduled_at, str(item.rule_id)),
    )


def _project_regimens(
    session: Session,
    household_id: UUID,
    regimens: list[Regimen],
    window_start: datetime,
    window_end: datetime,
    *,
    travel_timezone: str | None = None,
    verified_travel_only: bool = False,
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
        if verified_travel_only and regimen.timezone_behavior == "travel_local":
            occurrences = _verified_travel_occurrences(
                session,
                regimen,
                window_start,
                window_end,
                now=moment,
            )
        else:
            occurrences = occurrences_for_regimen(
                session,
                regimen,
                window_start,
                window_end,
                travel_timezone=travel_timezone,
                now=moment,
            )
        for occurrence in occurrences:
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
    """Project schedules while omitting only unresolved travel-local gaps.

    This is used only by read-only surfaces that explicitly opt into a partial
    Today projection. Home and elapsed schedules are always projected. A
    ``travel_local`` regimen is included only for intervals covered by a
    persisted, verified ``TravelContext``; uncovered intervals are omitted
    rather than silently interpreted in the home timezone, so a profile with
    no applicable travel context at all yields no occurrences for that
    regimen, while one with a partially-covered window still surfaces the
    covered segment.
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

    regimens = list(session.scalars(statement))
    return _project_regimens(
        session,
        household_id,
        regimens,
        window_start,
        window_end,
        verified_travel_only=True,
        now=now,
    )