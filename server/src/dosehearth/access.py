"""Central profile-level authorization policy.

Managers can administer every profile in their current household. A normal
member can see only the profile explicitly linked to that account. Caregivers
and guests see only explicitly granted profiles. Missing links/grants fail
closed.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from dosehearth.access_models import AccountProfileLink, ProfileAccessGrant
from dosehearth.auth import Principal
from dosehearth.models import Medication, Profile, Regimen

PROFILE_GRANT_ACTIONS = frozenset(
    {
        "view_schedule",
        "log_dose",
        "view_inventory",
        "manage_inventory",
        "view_documents",
        "upload_documents",
        "view_records",
        "view_attention",
        "acknowledge_attention",
        "create_emergency_share",
    }
)
PROFILE_RECORD_CATEGORIES = frozenset(
    {"medications", "doses", "inventory", "documents", "records", "emergency"}
)
MEMBER_ACTIONS = PROFILE_GRANT_ACTIONS - {
    "view_attention",
    "acknowledge_attention",
    "create_emergency_share",
}
MEMBER_CATEGORIES = PROFILE_RECORD_CATEGORIES

# Which actions each delegated role can actually exercise.
#
# Several capability-gated endpoints also sit behind a *role* dependency
# (RequireCaregiver, RequireManager) that runs before the per-profile
# capability check ever happens. Granting one of those actions to a role the
# dependency rejects produces a grant the account can never use, while the
# manager who granted it sees it succeed and appear in the UI. These sets
# keep the grant API honest about what a grant will actually buy.
#
# Guests are rejected by RequireCaregiver, so every write-ish or
# attention action is dead for them; they keep the read-only actions whose
# endpoints take CurrentPrincipal. upload_documents stays grantable because
# the upload endpoint itself takes CurrentPrincipal.
GUEST_ACTIONS = frozenset(
    {
        "view_schedule",
        "view_inventory",
        "view_documents",
        "upload_documents",
        "view_records",
    }
)
# Caregivers pass RequireCaregiver but not RequireManager, and creating an
# emergency share is manager-only.
CAREGIVER_ACTIONS = PROFILE_GRANT_ACTIONS - {"create_emergency_share"}


def grantable_actions(role: str) -> frozenset[str]:
    """Actions a delegated grant can usefully carry for ``role``."""

    if role == "guest":
        return GUEST_ACTIONS
    if role == "caregiver":
        return CAREGIVER_ACTIONS
    return PROFILE_GRANT_ACTIONS


def profile_scope_for_account(
    session: Session,
    household_id: UUID,
    account_id: UUID,
    role: str,
) -> tuple[str, tuple[UUID, ...]]:
    """Return the externally-visible profile scope for an account.

    The mode is deliberately explicit so clients never infer household access
    from an empty list. Managers receive ``household`` with no enumerated ids;
    members receive their single linked profile; caregivers/guests receive the
    exact delegated set. Missing links or grants fail closed as ``none``.
    """

    if role == "manager":
        return "household", ()
    if role == "member":
        profile_id = session.scalar(
            select(AccountProfileLink.profile_id).where(
                AccountProfileLink.household_id == household_id,
                AccountProfileLink.account_id == account_id,
            )
        )
        return ("self", (profile_id,)) if profile_id is not None else ("none", ())

    moment = datetime.now(UTC)
    profile_ids = tuple(
        session.scalars(
            select(ProfileAccessGrant.profile_id)
            .where(
                ProfileAccessGrant.household_id == household_id,
                ProfileAccessGrant.account_id == account_id,
                ProfileAccessGrant.revoked_at.is_(None),
                ProfileAccessGrant.valid_from <= moment,
                (
                    ProfileAccessGrant.expires_at.is_(None)
                    | (ProfileAccessGrant.expires_at > moment)
                ),
            )
            .order_by(ProfileAccessGrant.profile_id)
        )
    )
    return ("delegated", profile_ids) if profile_ids else ("none", ())


def profile_capabilities_for_account(
    session: Session,
    household_id: UUID,
    account_id: UUID,
    role: str,
) -> list[tuple[UUID, list[str], list[str], datetime | None]]:
    """Return the exact current per-profile capability contract for clients."""

    if role == "manager":
        return []
    if role == "member":
        profile_id = session.scalar(
            select(AccountProfileLink.profile_id).where(
                AccountProfileLink.household_id == household_id,
                AccountProfileLink.account_id == account_id,
            )
        )
        return (
            [
                (
                    profile_id,
                    sorted(MEMBER_ACTIONS),
                    sorted(MEMBER_CATEGORIES),
                    None,
                )
            ]
            if profile_id is not None
            else []
        )
    moment = datetime.now(UTC)
    grants = session.scalars(
        select(ProfileAccessGrant)
        .where(
            ProfileAccessGrant.household_id == household_id,
            ProfileAccessGrant.account_id == account_id,
            ProfileAccessGrant.revoked_at.is_(None),
            ProfileAccessGrant.valid_from <= moment,
            (ProfileAccessGrant.expires_at.is_(None) | (ProfileAccessGrant.expires_at > moment)),
        )
        .order_by(ProfileAccessGrant.profile_id)
    )
    return [
        (
            grant.profile_id,
            sorted(set(grant.actions)),
            sorted(set(grant.record_categories)),
            grant.expires_at,
        )
        for grant in grants
    ]


def accessible_profile_ids(session: Session, principal: Principal) -> set[UUID] | None:
    """Return authorized profile ids, or ``None`` for manager-wide access."""

    mode, profile_ids = profile_scope_for_account(
        session,
        principal.household_id,
        principal.account_id,
        principal.role,
    )
    if mode == "household":
        return None
    return set(profile_ids)


def accessible_profile_ids_for_capability(
    session: Session,
    principal: Principal,
    *,
    action: str,
    category: str,
) -> set[UUID] | None:
    """Return only profiles whose current grant carries both capabilities."""

    if action not in PROFILE_GRANT_ACTIONS or category not in PROFILE_RECORD_CATEGORIES:
        raise ValueError("unknown profile grant capability")
    if principal.role == "manager":
        return None
    if principal.role == "member":
        if action not in MEMBER_ACTIONS or category not in MEMBER_CATEGORIES:
            return set()
        return accessible_profile_ids(session, principal) or set()
    moment = datetime.now(UTC)
    grants = session.scalars(
        select(ProfileAccessGrant).where(
            ProfileAccessGrant.household_id == principal.household_id,
            ProfileAccessGrant.account_id == principal.account_id,
            ProfileAccessGrant.revoked_at.is_(None),
            ProfileAccessGrant.valid_from <= moment,
            (ProfileAccessGrant.expires_at.is_(None) | (ProfileAccessGrant.expires_at > moment)),
        )
    )
    return {
        grant.profile_id
        for grant in grants
        if action in grant.actions and category in grant.record_categories
    }


def require_profile_capability(
    session: Session,
    principal: Principal,
    profile_id: UUID,
    *,
    action: str,
    category: str,
) -> Profile:
    profile = require_profile_access(session, principal, profile_id)
    allowed = accessible_profile_ids_for_capability(
        session, principal, action=action, category=category
    )
    if allowed is not None and profile.id not in allowed:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="profile not found")
    return profile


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


def accessible_medication_ids(
    session: Session,
    principal: Principal,
    *,
    action: str = "view_schedule",
    category: str = "medications",
) -> set[UUID] | None:
    if principal.role == "manager":
        return None
    profiles = accessible_profile_ids_for_capability(
        session, principal, action=action, category=category
    )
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
    session: Session,
    principal: Principal,
    medication_id: UUID,
    *,
    action: str = "view_schedule",
    category: str = "medications",
) -> Medication:
    medication = session.scalar(
        select(Medication).where(
            Medication.id == medication_id,
            Medication.household_id == principal.household_id,
        )
    )
    if medication is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="medication not found")
    scope = accessible_medication_ids(session, principal, action=action, category=category)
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
