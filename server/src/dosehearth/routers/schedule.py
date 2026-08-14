"""Schedule projection over stored regimens."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from dosehearth.access import accessible_profile_ids, require_profile_access
from dosehearth.auth import CurrentPrincipal
from dosehearth.db import get_db
from dosehearth.domain.scheduling import (
    generate_fixed_occurrences,
    generate_interval_occurrences,
)
from dosehearth.schedule_context import (
    build_schedule_omitting_unresolved_travel_local,
    build_schedule_with_travel_timezone,
)
from dosehearth.schemas import (
    FixedScheduleRule,
    IntervalScheduleRule,
    OccurrenceResponse,
    PrnScheduleRule,
    ScheduledDoseResponse,
    SchedulePreviewRequest,
)
from dosehearth.services import ScheduledDose, ServiceError, build_schedule

router = APIRouter(prefix="/api/v1/schedule", tags=["scheduling"])

MAX_WINDOW = timedelta(days=62)
PREVIEW_REGIMEN_ID = UUID("00000000-0000-0000-0000-000000000001")


def _to_response(item: ScheduledDose) -> ScheduledDoseResponse:
    return ScheduledDoseResponse(
        occurrence_id=item.occurrence.occurrence_id,
        regimen_id=item.regimen.id,
        profile_id=item.profile.id,
        profile_name=item.profile.display_name,
        medication_id=item.medication.id,
        medication_wording=item.medication.exact_wording,
        scheduled_at=item.occurrence.scheduled_at,
        nominal_local=item.occurrence.nominal_local,
        timezone=item.occurrence.timezone,
        dose_quantity=item.regimen.dose_quantity,
        dose_unit=item.regimen.dose_unit,
        status=item.status,  # type: ignore[arg-type]
        recorded_action=item.recorded_action,
        recorded_at=item.recorded_at,
    )


def _stored_schedule(
    session: Session,
    principal: CurrentPrincipal,
    window_start: datetime,
    window_end: datetime,
    *,
    profile_id: UUID | None,
    profile_ids: set[UUID] | None,
    travel_timezone: str | None,
    omit_unresolved_travel_local: bool = False,
    now: datetime | None = None,
) -> list[ScheduledDose]:
    if travel_timezone is None:
        if omit_unresolved_travel_local:
            return build_schedule_omitting_unresolved_travel_local(
                session,
                principal.household_id,
                window_start,
                window_end,
                profile_id=profile_id,
                profile_ids=profile_ids,
                now=now,
            )
        return build_schedule(
            session,
            principal.household_id,
            window_start,
            window_end,
            profile_id=profile_id,
            profile_ids=profile_ids,
            now=now,
        )
    if profile_id is None:
        raise ServiceError(
            "profile_id is required when travel_timezone is supplied",
            status_code=422,
        )
    return build_schedule_with_travel_timezone(
        session,
        principal.household_id,
        window_start,
        window_end,
        profile_id=profile_id,
        travel_timezone=travel_timezone,
        now=now,
    )


@router.get("", response_model=list[ScheduledDoseResponse])
def get_schedule(
    principal: CurrentPrincipal,
    window_start: datetime = Query(...),
    window_end: datetime = Query(...),
    profile_id: UUID | None = None,
    travel_timezone: str | None = Query(default=None, min_length=1, max_length=64),
    session: Session = Depends(get_db),
) -> list[ScheduledDoseResponse]:
    if window_end <= window_start:
        raise HTTPException(status_code=422, detail="window_end must be after window_start")
    if window_end - window_start > MAX_WINDOW:
        raise HTTPException(status_code=422, detail=f"window cannot exceed {MAX_WINDOW.days} days")
    try:
        if profile_id is not None:
            require_profile_access(session, principal, profile_id)
            scope = None
        else:
            scope = accessible_profile_ids(session, principal)
        scheduled = _stored_schedule(
            session,
            principal,
            window_start,
            window_end,
            profile_id=profile_id,
            profile_ids=scope,
            travel_timezone=travel_timezone,
        )
    except ServiceError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    return [_to_response(item) for item in scheduled]


@router.post("/preview", response_model=list[OccurrenceResponse])
def preview(
    payload: SchedulePreviewRequest,
    principal: CurrentPrincipal,
) -> list[OccurrenceResponse]:
    """Expand a candidate rule without saving anything."""

    if payload.window_end <= payload.window_start:
        raise HTTPException(status_code=422, detail="window_end must be after window_start")
    if payload.window_end - payload.window_start > MAX_WINDOW:
        raise HTTPException(status_code=422, detail=f"window cannot exceed {MAX_WINDOW.days} days")

    rule = payload.schedule_rule
    if isinstance(rule, PrnScheduleRule):
        return []

    preview_id = PREVIEW_REGIMEN_ID
    try:
        if isinstance(rule, FixedScheduleRule):
            occurrences = generate_fixed_occurrences(
                preview_id,
                rule.to_domain(preview_id, payload.home_timezone, payload.timezone_behavior),
                payload.window_start,
                payload.window_end,
                travel_timezone=payload.travel_timezone,
            )
        else:
            assert isinstance(rule, IntervalScheduleRule)
            occurrences = generate_interval_occurrences(
                preview_id, rule.to_domain(preview_id), payload.window_start, payload.window_end
            )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    return [
        OccurrenceResponse(
            occurrence_id=item.occurrence_id,
            scheduled_at=item.scheduled_at,
            nominal_local=item.nominal_local,
            timezone=item.timezone,
        )
        for item in occurrences
    ]


@router.get("/today", response_model=list[ScheduledDoseResponse])
def get_today(
    principal: CurrentPrincipal,
    profile_id: UUID | None = None,
    travel_timezone: str | None = Query(default=None, min_length=1, max_length=64),
    omit_unresolved_travel_local: bool = False,
    session: Session = Depends(get_db),
) -> list[ScheduledDoseResponse]:
    """Return the rolling dashboard window.

    ``travel_timezone`` must come from verified travel context and is valid only
    for the explicitly selected ``profile_id``. A household-wide request cannot
    safely apply one travel zone to several profiles.

    Read-only clients may explicitly request ``omit_unresolved_travel_local``.
    In that mode only fixed travel-local regimens lacking verified context are
    omitted; home and elapsed schedules remain visible and no timezone is
    inferred for the omitted regimens.
    """

    now = datetime.now(UTC)
    try:
        if profile_id is not None:
            require_profile_access(session, principal, profile_id)
            scope = None
        else:
            scope = accessible_profile_ids(session, principal)
        scheduled = _stored_schedule(
            session,
            principal,
            now - timedelta(hours=12),
            now + timedelta(hours=24),
            profile_id=profile_id,
            profile_ids=scope,
            travel_timezone=travel_timezone,
            omit_unresolved_travel_local=omit_unresolved_travel_local,
            now=now,
        )
    except ServiceError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    return [_to_response(item) for item in scheduled]
