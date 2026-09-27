"""Explicit, profile-scoped travel timezone history."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import or_, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from dosehearth.access import (
    accessible_profile_ids_for_capability,
    require_profile_capability,
)
from dosehearth.auth import CurrentPrincipal, RequireManager
from dosehearth.db import get_db
from dosehearth.models import DoseEvent, OccurrenceState, Profile, Regimen, TravelContext
from dosehearth.routers.household import _get_profile
from dosehearth.schemas import (
    TravelContextCreate,
    TravelContextEnd,
    TravelContextResponse,
    TravelImpactResponse,
)
from dosehearth.services import (
    ProposedTravelContext,
    occurrences_for_regimen,
    record_audit,
)

router = APIRouter(prefix="/api/v1/travel-contexts", tags=["travel"])


def _get_context(session: Session, household_id: UUID, context_id: UUID) -> TravelContext:
    context = session.scalar(
        select(TravelContext).where(
            TravelContext.id == context_id,
            TravelContext.household_id == household_id,
        )
    )
    if context is None:
        raise HTTPException(status_code=404, detail="travel context not found")
    return context


def _lock_profile_travel_contexts(session: Session, household_id: UUID, profile_id: UUID) -> None:
    """Serialize travel-context writes for a profile on both database profiles.

    PostgreSQL uses a row lock. SQLite ignores ``FOR UPDATE``, so acquire its
    single-writer reservation with a harmless profile-row update before the
    overlap query; callers invoke this before any profile/context read. The
    second writer then observes the first committed context before it checks
    for overlap instead of accepting two overlapping intervals.
    """
    if session.get_bind().dialect.name == "sqlite":
        try:
            result = session.execute(
                update(Profile)
                .where(Profile.id == profile_id, Profile.household_id == household_id)
                .values(archived_at=Profile.archived_at)
            )
        except OperationalError as error:
            raise HTTPException(
                status_code=409,
                detail="another travel-context update is in progress; refresh and retry",
            ) from error
        if result.rowcount != 1:
            raise HTTPException(status_code=404, detail="profile not found")
        return
    if session.execute(
        select(Profile.id)
        .where(Profile.id == profile_id, Profile.household_id == household_id)
        .with_for_update()
    ).first() is None:
        raise HTTPException(status_code=404, detail="profile not found")


def _lock_context_profile(session: Session, household_id: UUID, context_id: UUID) -> UUID:
    """Acquire the same profile serialization point before ending a context."""
    profile_for_context = (
        select(TravelContext.profile_id)
        .where(
            TravelContext.id == context_id,
            TravelContext.household_id == household_id,
        )
        .scalar_subquery()
    )
    if session.get_bind().dialect.name == "sqlite":
        try:
            result = session.execute(
                update(Profile)
                .where(
                    Profile.household_id == household_id,
                    Profile.id == profile_for_context,
                )
                .values(archived_at=Profile.archived_at)
            )
        except OperationalError as error:
            raise HTTPException(
                status_code=409,
                detail="another travel-context update is in progress; refresh and retry",
            ) from error
        if result.rowcount != 1:
            raise HTTPException(status_code=404, detail="travel context not found")
        profile_id = session.scalar(
            select(TravelContext.profile_id).where(
                TravelContext.id == context_id,
                TravelContext.household_id == household_id,
            )
        )
    else:
        profile_id = session.scalar(
            select(TravelContext.profile_id)
            .join(Profile, Profile.id == TravelContext.profile_id)
            .where(
                TravelContext.id == context_id,
                TravelContext.household_id == household_id,
            )
            .with_for_update(of=Profile)
        )
    if profile_id is None:
        raise HTTPException(status_code=404, detail="travel context not found")
    return profile_id


def _ensure_no_overlap(
    session: Session,
    household_id: UUID,
    payload: TravelContextCreate,
) -> None:
    overlap = select(TravelContext.id).where(
        TravelContext.household_id == household_id,
        TravelContext.profile_id == payload.profile_id,
        or_(
            TravelContext.effective_until.is_(None),
            TravelContext.effective_until > payload.effective_from,
        ),
    )
    if payload.effective_until is not None:
        overlap = overlap.where(TravelContext.effective_from < payload.effective_until)
    if session.scalar(overlap) is not None:
        raise HTTPException(
            status_code=409,
            detail="travel context overlaps an existing context for this profile",
        )


@router.get("", response_model=list[TravelContextResponse])
def list_travel_contexts(
    principal: CurrentPrincipal,
    profile_id: UUID | None = None,
    session: Session = Depends(get_db),
) -> list[TravelContext]:
    statement = select(TravelContext).where(
        TravelContext.household_id == principal.household_id
    )
    if profile_id is not None:
        require_profile_capability(
            session, principal, profile_id, action="view_schedule", category="medications"
        )
        statement = statement.where(TravelContext.profile_id == profile_id)
    else:
        scope = accessible_profile_ids_for_capability(
            session, principal, action="view_schedule", category="medications"
        )
        if scope is not None:
            if not scope:
                return []
            statement = statement.where(TravelContext.profile_id.in_(scope))
    return list(
        session.scalars(
            statement.order_by(TravelContext.profile_id, TravelContext.effective_from)
        )
    )


def _preserve_resolved_travel_history(
    session: Session, household_id: UUID, profile_id: UUID,
    window_start: datetime, window_end: datetime | None,
) -> None:
    regimens = list(session.scalars(select(Regimen).where(
        Regimen.household_id == household_id, Regimen.profile_id == profile_id,
        Regimen.timezone_behavior == "travel_local",
    ).order_by(Regimen.id).with_for_update()))
    for regimen in regimens:
        statement = select(DoseEvent).join(
            OccurrenceState, OccurrenceState.current_event_id == DoseEvent.id
        ).where(
            DoseEvent.household_id == household_id, DoseEvent.regimen_id == regimen.id,
            DoseEvent.scheduled_at >= window_start - timedelta(days=2),
        )
        if window_end is not None:
            statement = statement.where(DoseEvent.scheduled_at < window_end + timedelta(days=2))
        events = list(session.scalars(statement))
        if not events:
            continue
        projected = {
            item.occurrence_id: item.scheduled_at for item in occurrences_for_regimen(
                session, regimen,
                min(event.scheduled_at for event in events) - timedelta(days=2),
                max(event.scheduled_at for event in events) + timedelta(days=2),
            )
        }
        if any(projected.get(event.occurrence_id) != event.scheduled_at for event in events):
            raise HTTPException(
                status_code=409,
                detail=(
                    "travel context would change an already resolved dose; choose a later boundary"
                ),
            )


@router.post(
    "",
    response_model=TravelContextResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_travel_context(
    payload: TravelContextCreate,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> TravelContext:
    # Take the per-profile serialization point before reading anything on
    # SQLite; a deferred read transaction cannot be safely promoted after a
    # competing writer commits. The profile is then loaded after the lock, so
    # its archival state is current for both SQLite and PostgreSQL.
    _lock_profile_travel_contexts(session, principal.household_id, payload.profile_id)
    profile = _get_profile(session, principal.household_id, payload.profile_id)
    if profile.archived_at is not None:
        raise HTTPException(
            status_code=409,
            detail="cannot add travel context to an archived profile",
        )
    _lock_profile_travel_contexts(session, principal.household_id, payload.profile_id)
    _ensure_no_overlap(session, principal.household_id, payload)

    context = TravelContext(
        household_id=principal.household_id,
        profile_id=payload.profile_id,
        timezone=payload.timezone,
        effective_from=payload.effective_from,
        effective_until=payload.effective_until,
        verified_by=principal.account_id,
        note=payload.note,
    )
    session.add(context)
    session.flush()
    _preserve_resolved_travel_history(
        session, principal.household_id, context.profile_id,
        context.effective_from, context.effective_until,
    )
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "travel_context.created",
        "travel_context",
        context.id,
        {
            "profile_id": str(context.profile_id),
            "timezone": context.timezone,
            "effective_from": context.effective_from.isoformat(),
            "effective_until": (
                context.effective_until.isoformat() if context.effective_until else None
            ),
        },
    )
    return context


@router.post("/preview", response_model=list[TravelImpactResponse])
def preview_travel_context(
    payload: TravelContextCreate,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> list[TravelImpactResponse]:
    profile = _get_profile(session, principal.household_id, payload.profile_id)
    if profile.archived_at is not None:
        raise HTTPException(
            status_code=409,
            detail="cannot preview travel context for an archived profile",
        )
    _ensure_no_overlap(session, principal.household_id, payload)
    window_start = payload.effective_from
    window_end = min(
        payload.effective_until or (window_start + timedelta(days=30)),
        window_start + timedelta(days=30),
    )
    # Generate a margin on both sides so the same nominal local slot can be
    # paired even when changing zones moves its UTC instant across a preview
    # boundary. The response itself is still limited to reminders whose new
    # instant falls inside the proposed context; those are the reminders the
    # context can actually govern.
    generation_start = window_start - timedelta(days=2)
    generation_end = window_end + timedelta(days=2)
    regimens = session.scalars(
        select(Regimen).where(
            Regimen.household_id == principal.household_id,
            Regimen.profile_id == payload.profile_id,
            Regimen.status == "active",
            Regimen.timezone_behavior == "travel_local",
            Regimen.start_at < window_end,
            or_(Regimen.end_at.is_(None), Regimen.end_at > window_start),
        )
    )
    changes: list[TravelImpactResponse] = []
    # Both sides of the diff share one "as of" instant so a routine event
    # logged between the two calls can't make an occurrence look changed
    # (or unchanged) purely because time_on()'s in-the-past freeze saw a
    # different `now` for "before" than for "after".
    preview_now = datetime.now(UTC)
    # Project the "after" side through the persisted segmentation with this
    # proposal merged in, rather than applying its zone uniformly across the
    # window. The two disagree wherever segmentation decides the outcome:
    # travelling east, the transition day's local slot lands after the
    # outgoing context in its old zone and before the incoming one in its
    # new zone, so no segment claims it and only the home-zone fallback keeps
    # it. A uniform projection drops it, and the preview then promised a
    # schedule that saving the very same proposal would not produce.
    # _ensure_no_overlap above has already established this proposal can sit
    # alongside the stored contexts, which is what makes merging it sound.
    proposed = ProposedTravelContext(
        timezone=payload.timezone,
        effective_from=payload.effective_from,
        effective_until=payload.effective_until,
    )
    for regimen in regimens:
        before = {
            item.occurrence_id: item
            for item in occurrences_for_regimen(
                session,
                regimen,
                generation_start,
                generation_end,
                now=preview_now,
            )
        }
        after = {
            item.occurrence_id: item
            for item in occurrences_for_regimen(
                session,
                regimen,
                window_start,
                window_end,
                now=preview_now,
                proposed_travel_context=proposed,
            )
        }
        governed_occurrence_ids = {
            occurrence_id
            for occurrence_id, occurrence in after.items()
            if window_start <= occurrence.scheduled_at < window_end
        }
        for occurrence_id in sorted(governed_occurrence_ids, key=str):
            old = before.get(occurrence_id)
            new = after.get(occurrence_id)
            if (
                old is not None
                and new is not None
                and old.scheduled_at == new.scheduled_at
                and old.timezone == new.timezone
            ):
                continue
            changes.append(
                TravelImpactResponse(
                    occurrence_id=occurrence_id,
                    regimen_id=regimen.id,
                    medication_wording=regimen.medication.exact_wording,
                    before_scheduled_at=old.scheduled_at if old else None,
                    before_timezone=old.timezone if old else None,
                    after_scheduled_at=new.scheduled_at if new else None,
                    after_timezone=new.timezone if new else None,
                )
            )
    changes.sort(
        key=lambda item: (
            item.after_scheduled_at or item.before_scheduled_at,
            item.medication_wording,
        )
    )
    return changes


@router.post("/{context_id}/end", response_model=TravelContextResponse)
def end_travel_context(
    context_id: UUID,
    payload: TravelContextEnd,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> TravelContext:
    # The lock must precede the context read on SQLite, otherwise a deferred
    # snapshot can become stale while a concurrent creator commits.
    _lock_context_profile(session, principal.household_id, context_id)
    context = _get_context(session, principal.household_id, context_id)
    if payload.effective_until <= context.effective_from:
        raise HTTPException(status_code=422, detail="end must be after effective_from")
    following = session.scalar(
        select(TravelContext.effective_from)
        .where(
            TravelContext.household_id == principal.household_id,
            TravelContext.profile_id == context.profile_id,
            TravelContext.id != context.id,
            TravelContext.effective_from > context.effective_from,
        )
        .order_by(TravelContext.effective_from)
        .limit(1)
    )
    if following is not None and payload.effective_until > following:
        raise HTTPException(status_code=409, detail="end would overlap the next travel context")
    old_until = context.effective_until
    context.effective_until = payload.effective_until
    session.flush()
    _preserve_resolved_travel_history(
        session, principal.household_id, context.profile_id,
        min(old_until or payload.effective_until, payload.effective_until),
        max(old_until, payload.effective_until) if old_until is not None else None,
    )
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "travel_context.ended",
        "travel_context",
        context.id,
        {"effective_until": context.effective_until.isoformat()},
    )
    return context
