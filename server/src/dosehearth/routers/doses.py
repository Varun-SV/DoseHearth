"""Dose logging.

Recording what actually happened is the point of the product, so this endpoint
is deliberately forgiving about stock accounting and strict about duplicates.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import AwareDatetime
from sqlalchemy import select
from sqlalchemy.orm import Session

from dosehearth.access import (
    accessible_profile_ids_for_capability,
    require_profile_capability,
    require_regimen_access,
)
from dosehearth.auth import CurrentPrincipal, RequireCaregiver, RequireManager
from dosehearth.db import get_db
from dosehearth.models import DoseEvent, Medication, OccurrenceState, Profile, Regimen
from dosehearth.schemas import (
    DoseEventCreate,
    DoseEventResponse,
    DoseInventoryAttentionResponse,
    InventoryReconciliationMark,
    PrnCheckResponse,
)
from dosehearth.services import (
    ServiceError,
    check_prn,
    parse_schedule_plan,
    record_audit,
    record_dose,
    reserve_regimen_mutation,
)

router = APIRouter(prefix="/api/v1/doses", tags=["doses"])


def _to_response(
    event: DoseEvent,
    *,
    duplicate: bool = False,
    current: bool = True,
    inventory_status: str | None = None,
) -> DoseEventResponse:
    effective_inventory_status = inventory_status or event.inventory_status
    return DoseEventResponse(
        id=event.id,
        regimen_id=event.regimen_id,
        profile_id=event.profile_id,
        occurrence_id=event.occurrence_id,
        occurrence_kind=event.occurrence_kind,
        rule_id=event.rule_id,
        dose_variant_id=event.dose_variant_id,
        scheduled_at=event.scheduled_at,
        nominal_slot=event.nominal_slot,
        action=event.action,
        revision=event.revision,
        supersedes_event_id=event.supersedes_event_id,
        occurred_at=event.occurred_at,
        recorded_at=event.recorded_at,
        note=event.note,
        inventory_status=effective_inventory_status,
        inventory_applied=effective_inventory_status in {"applied", "compensated"},
        current=current,
        duplicate=duplicate,
    )


def _inventory_attention_response(
    session: Session,
    state: OccurrenceState,
) -> DoseInventoryAttentionResponse:
    row = session.execute(
        select(
            Profile.display_name,
            Medication.exact_wording,
            DoseEvent.dose_variant_id,
            Regimen.schedule_rule,
        )
        .select_from(DoseEvent)
        .join(Regimen, Regimen.id == DoseEvent.regimen_id)
        .join(Profile, Profile.id == state.profile_id)
        .join(Medication, Medication.id == Regimen.medication_id)
        .where(DoseEvent.id == state.current_event_id)
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="dose details not found")
    profile_name, medication_wording, variant_id, schedule_rule = row
    try:
        variant = parse_schedule_plan(schedule_rule).variant(variant_id)
    except (ServiceError, ValueError):
        variant = None
    return DoseInventoryAttentionResponse(
        occurrence_id=state.occurrence_id,
        regimen_id=state.regimen_id,
        profile_id=state.profile_id,
        current_event_id=state.current_event_id,
        profile_name=profile_name,
        medication_wording=medication_wording,
        prescribed_quantity=variant.prescribed_quantity if variant else None,
        prescribed_unit=variant.prescribed_unit if variant else None,
        inventory_quantity=variant.inventory_quantity if variant else None,
        inventory_unit=variant.inventory_unit if variant else None,
        action=state.action,
        revision=state.revision,
        inventory_status=state.inventory_status,
        updated_at=state.updated_at,
    )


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

    # On SQLite this is an UPDATE-based writer reservation, intentionally
    # taken before the access lookup so a dose cannot validate against a stale
    # read snapshot and then promote into a competing writer.
    try:
        reserve_regimen_mutation(session, principal.household_id, payload.regimen_id)
    except ServiceError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    regimen = require_regimen_access(session, principal, payload.regimen_id)
    require_profile_capability(
        session,
        principal,
        regimen.profile_id,
        action="log_dose",
        category="doses",
    )
    try:
        recorded = record_dose(
            session,
            household_id=principal.household_id,
            actor_account_id=principal.account_id,
            regimen=regimen,
            occurrence_id=payload.occurrence_id,
            occurrence_kind=payload.occurrence_kind,
            rule_id=payload.rule_id,
            dose_variant_id=payload.dose_variant_id,
            scheduled_at=payload.scheduled_at,
            expected_revision=payload.expected_revision,
            action=payload.action,
            occurred_at=payload.occurred_at,
            device_id=payload.device_id,
            device_sequence=payload.device_sequence,
            note=payload.note,
            event_id=payload.event_id,
        )
    except ServiceError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error

    state = session.scalar(
        select(OccurrenceState).where(
            OccurrenceState.household_id == principal.household_id,
            OccurrenceState.current_event_id == recorded.event.id,
        )
    )
    return _to_response(
        recorded.event,
        duplicate=recorded.duplicate,
        current=state is not None,
        inventory_status=state.inventory_status if state is not None else None,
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
        require_profile_capability(
            session,
            principal,
            profile_id,
            action="view_schedule",
            category="doses",
        )
        statement = statement.where(DoseEvent.profile_id == profile_id)
    else:
        scope = accessible_profile_ids_for_capability(
            session, principal, action="view_schedule", category="doses"
        )
        if scope is not None:
            if not scope:
                return []
            statement = statement.where(DoseEvent.profile_id.in_(scope))
    events = list(
        session.scalars(statement.order_by(DoseEvent.occurred_at.desc()).limit(limit))
    )
    states_by_event = {
        item.current_event_id: item
        for item in session.scalars(
            select(OccurrenceState).where(
                OccurrenceState.household_id == principal.household_id,
                OccurrenceState.current_event_id.in_([event.id for event in events]),
            )
        )
    }
    return [
        _to_response(
            event,
            current=event.id in states_by_event,
            inventory_status=(
                states_by_event[event.id].inventory_status
                if event.id in states_by_event
                else None
            ),
        )
        for event in events
    ]


@router.get("/attention", response_model=list[DoseInventoryAttentionResponse])
def inventory_attention(
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> list[DoseInventoryAttentionResponse]:
    rows = session.execute(
        select(
            OccurrenceState,
            Profile.display_name,
            Medication.exact_wording,
            DoseEvent.dose_variant_id,
            Regimen.schedule_rule,
        )
        .join(Regimen, Regimen.id == OccurrenceState.regimen_id)
        .join(Profile, Profile.id == OccurrenceState.profile_id)
        .join(Medication, Medication.id == Regimen.medication_id)
        .join(DoseEvent, DoseEvent.id == OccurrenceState.current_event_id)
        .where(
            OccurrenceState.household_id == principal.household_id,
            OccurrenceState.inventory_status.in_(
                {
                    "needs_stock_reconciliation",
                    "conversion_error",
                    "compensation_error",
                }
            ),
        )
        .order_by(OccurrenceState.updated_at.desc())
    ).all()
    responses: list[DoseInventoryAttentionResponse] = []
    for state, profile_name, medication_wording, variant_id, schedule_rule in rows:
        try:
            variant = parse_schedule_plan(schedule_rule).variant(variant_id)
        except (ServiceError, ValueError):
            variant = None
        responses.append(
            DoseInventoryAttentionResponse(
                occurrence_id=state.occurrence_id,
                regimen_id=state.regimen_id,
                profile_id=state.profile_id,
                current_event_id=state.current_event_id,
                profile_name=profile_name,
                medication_wording=medication_wording,
                prescribed_quantity=variant.prescribed_quantity if variant else None,
                prescribed_unit=variant.prescribed_unit if variant else None,
                inventory_quantity=variant.inventory_quantity if variant else None,
                inventory_unit=variant.inventory_unit if variant else None,
                action=state.action,
                revision=state.revision,
                inventory_status=state.inventory_status,
                updated_at=state.updated_at,
            )
        )
    return responses


@router.post(
    "/attention/{occurrence_id}/mark-reconciled",
    response_model=DoseInventoryAttentionResponse,
)
def mark_inventory_reconciled(
    occurrence_id: UUID,
    payload: InventoryReconciliationMark,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> DoseInventoryAttentionResponse:
    state = session.scalar(
        select(OccurrenceState)
        .where(
            OccurrenceState.household_id == principal.household_id,
            OccurrenceState.occurrence_id == occurrence_id,
        )
        .with_for_update()
    )
    if state is None:
        raise HTTPException(status_code=404, detail="occurrence state not found")
    if state.inventory_status not in {
        "needs_stock_reconciliation",
        "conversion_error",
        "compensation_error",
    }:
        raise HTTPException(status_code=409, detail="occurrence does not need reconciliation")
    previous = state.inventory_status
    state.inventory_status = "manually_reconciled"
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "dose.inventory_manually_reconciled",
        "dose_event",
        state.current_event_id,
        {
            "occurrence_id": str(state.occurrence_id),
            "previous_status": previous,
            "note": payload.note,
        },
    )
    session.flush()
    return _inventory_attention_response(session, state)


@router.get("/prn-check/{regimen_id}", response_model=PrnCheckResponse)
def prn_check(
    regimen_id: UUID,
    principal: CurrentPrincipal,
    requested_at: AwareDatetime | None = None,
    rule_id: UUID | None = None,
    session: Session = Depends(get_db),
) -> PrnCheckResponse:
    """Report whether an as-needed dose is within the recorded limits.

    This enforces limits a prescriber entered. It is not a clinical judgement
    and does not constitute medical advice.
    """

    regimen = require_regimen_access(session, principal, regimen_id)
    require_profile_capability(
        session,
        principal,
        regimen.profile_id,
        action="view_schedule",
        category="doses",
    )
    try:
        decision = check_prn(
            session,
            regimen,
            requested_at or datetime.now(UTC),
            rule_id=rule_id,
        )
    except ServiceError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    return PrnCheckResponse(
        permitted=decision.permitted,
        next_permitted_at=decision.next_permitted_at,
        reason=decision.reason,
    )
