"""Request-scoped schedule projection when a verified travel zone is supplied.

The core scheduling service intentionally requires explicit travel context for
``travel_local`` fixed regimens. Travel-zone changes are not inferred from a
transient device clock setting. This helper mirrors the normal stored-regimen
projection while threading a caller-supplied, verified IANA zone through the
pure occurrence generator.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from dosehearth.models import Regimen
from dosehearth.services import (
    ScheduledDose,
    _events_by_occurrence,
    _status_for,
    occurrences_for_regimen,
)


def build_schedule_with_travel_timezone(
    session: Session,
    household_id: UUID,
    window_start: datetime,
    window_end: datetime,
    *,
    travel_timezone: str,
    profile_id: UUID | None = None,
    profile_ids: set[UUID] | None = None,
    now: datetime | None = None,
) -> list[ScheduledDose]:
    """Build a schedule using an explicitly verified current travel zone."""

    moment = now or datetime.now(UTC)
    statement = select(Regimen).where(
        Regimen.household_id == household_id,
        Regimen.status == "active",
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
    scheduled: list[ScheduledDose] = []
    for regimen in regimens:
        for occurrence in occurrences_for_regimen(
            regimen,
            window_start,
            window_end,
            travel_timezone=travel_timezone,
        ):
            event = events_by_occurrence.get(occurrence.occurrence_id)
            scheduled.append(
                ScheduledDose(
                    occurrence=occurrence,
                    regimen=regimen,
                    profile=regimen.profile,
                    medication=regimen.medication,
                    status=_status_for(occurrence, event, moment),
                    recorded_action=event.action if event else None,
                    recorded_at=event.recorded_at if event else None,
                )
            )

    scheduled.sort(key=lambda item: (item.occurrence.scheduled_at, item.profile.display_name))
    return scheduled
