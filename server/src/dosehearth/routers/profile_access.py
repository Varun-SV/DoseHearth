"""Manager-controlled account-to-profile authorization."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from dosehearth.access_models import AccountProfileLink, ProfileAccessGrant
from dosehearth.auth import RequireManager
from dosehearth.db import get_db
from dosehearth.models import Account, Membership, Profile
from dosehearth.services import record_audit

router = APIRouter(prefix="/api/v1", tags=["profile access"])


class ProfileLinkRequest(BaseModel):
    profile_id: UUID


class ProfileGrantRequest(BaseModel):
    profile_id: UUID


class ProfileAccessResponse(BaseModel):
    account_id: UUID
    login_name: str
    display_name: str
    role: str
    self_profile_id: UUID | None
    granted_profile_ids: list[UUID]


def _membership(
    session: Session, household_id: UUID, account_id: UUID
) -> tuple[Account, Membership]:
    row = session.execute(
        select(Account, Membership)
        .join(Membership, Membership.account_id == Account.id)
        .where(
            Membership.household_id == household_id,
            Account.id == account_id,
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="member not found")
    return row


def _profile(session: Session, household_id: UUID, profile_id: UUID) -> Profile:
    profile = session.scalar(
        select(Profile).where(Profile.id == profile_id, Profile.household_id == household_id)
    )
    if profile is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="profile not found")
    return profile


def _response(session: Session, account: Account, membership: Membership) -> ProfileAccessResponse:
    self_profile_id = session.scalar(
        select(AccountProfileLink.profile_id).where(
            AccountProfileLink.household_id == membership.household_id,
            AccountProfileLink.account_id == account.id,
        )
    )
    grants = list(
        session.scalars(
            select(ProfileAccessGrant.profile_id)
            .where(
                ProfileAccessGrant.household_id == membership.household_id,
                ProfileAccessGrant.account_id == account.id,
            )
            .order_by(ProfileAccessGrant.profile_id)
        )
    )
    return ProfileAccessResponse(
        account_id=account.id,
        login_name=account.login_name,
        display_name=account.display_name,
        role=membership.role,
        self_profile_id=self_profile_id,
        granted_profile_ids=grants,
    )


@router.get("/profile-access", response_model=list[ProfileAccessResponse])
def list_profile_access(
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> list[ProfileAccessResponse]:
    rows = session.execute(
        select(Account, Membership)
        .join(Membership, Membership.account_id == Account.id)
        .where(Membership.household_id == principal.household_id)
        .order_by(Account.display_name)
    ).all()
    return [_response(session, account, membership) for account, membership in rows]


@router.post("/members/{account_id}/profile-link", response_model=ProfileAccessResponse)
def set_self_profile(
    account_id: UUID,
    payload: ProfileLinkRequest,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> ProfileAccessResponse:
    account, membership = _membership(session, principal.household_id, account_id)
    if membership.role not in {"manager", "member"}:
        raise HTTPException(
            status_code=422,
            detail=(
                "caregiver and guest accounts use delegated profile grants, not a self-profile link"
            ),
        )
    profile = _profile(session, principal.household_id, payload.profile_id)
    claimed = session.scalar(
        select(AccountProfileLink).where(
            AccountProfileLink.household_id == principal.household_id,
            AccountProfileLink.profile_id == profile.id,
            AccountProfileLink.account_id != account.id,
        )
    )
    if claimed is not None:
        raise HTTPException(
            status_code=409, detail="that profile is already linked to another account"
        )

    link = session.scalar(
        select(AccountProfileLink).where(
            AccountProfileLink.household_id == principal.household_id,
            AccountProfileLink.account_id == account.id,
        )
    )
    if link is None:
        link = AccountProfileLink(
            household_id=principal.household_id,
            account_id=account.id,
            profile_id=profile.id,
        )
        session.add(link)
    else:
        link.profile_id = profile.id
    session.flush()
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "profile_access.self_linked",
        "account",
        account.id,
        {"profile_id": str(profile.id)},
        security_mandatory=True,
    )
    return _response(session, account, membership)


@router.delete(
    "/members/{account_id}/profile-link",
    status_code=status.HTTP_204_NO_CONTENT,
)
def clear_self_profile(
    account_id: UUID,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> None:
    account, membership = _membership(session, principal.household_id, account_id)
    if membership.role not in {"manager", "member"}:
        raise HTTPException(
            status_code=422,
            detail=(
                "caregiver and guest accounts use delegated profile grants, not a self-profile link"
            ),
        )
    link = session.scalar(
        select(AccountProfileLink).where(
            AccountProfileLink.household_id == principal.household_id,
            AccountProfileLink.account_id == account.id,
        )
    )
    if link is not None:
        previous_profile_id = link.profile_id
        session.delete(link)
        record_audit(
            session,
            principal.household_id,
            principal.account_id,
            "profile_access.self_unlinked",
            "account",
            account.id,
            {"profile_id": str(previous_profile_id)},
            security_mandatory=True,
        )


@router.post("/members/{account_id}/profile-grants", response_model=ProfileAccessResponse)
def grant_profile(
    account_id: UUID,
    payload: ProfileGrantRequest,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> ProfileAccessResponse:
    account, membership = _membership(session, principal.household_id, account_id)
    if membership.role not in {"caregiver", "guest"}:
        raise HTTPException(
            status_code=422,
            detail="delegated profile grants are only valid for caregiver and guest accounts",
        )
    profile = _profile(session, principal.household_id, payload.profile_id)
    existing = session.scalar(
        select(ProfileAccessGrant).where(
            ProfileAccessGrant.household_id == principal.household_id,
            ProfileAccessGrant.account_id == account.id,
            ProfileAccessGrant.profile_id == profile.id,
        )
    )
    if existing is None:
        session.add(
            ProfileAccessGrant(
                household_id=principal.household_id,
                account_id=account.id,
                profile_id=profile.id,
            )
        )
        session.flush()
        record_audit(
            session,
            principal.household_id,
            principal.account_id,
            "profile_access.granted",
            "account",
            account.id,
            {"profile_id": str(profile.id)},
            security_mandatory=True,
        )
    return _response(session, account, membership)


@router.delete(
    "/members/{account_id}/profile-grants/{profile_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def revoke_profile_grant(
    account_id: UUID,
    profile_id: UUID,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> None:
    _membership(session, principal.household_id, account_id)
    grant = session.scalar(
        select(ProfileAccessGrant).where(
            ProfileAccessGrant.household_id == principal.household_id,
            ProfileAccessGrant.account_id == account_id,
            ProfileAccessGrant.profile_id == profile_id,
        )
    )
    if grant is not None:
        session.delete(grant)
        record_audit(
            session,
            principal.household_id,
            principal.account_id,
            "profile_access.revoked",
            "account",
            account_id,
            {"profile_id": str(profile_id)},
            security_mandatory=True,
        )
