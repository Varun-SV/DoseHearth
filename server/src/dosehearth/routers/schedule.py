"""Schedule projection over stored regimens."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AwareDatetime
from sqlalchemy.orm import Session

from dosehearth.access import (
    accessible_profile_ids_for_capability,
    require_profile_capability,
)
from dosehearth.auth import CurrentPrincipal
from dosehearth.db import get_db
from dosehearth.domain.scheduling import (
    generate_calendar_occurrences,
    generate_fixed_occurrences,
    generate_interval_occurrences,
    generate_relative_occurrences,
)
from dosehearth.schedule_context import (
    build_schedule_omitting_unresolved_travel_local,
    build_schedule_with_travel_timezone,
)
from dosehearth.schemas import (
    CalendarScheduleRuleV2,
    ElapsedScheduleRuleV2,
    FixedScheduleRule,
    IntervalScheduleRule,
    OccurrenceResponse,
    PrnScheduleRule,
    PrnScheduleRuleV2,
    RelativeScheduleRuleV2,
    ScheduledDoseResponse,
    SchedulePreviewRequest,
)
from dosehearth.services import (
    ScheduledDose,
    ServiceError,
    build_schedule,
    load_routine_anchor,
)

router = APIRouter(prefix="/api/v1/schedule", tags=["scheduling"])

MAX_WINDOW = timedelta(days=62)
PREVIEW_REGIMEN_ID = UUID("00000000-0000-0000-0000-000000000001")


def _to_response(item: ScheduledDose) -> ScheduledDoseResponse:
    return ScheduledDoseResponse(
        allowed_actions=item.regimen.allowed_actions,
        occurrence_id=item.occurrence.occurrence_id,
        rule_id=item.occurrence.rule_id,
        dose_variant_id=item.dose_variant.variant_id,
        dose_variant_label=item.dose_variant.label,
        regimen_id=item.regimen.id,
        profile_id=item.profile.id,
        profile_name=item.profile.display_name,
        medication_id=item.medication.id,
        medication_wording=item.medication.exact_wording,
        scheduled_at=item.occurrence.scheduled_at,
        nominal_local=item.occurrence.nominal_local,
        nominal_slot=item.occurrence.nominal_slot,
        timezone=item.occurrence.timezone,
        prescribed_quantity=item.dose_variant.prescribed_quantity,
        prescribed_unit=item.dose_variant.prescribed_unit,
        inventory_quantity=item.dose_variant.inventory_quantity,
        inventory_unit=item.dose_variant.inventory_unit,
        dose_quantity=item.dose_variant.prescribed_quantity,
        dose_unit=item.dose_variant.prescribed_unit,
        status=item.status,  # type: ignore[arg-type]
        recorded_action=item.recorded_action,
        recorded_at=item.recorded_at,
        resolution_revision=item.resolution_revision,
        inventory_status=item.inventory_status,
        reminder_policy=item.regimen.reminder_policy,
        reminder_status=item.reminder_status,
        reminder_revision=item.reminder_revision,
        reminder_re_alert_count=item.reminder_re_alert_count,
        reminder_next_alert_at=item.reminder_next_alert_at,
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
    window_start: AwareDatetime = Query(...),
    window_end: AwareDatetime = Query(...),
    profile_id: UUID | None = None,
    travel_timezone: str | None = Query(default=None, min_length=1, max_length=64),
    omit_unresolved_travel_local: bool = False,
    session: Session = Depends(get_db),
) -> list[ScheduledDoseResponse]:
    if window_end <= window_start:
        raise HTTPException(status_code=422, detail="window_end must be after window_start")
    if window_end - window_start > MAX_WINDOW:
        raise HTTPException(status_code=422, detail=f"window cannot exceed {MAX_WINDOW.days} days")
    try:
        if profile_id is not None:
            require_profile_capability(
                session,
                principal,
                profile_id,
                action="view_schedule",
                category="medications",
            )
            scope = None
        else:
            scope = accessible_profile_ids_for_capability(
                session, principal, action="view_schedule", category="medications"
            )
        scheduled = _stored_schedule(
            session,
            principal,
            window_start,
            window_end,
            profile_id=profile_id,
            profile_ids=scope,
            travel_timezone=travel_timezone,
            omit_unresolved_travel_local=omit_unresolved_travel_local,
        )
    except ServiceError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    return [_to_response(item) for item in scheduled]


@router.post("/preview", response_model=list[OccurrenceResponse])
def preview(
    payload: SchedulePreviewRequest,
    principal: CurrentPrincipal,
    session: Session = Depends(get_db),
) -> list[OccurrenceResponse]:
    """Expand a candidate rule without saving anything."""

    if payload.window_end <= payload.window_start:
        raise HTTPException(status_code=422, detail="window_end must be after window_start")
    if payload.window_end - payload.window_start > MAX_WINDOW:
        raise HTTPException(status_code=422, detail=f"window cannot exceed {MAX_WINDOW.days} days")

    preview_id = PREVIEW_REGIMEN_ID
    # A stable instant, not omitted: an omitted `now` makes time_on() always
    # fall back to the planned/override time, which would make the preview
    # permanently blind to a same-day actual event even though the schedule
    # retimes against it the moment it's saved and read live -- silently
    # changing what the manager just reviewed.
    preview_now = datetime.now(UTC)
    try:
        preview_travel_timezone = payload.travel_timezone
        if payload.timezone_behavior == "travel_local" and preview_travel_timezone is None:
            # Before an explicit travel context exists, a travel-local regimen
            # follows its home zone. The travel-impact preview separately shows
            # how a proposed context would move those occurrences.
            preview_travel_timezone = payload.home_timezone
        if payload.schedule is not None:
            # PRN rules have no timezone behavior and generate no timed
            # occurrences, so they are exempt here too -- matching
            # RegimenCreate's validator, which this preview mirrors.
            if payload.timezone_behavior == "elapsed" and any(
                rule.kind not in {"elapsed_interval", "prn"} for rule in payload.schedule.rules
            ):
                raise ValueError(
                    "elapsed timezone behavior only supports elapsed interval rules"
                )
            if payload.timezone_behavior != "elapsed" and any(
                rule.kind == "elapsed_interval" for rule in payload.schedule.rules
            ):
                raise ValueError("elapsed interval rules require elapsed timezone behavior")
            relative_rules = [
                rule
                for rule in payload.schedule.rules
                if isinstance(rule, RelativeScheduleRuleV2)
            ]
            if relative_rules and payload.profile_id is None:
                raise ValueError("profile_id is required to preview relative rules")
            if payload.profile_id is not None:
                require_profile_capability(
                    session,
                    principal,
                    payload.profile_id,
                    action="view_schedule",
                    category="medications",
                )

            occurrences = []
            for rule in payload.schedule.rules:
                if isinstance(rule, PrnScheduleRuleV2):
                    continue
                if isinstance(rule, CalendarScheduleRuleV2):
                    occurrences.extend(
                        generate_calendar_occurrences(
                            preview_id,
                            rule.to_domain(
                                payload.home_timezone, payload.timezone_behavior
                            ),
                            payload.window_start,
                            payload.window_end,
                            travel_timezone=preview_travel_timezone,
                        )
                    )
                elif isinstance(rule, RelativeScheduleRuleV2):
                    assert payload.profile_id is not None
                    occurrences.extend(
                        generate_relative_occurrences(
                            preview_id,
                            rule.to_domain(
                                payload.home_timezone, payload.timezone_behavior
                            ),
                            load_routine_anchor(
                                session,
                                principal.household_id,
                                payload.profile_id,
                                rule,
                            ),
                            payload.window_start,
                            payload.window_end,
                            travel_timezone=preview_travel_timezone,
                            now=preview_now,
                        )
                    )
                else:
                    assert isinstance(rule, ElapsedScheduleRuleV2)
                    occurrences.extend(
                        generate_interval_occurrences(
                            preview_id,
                            rule.to_domain(),
                            payload.window_start,
                            payload.window_end,
                        )
                    )
            occurrences.sort(key=lambda item: (item.scheduled_at, str(item.rule_id)))
        else:
            rule = payload.schedule_rule
            if isinstance(rule, PrnScheduleRule):
                return []
            if isinstance(rule, FixedScheduleRule):
                occurrences = generate_fixed_occurrences(
                    preview_id,
                    rule.to_domain(
                        preview_id,
                        payload.home_timezone,
                        payload.timezone_behavior,
                    ),
                    payload.window_start,
                    payload.window_end,
                    travel_timezone=preview_travel_timezone,
                )
            else:
                assert isinstance(rule, IntervalScheduleRule)
                occurrences = generate_interval_occurrences(
                    preview_id,
                    rule.to_domain(preview_id),
                    payload.window_start,
                    payload.window_end,
                )
    except ServiceError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    return [
        OccurrenceResponse(
            occurrence_id=item.occurrence_id,
            rule_id=item.rule_id,
            dose_variant_id=(
                UUID(item.dose_variant) if item.dose_variant != "default" else None
            ),
            scheduled_at=item.scheduled_at,
            nominal_local=item.nominal_local,
            nominal_slot=item.nominal_slot,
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
    In that mode unresolved travel-local intervals are omitted while any
    segments covered by persisted verified travel context remain visible.
    """

    now = datetime.now(UTC)
    try:
        if profile_id is not None:
            require_profile_capability(
                session,
                principal,
                profile_id,
                action="view_schedule",
                category="medications",
            )
            scope = None
        else:
            scope = accessible_profile_ids_for_capability(
                session, principal, action="view_schedule", category="medications"
            )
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