"""Profiles and the household medication catalogue."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from dosehearth.access import accessible_medication_ids, accessible_profile_ids
from dosehearth.auth import CurrentPrincipal, RequireManager
from dosehearth.db import get_db
from dosehearth.models import (
    AuditEvent,
    CaregiverAlert,
    Document,
    DoseEvent,
    Medication,
    PrescriptionVersion,
    Profile,
    Regimen,
    ReminderInteraction,
    RoutineAnchor,
    RoutineEvent,
    StockLot,
    TravelContext,
)
from dosehearth.schemas import (
    MedicationCreate,
    MedicationResponse,
    ProfileCreate,
    ProfileResponse,
)
from dosehearth.services import record_audit

router = APIRouter(prefix="/api/v1", tags=["household"])

MOBILE_AUDIT_TARGET_TYPES = (
    "profile",
    "medication",
    "regimen",
    "dose_event",
    "stock_lot",
    "reminder_interaction",
    "caregiver_alert",
    "routine_anchor",
    "routine_event",
    "travel_context",
    # Document and prescription mutations change what the mobile Records
    # view shows, so they have to move this token too. Without them a
    # device that polls the revision to decide whether to refetch keeps
    # showing a stale document list after an upload, a field review, or a
    # prescription draft/approval, until some unrelated mutation happens
    # to bump the counter.
    "document",
    "prescription_version",
)


def _scoped_mobile_revision(session: Session, principal: CurrentPrincipal) -> int:
    """Return an opaque mutation token for only the caller-visible mobile data."""

    profile_scope = accessible_profile_ids(session, principal)
    if profile_scope is None:
        count = session.scalar(
            select(func.count(AuditEvent.id)).where(
                AuditEvent.household_id == principal.household_id,
                AuditEvent.target_type.in_(MOBILE_AUDIT_TARGET_TYPES),
            )
        )
        scope_label = "household"
    else:
        medication_scope = accessible_medication_ids(session, principal) or set()
        regimen_ids = select(Regimen.id).where(
            Regimen.household_id == principal.household_id,
            Regimen.profile_id.in_(profile_scope),
        )
        dose_ids = select(DoseEvent.id).where(
            DoseEvent.household_id == principal.household_id,
            DoseEvent.profile_id.in_(profile_scope),
        )
        stock_lot_ids = select(StockLot.id).where(
            StockLot.household_id == principal.household_id,
            StockLot.medication_id.in_(medication_scope),
        )
        reminder_interaction_ids = select(ReminderInteraction.id).where(
            ReminderInteraction.household_id == principal.household_id,
            ReminderInteraction.profile_id.in_(profile_scope),
        )
        caregiver_alert_ids = select(CaregiverAlert.id).where(
            CaregiverAlert.household_id == principal.household_id,
            CaregiverAlert.profile_id.in_(profile_scope),
        )
        routine_anchor_ids = select(RoutineAnchor.id).where(
            RoutineAnchor.household_id == principal.household_id,
            RoutineAnchor.profile_id.in_(profile_scope),
        )
        routine_event_ids = select(RoutineEvent.id).where(
            RoutineEvent.household_id == principal.household_id,
            RoutineEvent.profile_id.in_(profile_scope),
        )
        travel_context_ids = select(TravelContext.id).where(
            TravelContext.household_id == principal.household_id,
            TravelContext.profile_id.in_(profile_scope),
        )
        document_ids = select(Document.id).where(
            Document.household_id == principal.household_id,
            Document.profile_id.in_(profile_scope),
        )
        prescription_version_ids = select(PrescriptionVersion.id).where(
            PrescriptionVersion.household_id == principal.household_id,
            PrescriptionVersion.profile_id.in_(profile_scope),
        )
        visible_target = or_(
            and_(AuditEvent.target_type == "profile", AuditEvent.target_id.in_(profile_scope)),
            and_(AuditEvent.target_type == "regimen", AuditEvent.target_id.in_(regimen_ids)),
            and_(AuditEvent.target_type == "dose_event", AuditEvent.target_id.in_(dose_ids)),
            and_(
                AuditEvent.target_type == "medication",
                AuditEvent.target_id.in_(medication_scope),
            ),
            and_(
                AuditEvent.target_type == "stock_lot",
                AuditEvent.target_id.in_(stock_lot_ids),
            ),
            and_(
                AuditEvent.target_type == "reminder_interaction",
                AuditEvent.target_id.in_(reminder_interaction_ids),
            ),
            and_(
                AuditEvent.target_type == "caregiver_alert",
                AuditEvent.target_id.in_(caregiver_alert_ids),
            ),
            and_(
                AuditEvent.target_type == "routine_anchor",
                AuditEvent.target_id.in_(routine_anchor_ids),
            ),
            and_(
                AuditEvent.target_type == "routine_event",
                AuditEvent.target_id.in_(routine_event_ids),
            ),
            and_(
                AuditEvent.target_type == "travel_context",
                AuditEvent.target_id.in_(travel_context_ids),
            ),
            and_(
                AuditEvent.target_type == "document",
                AuditEvent.target_id.in_(document_ids),
            ),
            and_(
                AuditEvent.target_type == "prescription_version",
                AuditEvent.target_id.in_(prescription_version_ids),
            ),
            # A scoped (non-manager) caller's own capability/profile grants
            # are audited against "account", not a profile, so they are
            # invisible to the profile-scoped clauses above. Without this,
            # a manager revoking or narrowing this account's access (e.g.
            # dropping view_inventory) leaves the token unchanged, and a
            # concurrent fan-out sync can accept a mixed-authorization
            # snapshot spanning the change.
            and_(
                AuditEvent.target_type == "account",
                AuditEvent.target_id == principal.account_id,
            ),
        )
        count = session.scalar(
            select(func.count(AuditEvent.id)).where(
                AuditEvent.household_id == principal.household_id,
                visible_target,
            )
        )
        scope_label = ",".join(sorted(str(profile_id) for profile_id in profile_scope))

    # Do not expose the audit-row count itself. The client only needs an opaque
    # equality token before and after its correlated reads.
    payload = f"{scope_label}|{int(count or 0)}".encode()
    digest = hashlib.sha256(payload).digest()
    return int.from_bytes(digest[:8], "big") & 0x7FFF_FFFF_FFFF_FFFF


@router.get("/mobile/data-revision")
def mobile_data_revision(
    principal: CurrentPrincipal,
    session: Session = Depends(get_db),
) -> dict[str, int]:
    """Return an opaque caller-scoped revision for coherent mobile fan-out reads.

    The token changes when a mutation visible to this principal commits, or
    when the principal's authorized profile scope itself changes. Activity in
    unrelated household profiles is deliberately excluded for scoped users,
    and non-medical audit events do not churn manager syncs.
    """

    return {"revision": _scoped_mobile_revision(session, principal)}


@router.get("/profiles", response_model=list[ProfileResponse])
def list_profiles(
    principal: CurrentPrincipal,
    include_archived: bool = False,
    session: Session = Depends(get_db),
) -> list[Profile]:
    statement = select(Profile).where(Profile.household_id == principal.household_id)
    scope = accessible_profile_ids(session, principal)
    if scope is not None:
        if not scope:
            return []
        statement = statement.where(Profile.id.in_(scope))
    if not include_archived:
        statement = statement.where(Profile.archived_at.is_(None))
    return list(session.scalars(statement.order_by(Profile.display_name)))


@router.post("/profiles", response_model=ProfileResponse, status_code=status.HTTP_201_CREATED)
def create_profile(
    payload: ProfileCreate,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> Profile:
    if payload.timezone:
        try:
            ZoneInfo(payload.timezone)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise HTTPException(
                status_code=422,
                detail=f"unknown IANA timezone {payload.timezone!r}",
            ) from error

    profile = Profile(
        household_id=principal.household_id,
        profile_type=payload.profile_type,
        display_name=payload.display_name,
        timezone=payload.timezone,
        locale=payload.locale,
    )
    session.add(profile)
    session.flush()
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "profile.created",
        "profile",
        profile.id,
    )
    return profile


@router.delete("/profiles/{profile_id}", status_code=status.HTTP_204_NO_CONTENT)
def archive_profile(
    profile_id: UUID,
    principal: RequireManager,
    stop_active_regimens: bool = False,
    session: Session = Depends(get_db),
) -> None:
    """Archive rather than delete: a profile's dose history is a record the
    household may need to keep."""

    profile = _get_profile(session, principal.household_id, profile_id)
    locked_archived_at = lock_profile(session, principal.household_id, profile.id)
    active_regimens = list(
        session.scalars(
            select(Regimen).where(
                Regimen.household_id == principal.household_id,
                Regimen.profile_id == profile.id,
                Regimen.status == "active",
            )
        )
    )
    if active_regimens and not stop_active_regimens:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "profile has active regimens; explicitly stop them to archive",
                "regimen_ids": [str(item.id) for item in active_regimens],
            },
        )

    if locked_archived_at is None:
        archived_at = datetime.now(UTC)
        for regimen in active_regimens:
            regimen.status = "stopped"
            regimen.stopped_at = archived_at
            regimen.stopped_by = principal.account_id
            record_audit(
                session,
                principal.household_id,
                principal.account_id,
                "regimen.stopped_for_profile_archive",
                "regimen",
                regimen.id,
            )
        profile.archived_at = archived_at
        record_audit(
            session,
            principal.household_id,
            principal.account_id,
            "profile.archived",
            "profile",
            profile.id,
            {"stopped_regimen_ids": [str(item.id) for item in active_regimens]},
        )


@router.get("/medications", response_model=list[MedicationResponse])
def list_medications(
    principal: CurrentPrincipal,
    session: Session = Depends(get_db),
) -> list[Medication]:
    statement = select(Medication).where(Medication.household_id == principal.household_id)
    scope = accessible_medication_ids(session, principal)
    if scope is not None:
        if not scope:
            return []
        statement = statement.where(Medication.id.in_(scope))
    return list(session.scalars(statement.order_by(Medication.exact_wording)))


@router.post("/medications", response_model=MedicationResponse, status_code=status.HTTP_201_CREATED)
def create_medication(
    payload: MedicationCreate,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> Medication:
    medication = Medication(
        household_id=principal.household_id,
        exact_wording=payload.exact_wording,
        active_ingredient=payload.active_ingredient,
        strength_value=payload.strength_value,
        strength_unit=payload.strength_unit,
        dose_form=payload.dose_form,
        canonical_unit=payload.canonical_unit,
        unit_conversions=[
            {
                "from_unit": item.from_unit,
                "to_unit": item.to_unit,
                "multiplier": str(item.multiplier),
            }
            for item in payload.unit_conversions
        ],
    )
    session.add(medication)
    session.flush()
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "medication.created",
        "medication",
        medication.id,
    )
    return medication


def _get_profile(session: Session, household_id: UUID, profile_id: UUID) -> Profile:
    profile = session.scalar(
        select(Profile).where(Profile.id == profile_id, Profile.household_id == household_id)
    )
    if profile is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="profile not found")
    return profile


def lock_profile(session: Session, household_id: UUID, profile_id: UUID) -> datetime | None:
    """Serialize profile archival against concurrent regimen creation.

    Both paths are a plain check-then-write on ``profile.archived_at``:
    without a lock, one manager archiving a profile and another creating a
    regimen for it can each read it as unarchived and both commit, leaving
    an archived profile with an active regimen that still appears in
    schedule projection. Locking the profile row makes the check-then-write
    atomic across transactions.

    Returns ``archived_at`` read *after* the lock is acquired -- a value
    already loaded onto a ``Profile`` object before this call may be stale
    relative to it, so callers must use this return value for the
    archival check rather than the object's own attribute.
    """
    return session.execute(
        select(Profile.archived_at)
        .where(Profile.id == profile_id, Profile.household_id == household_id)
        .with_for_update()
    ).scalar_one()


def get_medication(session: Session, household_id: UUID, medication_id: UUID) -> Medication:
    medication = session.scalar(
        select(Medication).where(
            Medication.id == medication_id, Medication.household_id == household_id
        )
    )
    if medication is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="medication not found")
    return medication
