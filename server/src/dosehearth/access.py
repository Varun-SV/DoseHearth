"""Central profile-level authorization policy.

Managers can administer every profile in their current household. A normal
member can see only the profile explicitly linked to that account. Caregivers
and guests see only explicitly granted profiles. Missing links/grants fail
closed.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from dosehearth.access_models import AccountProfileLink, ProfileAccessGrant
from dosehearth.auth import Principal
from dosehearth.models import Medication, Profile, Regimen


def accessible_profile_ids(session: Session, principal: Principal) -> set[UUID] | None:
    """Return authorized profile ids, or ``None`` for manager-wide access."""

    if principal.role == "manager":
        return None
    if principal.role == "member":
        profile_id = session.scalar(
            select(AccountProfileLink.profile_id).where(
                AccountProfileLink.household_id == principal.household_id,
                AccountProfileLink.account_id == principal.account_id,
            )
        )
        return {profile_id} if profile_id is not None else set()
    return set(
        session.scalars(
            select(ProfileAccessGrant.profile_id).where(
                ProfileAccessGrant.household_id == principal.household_id,
                ProfileAccessGrant.account_id == principal.account_id,
            )
        )
    )


def require_profile_access(session: Session, principal: Principal, profile_id: UUID) -> Profile:
    profile = session.scalar(
        select(Profile).where(
            Profile.id == profile_id,
            Profile.household_id == principal.household_id,
        )
    )
    if profile is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="profile not found")
    scope = accessible_profile_ids(session, principal)
    if scope is not None and profile.id not in scope:
        # Deliberately indistinguishable from a missing profile: callers must
        # not be able to enumerate another family member's profile ids.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="profile not found")
    return profile


def accessible_medication_ids(session: Session, principal: Principal) -> set[UUID] | None:
    if principal.role == "manager":
        return None
    profiles = accessible_profile_ids(session, principal)
    if not profiles:
        return set()
    return set(
        session.scalars(
            select(Regimen.medication_id)
            .where(
                Regimen.household_id == principal.household_id,
                Regimen.profile_id.in_(profiles),
            )
            .distinct()
        )
    )


def require_medication_access(
    session: Session, principal: Principal, medication_id: UUID
) -> Medication:
    medication = session.scalar(
        select(Medication).where(
            Medication.id == medication_id,
            Medication.household_id == principal.household_id,
        )
    )
    if medication is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="medication not found")
    scope = accessible_medication_ids(session, principal)
    if scope is not None and medication.id not in scope:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="medication not found")
    return medication


def require_regimen_access(session: Session, principal: Principal, regimen_id: UUID) -> Regimen:
    regimen = session.scalar(
        select(Regimen).where(
            Regimen.id == regimen_id,
            Regimen.household_id == principal.household_id,
        )
    )
    if regimen is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="regimen not found")
    scope = accessible_profile_ids(session, principal)
    if scope is not None and regimen.profile_id not in scope:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="regimen not found")
    return regimen
