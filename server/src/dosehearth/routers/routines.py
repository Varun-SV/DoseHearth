"""Planned profile routines and observed meal/bedtime/custom events."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from dosehearth.access import (
    accessible_profile_ids_for_capability,
    require_profile_capability,
)
from dosehearth.auth import CurrentPrincipal, RequireCaregiver, RequireManager
from dosehearth.db import get_db
from dosehearth.models import (
    Household,
    OccurrenceState,
    Regimen,
    RoutineAnchor,
    RoutineAnchorOverride,
    RoutineEvent,
)
from dosehearth.routers.household import _get_profile, lock_profile
from dosehearth.schemas import (
    RelativeScheduleRuleV2,
    RoutineAnchorCreate,
    RoutineAnchorOverrideResponse,
    RoutineAnchorOverrideUpsert,
    RoutineAnchorResponse,
    RoutineEventCreate,
    RoutineEventResponse,
)
from dosehearth.services import occurrences_for_regimen, parse_schedule_plan, record_audit

router = APIRouter(prefix="/api/v1/routines", tags=["routines"])


def _get_anchor(session: Session, household_id: UUID, anchor_id: UUID) -> RoutineAnchor:
    anchor = session.scalar(
        select(RoutineAnchor).where(
            RoutineAnchor.id == anchor_id,
            RoutineAnchor.household_id == household_id,
        )
    )
    if anchor is None:
        raise HTTPException(status_code=404, detail="routine anchor not found")
    return anchor


def lock_anchor(session: Session, household_id: UUID, anchor_id: UUID) -> None:
    """Serialize writes that depend on an anchor's current state.

    PostgreSQL locks the anchor row. SQLite ignores FOR UPDATE, so make a
    no-op update before any anchor/profile/schedule read; this reserves its
    single writer and turns a stale concurrent writer into a clean conflict.
    """

    try:
        if session.get_bind().dialect.name == "sqlite":
            result = session.execute(
                update(RoutineAnchor)
                .where(
                    RoutineAnchor.id == anchor_id,
                    RoutineAnchor.household_id == household_id,
                )
                .values(archived_at=RoutineAnchor.archived_at)
            )
            if result.rowcount != 1:
                raise HTTPException(status_code=404, detail="routine anchor not found")
            return
        if session.execute(
            select(RoutineAnchor.id)
            .where(
                RoutineAnchor.id == anchor_id,
                RoutineAnchor.household_id == household_id,
            )
            .with_for_update()
        ).first() is None:
            raise HTTPException(status_code=404, detail="routine anchor not found")
    except OperationalError as error:
        raise HTTPException(
            status_code=409,
            detail="another routine update is in progress; refresh and retry",
        ) from error

@router.get("/anchors", response_model=list[RoutineAnchorResponse])
def list_anchors(
    principal: CurrentPrincipal,
    profile_id: UUID | None = None,
    include_archived: bool = False,
    session: Session = Depends(get_db),
) -> list[RoutineAnchor]:
    statement = select(RoutineAnchor).where(
        RoutineAnchor.household_id == principal.household_id
    )
    if profile_id is not None:
        require_profile_capability(
            session, principal, profile_id, action="view_schedule", category="medications"
        )
        statement = statement.where(RoutineAnchor.profile_id == profile_id)
    else:
        scope = accessible_profile_ids_for_capability(
            session, principal, action="view_schedule", category="medications"
        )
        if scope is not None:
            if not scope:
                return []
            statement = statement.where(RoutineAnchor.profile_id.in_(scope))
    if not include_archived:
        statement = statement.where(RoutineAnchor.archived_at.is_(None))
    return list(
        session.scalars(
            statement.order_by(RoutineAnchor.profile_id, RoutineAnchor.default_local_time)
        )
    )


@router.post(
    "/anchors",
    response_model=RoutineAnchorResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_anchor(
    payload: RoutineAnchorCreate,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> RoutineAnchor:
    # lock_profile already raises 404 for a profile that is not in this
    # household, and returns the archival state read under the lock, so a
    # second read here would add nothing.
    locked_archived_at = lock_profile(session, principal.household_id, payload.profile_id)
    if locked_archived_at is not None:
        raise HTTPException(status_code=409, detail="cannot add a routine to an archived profile")
    anchor = RoutineAnchor(
        household_id=principal.household_id,
        profile_id=payload.profile_id,
        label=payload.label,
        default_local_time=payload.default_local_time,
        created_by=principal.account_id,
    )
    session.add(anchor)
    session.flush()
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "routine.anchor_created",
        "routine_anchor",
        anchor.id,
        {"profile_id": str(anchor.profile_id), "label": anchor.label},
    )
    return anchor


@router.get(
    "/anchors/{anchor_id}/overrides",
    response_model=list[RoutineAnchorOverrideResponse],
)
def list_overrides(
    anchor_id: UUID,
    principal: CurrentPrincipal,
    session: Session = Depends(get_db),
) -> list[RoutineAnchorOverride]:
    anchor = _get_anchor(session, principal.household_id, anchor_id)
    require_profile_capability(
        session,
        principal,
        anchor.profile_id,
        action="view_schedule",
        category="medications",
    )
    return list(
        session.scalars(
            select(RoutineAnchorOverride)
            .where(
                RoutineAnchorOverride.household_id == principal.household_id,
                RoutineAnchorOverride.routine_anchor_id == anchor.id,
            )
            .order_by(RoutineAnchorOverride.local_date)
        )
    )


def _anchor_occurrences(
    session: Session, anchor: RoutineAnchor, center: datetime, now: datetime
) -> dict[UUID, datetime]:
    """Project every relative occurrence this anchor drives around ``center``.

    Both anchor-timing writes -- a planned override and an observed event --
    compare the same projection before and after their change, so a slot can
    only appear "moved" because of the write itself. The window covers the
    maximum one-day relative offset plus timezone displacement on either side.

    Reading it also takes the regimen serialization point ``record_dose``
    uses, so a caller that acquires this before its own write cannot have a
    concurrent resolution land between its before and after snapshots.
    """

    # Include the maximum one-day relative offset plus timezone displacement.
    result: dict[UUID, datetime] = {}
    statement = select(Regimen).where(
        Regimen.household_id == anchor.household_id,
        Regimen.profile_id == anchor.profile_id,
    ).order_by(Regimen.id)
    try:
        if session.get_bind().dialect.name == "sqlite":
            # FOR UPDATE is ignored on SQLite. This self-assignment is
            # the matching regimen serialization point used by record_dose.
            session.execute(
                update(Regimen)
                .where(
                    Regimen.household_id == anchor.household_id,
                    Regimen.profile_id == anchor.profile_id,
                )
                .values(status=Regimen.status)
            )
            regimens = session.scalars(statement.execution_options(populate_existing=True))
        else:
            regimens = session.scalars(statement.with_for_update())
    except OperationalError as error:
        raise HTTPException(
            status_code=409,
            detail="another regimen update is in progress; refresh and retry",
        ) from error
    for regimen in regimens:
        rules = {
            rule.rule_id for rule in parse_schedule_plan(regimen.schedule_rule).rules
            if isinstance(rule, RelativeScheduleRuleV2) and rule.routine_anchor_id == anchor.id
        }
        if rules:
            result.update({
                occurrence.occurrence_id: occurrence.scheduled_at
                for occurrence in occurrences_for_regimen(
                    session, regimen, center - timedelta(days=3),
                    center + timedelta(days=3), now=now
                ) if occurrence.rule_id in rules
            })
    return result


def _resolved_occurrence_ids(
    session: Session,
    household_id: UUID,
    profile_id: UUID,
    occurrence_ids: set[UUID],
) -> set[UUID]:
    """Return which of these occurrences already carry a recorded outcome.

    A caregiver may resolve a future dose early. Its stable occurrence ID must
    then be immutable too: moving or cancelling the anchor after that
    resolution would make history disagree with the recorded schedule.
    """

    if not occurrence_ids:
        return set()
    return set(
        session.scalars(
            select(OccurrenceState.occurrence_id)
            .where(
                OccurrenceState.household_id == household_id,
                OccurrenceState.profile_id == profile_id,
                OccurrenceState.occurrence_id.in_(occurrence_ids),
            )
            .with_for_update()
        )
    )


def _changed_occurrence_ids(
    before: dict[UUID, datetime], after: dict[UUID, datetime]
) -> set[UUID]:
    return {
        occurrence_id
        for occurrence_id in before.keys() | after.keys()
        if before.get(occurrence_id) != after.get(occurrence_id)
    }


@router.post(
    "/anchors/{anchor_id}/overrides",
    response_model=RoutineAnchorOverrideResponse,
)
def upsert_override(
    anchor_id: UUID,
    payload: RoutineAnchorOverrideUpsert,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> RoutineAnchorOverride:
    lock_anchor(session, principal.household_id, anchor_id)
    anchor = _get_anchor(session, principal.household_id, anchor_id)
    # A relative rule's occurrence identity stays anchored to anchor_id +
    # date while time_on() recomputes scheduled_at from this override on
    # every read. Backdating one for a day that has already concluded --
    # rather than one planned ahead and only later falling into the past
    # -- would retroactively move or (with local_time=None) erase an
    # occurrence from schedule projection even if a dose was already
    # resolved against its stable ID.
    profile = _get_profile(session, principal.household_id, anchor.profile_id)
    household = session.get(Household, principal.household_id)
    assert household is not None
    zone = ZoneInfo(profile.timezone or household.default_timezone)
    today = datetime.now(UTC).astimezone(zone).date()
    if payload.local_date < today:
        raise HTTPException(
            status_code=422,
            detail="cannot create or edit a routine override for a date that has already concluded",
        )
    now = datetime.now(UTC)
    center = datetime.combine(payload.local_date, time(), tzinfo=UTC)
    before = _anchor_occurrences(session, anchor, center, now)
    override = session.scalar(
        select(RoutineAnchorOverride).where(
            RoutineAnchorOverride.household_id == principal.household_id,
            RoutineAnchorOverride.routine_anchor_id == anchor.id,
            RoutineAnchorOverride.local_date == payload.local_date,
        )
    )
    if override is None:
        override = RoutineAnchorOverride(
            household_id=principal.household_id,
            routine_anchor_id=anchor.id,
            local_date=payload.local_date,
            local_time=payload.local_time,
            note=payload.note,
            created_by=principal.account_id,
        )
        session.add(override)
    else:
        override.local_time = payload.local_time
        override.note = payload.note
        override.created_by = principal.account_id
        override.created_at = datetime.now(UTC)
    session.flush()
    after = _anchor_occurrences(session, anchor, center, now)
    changed_occurrence_ids = _changed_occurrence_ids(before, after)
    for occurrence_id in changed_occurrence_ids:
        previous, proposed = before.get(occurrence_id), after.get(occurrence_id)
        if any(instant is not None and instant <= now for instant in (previous, proposed)):
            raise HTTPException(
                status_code=422,
                detail="cannot change a routine override that moves or removes an already-due dose",
            )
    if _resolved_occurrence_ids(
        session, principal.household_id, anchor.profile_id, changed_occurrence_ids
    ):
        raise HTTPException(
            status_code=409,
            detail="cannot change a routine override for an already resolved dose",
        )
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "routine.anchor_override_set",
        "routine_anchor",
        anchor.id,
        {
            "local_date": payload.local_date.isoformat(),
            "local_time": payload.local_time.isoformat() if payload.local_time else None,
        },
    )
    return override


@router.delete("/anchors/{anchor_id}", status_code=status.HTTP_204_NO_CONTENT)
def archive_anchor(
    anchor_id: UUID,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> None:
    lock_anchor(session, principal.household_id, anchor_id)
    anchor = _get_anchor(session, principal.household_id, anchor_id)
    # A finite course keeps status "active" once its end_at passes -- nothing
    # rewrites the row, and the UI offers no stop control -- so matching on
    # status alone left the anchor permanently un-archivable behind a regimen
    # that stopped generating occurrences months ago. The schedule service
    # already reads the effective interval rather than the status (see the
    # same end_at clause in build_schedule), so read it the same way here.
    #
    # Deliberately not Regimen.is_active_at(now): that also excludes a
    # regimen whose start_at is still ahead, and a course starting next week
    # genuinely does still need this anchor.
    moment = datetime.now(UTC)
    active_regimens = session.scalars(
        select(Regimen).where(
            Regimen.household_id == principal.household_id,
            Regimen.profile_id == anchor.profile_id,
            Regimen.status == "active",
            Regimen.stopped_at.is_(None),
            or_(Regimen.end_at.is_(None), Regimen.end_at > moment),
        )
    )
    referenced = [
        regimen.id
        for regimen in active_regimens
        if any(
            isinstance(rule, RelativeScheduleRuleV2)
            and rule.routine_anchor_id == anchor.id
            for rule in parse_schedule_plan(regimen.schedule_rule).rules
        )
    ]
    if referenced:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "routine anchor is used by active regimens",
                "regimen_ids": [str(item) for item in referenced],
            },
        )
    if anchor.archived_at is None:
        anchor.archived_at = datetime.now(UTC)
        record_audit(
            session,
            principal.household_id,
            principal.account_id,
            "routine.anchor_archived",
            "routine_anchor",
            anchor.id,
        )


@router.post(
    "/events",
    response_model=RoutineEventResponse,
    status_code=status.HTTP_201_CREATED,
)
def record_routine_event(
    payload: RoutineEventCreate,
    principal: RequireCaregiver,
    session: Session = Depends(get_db),
) -> RoutineEventResponse:
    require_profile_capability(
        session,
        principal,
        payload.profile_id,
        action="log_dose",
        category="doses",
    )
    anchor = _get_anchor(session, principal.household_id, payload.routine_anchor_id)
    if anchor.profile_id != payload.profile_id:
        raise HTTPException(status_code=422, detail="routine anchor belongs to another profile")

    existing = session.scalar(
        select(RoutineEvent).where(
            RoutineEvent.household_id == principal.household_id,
            RoutineEvent.device_id == payload.device_id,
            RoutineEvent.device_sequence == payload.device_sequence,
        )
    )
    if existing is not None:
        same_request = (
            existing.profile_id == payload.profile_id
            and existing.routine_anchor_id == payload.routine_anchor_id
            and existing.occurred_at.astimezone(UTC)
            == payload.occurred_at.astimezone(UTC)
            and existing.note == payload.note
        )
        if not same_request:
            raise HTTPException(
                status_code=409,
                detail="device sequence was already used with a different routine-event payload",
            )
        return RoutineEventResponse.model_validate(existing).model_copy(
            update={"duplicate": True}
        )

    # An observed event retimes a relative occurrence exactly as a planned
    # override does -- generate_relative_occurrences reads both through
    # time_on(). The planned path already refuses to move a dose someone
    # resolved early; recording an observation had no such guard, so a
    # caregiver logging "dinner was at 17:25" could shift an occurrence a
    # DoseEvent had already been written against, leaving the recorded
    # scheduled_at and the projected one disagreeing forever. Snapshot the
    # projection either side of the insert and refuse that one case. Reading
    # `before` first also takes the regimen serialization point, so a
    # concurrent record_dose cannot resolve a dose between the two reads.
    now = datetime.now(UTC)
    before = _anchor_occurrences(session, anchor, payload.occurred_at, now)

    event = RoutineEvent(
        household_id=principal.household_id,
        profile_id=payload.profile_id,
        routine_anchor_id=payload.routine_anchor_id,
        occurred_at=payload.occurred_at,
        recorded_by=principal.account_id,
        device_id=payload.device_id,
        device_sequence=payload.device_sequence,
        note=payload.note,
        # Stamped here rather than left to the column's `default=_now`, which
        # SQLAlchemy resolves during flush -- strictly after `now` above.
        # generate_relative_occurrences() skips any observation recorded later
        # than the instant it is projecting for, so a created_at even one
        # microsecond past `now` made this event invisible to the `after`
        # snapshot: nothing compared as changed and the guard below waved
        # through the exact mutation it exists to refuse. Both operations must
        # be attributed to one instant.
        created_at=now,
    )
    session.add(event)
    try:
        session.flush()
    except IntegrityError as error:
        session.rollback()
        raise HTTPException(
            status_code=409,
            detail="another request already used this routine-event device sequence",
        ) from error
    after = _anchor_occurrences(session, anchor, payload.occurred_at, now)
    if _resolved_occurrence_ids(
        session,
        principal.household_id,
        anchor.profile_id,
        _changed_occurrence_ids(before, after),
    ):
        raise HTTPException(
            status_code=409,
            detail="cannot record a routine event that moves an already resolved dose",
        )
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "routine.event_recorded",
        "routine_event",
        event.id,
        {"profile_id": str(event.profile_id), "anchor_id": str(anchor.id)},
    )
    return RoutineEventResponse.model_validate(event)


@router.get("/events", response_model=list[RoutineEventResponse])
def list_routine_events(
    principal: CurrentPrincipal,
    profile_id: UUID | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    session: Session = Depends(get_db),
) -> list[RoutineEvent]:
    statement = select(RoutineEvent).where(
        RoutineEvent.household_id == principal.household_id
    )
    if profile_id is not None:
        require_profile_capability(
            session,
            principal,
            profile_id,
            action="view_schedule",
            category="medications",
        )
        statement = statement.where(RoutineEvent.profile_id == profile_id)
    else:
        scope = accessible_profile_ids_for_capability(
            session, principal, action="view_schedule", category="medications"
        )
        if scope is not None:
            if not scope:
                return []
            statement = statement.where(RoutineEvent.profile_id.in_(scope))
    return list(
        session.scalars(statement.order_by(RoutineEvent.occurred_at.desc()).limit(limit))
    )
