"""Dose logging.

Recording what actually happened is the point of the product, so this endpoint
is deliberately forgiving about stock accounting and strict about duplicates.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from dosehearth.access import accessible_profile_ids, require_profile_access, require_regimen_access
from dosehearth.auth import CurrentPrincipal, RequireCaregiver
from dosehearth.db import get_db
from dosehearth.models import DoseEvent
from dosehearth.schemas import DoseEventCreate, DoseEventResponse, PrnCheckResponse
from dosehearth.services import ServiceError, check_prn, record_dose

router = APIRouter(prefix="/api/v1/doses", tags=["doses"])


@router.post("", response_model=DoseEventResponse, status_code=status.HTTP_201_CREATED)
def log_dose(
    payload: DoseEventCreate,
    principal: RequireCaregiver,
    session: Session = Depends(get_db),
) -> DoseEventResponse:
    """Record a dose action.

    Caregivers may log doses; only managers may change regimens. Replaying the
    same ``(device_id, device_sequence)`` returns the original event instead of
    creating a second one, so an offline client's outbox is safe to retry.
    """

    regimen = require_regimen_access(session, principal, payload.regimen_id)
    try:
        recorded = record_dose(
            session,
            household_id=principal.household_id,
            actor_account_id=principal.account_id,
            regimen=regimen,
            occurrence_id=payload.occurrence_id,
            action=payload.action,
            occurred_at=payload.occurred_at,
            device_id=payload.device_id,
            device_sequence=payload.device_sequence,
            note=payload.note,
        )
    except ServiceError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error

    event = recorded.event
    return DoseEventResponse(
        id=event.id,
        regimen_id=event.regimen_id,
        profile_id=event.profile_id,
        occurrence_id=event.occurrence_id,
        action=event.action,
        occurred_at=event.occurred_at,
        recorded_at=event.recorded_at,
        note=event.note,
        inventory_applied=recorded.inventory_applied,
        duplicate=recorded.duplicate,
    )


@router.get("", response_model=list[DoseEventResponse])
def list_doses(
    principal: CurrentPrincipal,
    profile_id: UUID | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    session: Session = Depends(get_db),
) -> list[DoseEventResponse]:
    statement = select(DoseEvent).where(DoseEvent.household_id == principal.household_id)
    if profile_id is not None:
        require_profile_access(session, principal, profile_id)
        statement = statement.where(DoseEvent.profile_id == profile_id)
    else:
        scope = accessible_profile_ids(session, principal)
        if scope is not None:
            if not scope:
                return []
            statement = statement.where(DoseEvent.profile_id.in_(scope))
    events = session.scalars(statement.order_by(DoseEvent.occurred_at.desc()).limit(limit))
    return [
        DoseEventResponse(
            id=event.id,
            regimen_id=event.regimen_id,
            profile_id=event.profile_id,
            occurrence_id=event.occurrence_id,
            action=event.action,
            occurred_at=event.occurred_at,
            recorded_at=event.recorded_at,
            note=event.note,
            inventory_applied=False,
            duplicate=False,
        )
        for event in events
    ]


@router.get("/prn-check/{regimen_id}", response_model=PrnCheckResponse)
def prn_check(
    regimen_id: UUID,
    principal: CurrentPrincipal,
    requested_at: datetime | None = None,
    session: Session = Depends(get_db),
) -> PrnCheckResponse:
    """Report whether an as-needed dose is within the recorded limits.

    This enforces limits a prescriber entered. It is not a clinical judgement
    and does not constitute medical advice.
    """

    regimen = require_regimen_access(session, principal, regimen_id)
    try:
        decision = check_prn(session, regimen, requested_at or datetime.now(UTC))
    except ServiceError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    return PrnCheckResponse(
        permitted=decision.permitted,
        next_permitted_at=decision.next_permitted_at,
        reason=decision.reason,
    )
