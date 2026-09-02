"""Manager-controlled account-to-profile authorization."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import AwareDatetime, BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from dosehearth.access import (
    PROFILE_GRANT_ACTIONS,
    PROFILE_RECORD_CATEGORIES,
    grantable_actions,
)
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
    actions: list[str] | None = None
    record_categories: list[str] | None = None
    valid_from: AwareDatetime | None = None
    expires_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def _valid_grant(self) -> ProfileGrantRequest:
        unknown_actions = set(self.actions or ()) - PROFILE_GRANT_ACTIONS
        unknown_categories = set(self.record_categories or ()) - PROFILE_RECORD_CATEGORIES
        if unknown_actions:
            raise ValueError(f"unknown grant actions: {', '.join(sorted(unknown_actions))}")
        if unknown_categories:
            raise ValueError(f"unknown record categories: {', '.join(sorted(unknown_categories))}")
        if self.valid_from and self.expires_at and self.expires_at <= self.valid_from:
            raise ValueError("expires_at must be after valid_from")
        return self


class ProfileGrantResponse(BaseModel):
    id: UUID
    profile_id: UUID
    actions: list[str]
    record_categories: list[str]
    valid_from: datetime
    expires_at: datetime | None
    revoked_at: datetime | None


class ProfileAccessResponse(BaseModel):
    account_id: UUID
    login_name: str
    display_name: str
    role: str
    self_profile_id: UUID | None
    granted_profile_ids: list[UUID]
    grants: list[ProfileGrantResponse] = Field(default_factory=list)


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
    grant_rows = list(
        session.scalars(
            select(ProfileAccessGrant)
            .where(
                ProfileAccessGrant.household_id == membership.household_id,
                ProfileAccessGrant.account_id == account.id,
            )
            .order_by(ProfileAccessGrant.profile_id, ProfileAccessGrant.created_at)
        )
    )
    grants = [item for item in grant_rows if item.is_current()]
    return ProfileAccessResponse(
        account_id=account.id,
        login_name=account.login_name,
        display_name=account.display_name,
        role=membership.role,
        self_profile_id=self_profile_id,
        granted_profile_ids=[item.profile_id for item in grants],
        grants=[
            ProfileGrantResponse(
                id=item.id,
                profile_id=item.profile_id,
                actions=item.actions,
                record_categories=item.record_categories,
                valid_from=item.valid_from,
                expires_at=item.expires_at,
                revoked_at=item.revoked_at,
            )
            for item in grant_rows
        ],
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
    default_actions = (
        [
            "view_schedule",
            "log_dose",
            "view_inventory",
            "view_documents",
            "view_attention",
            "acknowledge_attention",
        ]
        if membership.role == "caregiver"
        else ["view_schedule", "view_inventory", "view_documents"]
    )
    default_categories = ["medications", "doses", "inventory", "documents"]
    # Reject explicitly requested actions this role can never exercise. Several
    # capability-gated endpoints also sit behind a role dependency that runs
    # before the per-profile capability check, so e.g. a guest granted log_dose
    # is rejected by RequireCaregiver long before the grant is consulted: the
    # manager sees a grant that succeeded and is displayed in the editor, while
    # the account it was granted to gets 403 on every attempt to use it.
    if payload.actions is not None:
        usable = grantable_actions(membership.role)
        unusable = sorted(set(payload.actions) - usable)
        if unusable:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"a {membership.role} account cannot exercise these actions: "
                    f"{', '.join(unusable)}"
                ),
            )
    valid_from = payload.valid_from or datetime.now(UTC)
    if payload.expires_at is not None and payload.expires_at <= datetime.now(UTC):
        raise HTTPException(status_code=422, detail="expires_at must be in the future")
    # `payload.actions or default_actions` would replace an explicitly
    # submitted empty list -- meant to remove all effective permissions
    # while keeping the profile grant -- with the broad role defaults,
    # since Pydantic accepts `[]` here just as validly as a populated
    # list. Apply defaults only when the field was omitted entirely.
    granted_actions = (
        payload.actions if payload.actions is not None else default_actions
    )
    granted_categories = (
        payload.record_categories
        if payload.record_categories is not None
        else default_categories
    )
    if existing is None:
        session.add(
            ProfileAccessGrant(
                household_id=principal.household_id,
                account_id=account.id,
                profile_id=profile.id,
                actions=sorted(set(granted_actions)),
                record_categories=sorted(set(granted_categories)),
                valid_from=valid_from,
                expires_at=payload.expires_at,
                created_by=principal.account_id,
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
    else:
        existing.actions = sorted(set(granted_actions))
        existing.record_categories = sorted(set(granted_categories))
        existing.valid_from = valid_from
        existing.expires_at = payload.expires_at
        existing.created_by = principal.account_id
        existing.revoked_at = None
        record_audit(
            session,
            principal.household_id,
            principal.account_id,
            "profile_access.updated",
            "account",
            account.id,
            {
                "profile_id": str(profile.id),
                "actions": existing.actions,
                "record_categories": existing.record_categories,
                "valid_from": valid_from.isoformat(),
                "expires_at": payload.expires_at.isoformat() if payload.expires_at else None,
            },
            security_mandatory=True,
        )
    session.flush()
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
        grant.revoked_at = datetime.now(UTC)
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
