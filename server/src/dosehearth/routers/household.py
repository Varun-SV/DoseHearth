"""Profiles and the household medication catalogue."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from dosehearth.access import accessible_medication_ids, accessible_profile_ids
from dosehearth.auth import CurrentPrincipal, RequireManager
from dosehearth.db import get_db
from dosehearth.models import AuditEvent, Medication, Profile
from dosehearth.schemas import (
    MedicationCreate,
    MedicationResponse,
    ProfileCreate,
    ProfileResponse,
)
from dosehearth.services import record_audit

router = APIRouter(prefix="/api/v1", tags=["household"])


@router.get("/mobile/data-revision")
def mobile_data_revision(
    principal: CurrentPrincipal,
    session: Session = Depends(get_db),
) -> dict[str, int]:
    """Return a household mutation revision for coherent mobile fan-out reads.

    Household medical mutations append an audit event in the same transaction.
    Mobile reads this value before and after its correlated read requests and
    retries if it changed, so a mixed pre/post-mutation snapshot is never
    published as one successful sync.
    """

    revision = session.scalar(
        select(func.count(AuditEvent.id)).where(AuditEvent.household_id == principal.household_id)
    )
    return {"revision": int(revision or 0)}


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
    session: Session = Depends(get_db),
) -> None:
    """Archive rather than delete: a profile's dose history is a record the
    household may need to keep."""

    profile = _get_profile(session, principal.household_id, profile_id)
    if profile.archived_at is None:
        from datetime import UTC, datetime

        profile.archived_at = datetime.now(UTC)
        record_audit(
            session,
            principal.household_id,
            principal.account_id,
            "profile.archived",
            "profile",
            profile.id,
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


def get_medication(session: Session, household_id: UUID, medication_id: UUID) -> Medication:
    medication = session.scalar(
        select(Medication).where(
            Medication.id == medication_id, Medication.household_id == household_id
        )
    )
    if medication is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="medication not found")
    return medication
