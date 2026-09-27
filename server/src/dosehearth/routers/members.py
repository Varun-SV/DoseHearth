"""Household membership: who has an account, with what role, and for how long.

Until this existed a household could only ever have the one account created
during setup, which left the role model unreachable and made a forgotten
password an unrecoverable lockout.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from dosehearth import throttle
from dosehearth.auth import AnyPrincipal, RequireManager
from dosehearth.db import get_db
from dosehearth.models import (
    Account,
    AuthSession,
    Household,
    Membership,
    SessionTokenDirectory,
)
from dosehearth.routers.auth import resolve_client_ip
from dosehearth.schemas import (
    MemberCreate,
    MemberResponse,
    PasswordChange,
    PasswordResetRequest,
)
from dosehearth.security import hash_password, verify_password
from dosehearth.services import record_audit

router = APIRouter(prefix="/api/v1", tags=["household members"])


def _throttle_scope(household_slug: str) -> str:
    if os.getenv("DOSEHEARTH_DEPLOYMENT_MODE", "single_household") == "multi_household":
        return household_slug
    return "single-household"


def _response(account: Account, membership: Membership) -> MemberResponse:
    return MemberResponse(
        account_id=account.id,
        login_name=account.login_name,
        display_name=account.display_name,
        role=membership.role,
        expires_at=membership.expires_at,
        disabled_at=account.disabled_at,
        password_reset_required=account.password_reset_required,
        created_at=account.created_at,
    )


def _membership(session: Session, household_id: UUID, account_id: UUID) -> Membership:
    membership = session.scalar(
        select(Membership).where(
            Membership.household_id == household_id,
            Membership.account_id == account_id,
        )
    )
    if membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="member not found")
    return membership


def _count_active_managers(
    session: Session, household_id: UUID, *, permanent_only: bool = False
) -> int:
    # A manager grant can itself expire (the same role model that gives
    # caregivers time-limited access applies here too), and an expired one
    # authenticates no better than a disabled account.
    conditions = [
        Membership.household_id == household_id,
        Membership.role == "manager",
        Account.disabled_at.is_(None),
        or_(Membership.expires_at.is_(None), Membership.expires_at > datetime.now(UTC)),
    ]
    if permanent_only:
        conditions.append(Membership.expires_at.is_(None))
    return int(
        session.scalar(
            select(func.count())
            .select_from(Membership)
            .join(Account, Account.id == Membership.account_id)
            .where(*conditions)
        )
        or 0
    )


def _lock_household(session: Session, household_id: UUID) -> None:
    """Serialize concurrent manager-count decisions for one household.

    Without this, two managers disabling each other at the same moment can
    each read "two active managers" before either commits, and both
    succeed — leaving none. The lock is released when the request's
    transaction commits.
    """

    session.execute(select(Household.id).where(Household.id == household_id).with_for_update())


def _guard_last_manager(session: Session, household_id: UUID, membership: Membership) -> None:
    """Refuse a change that would leave the household with no manager.

    Without this a manager can lock every person out of their own medication
    records, with no way back in short of editing the database by hand.
    """

    if membership.role != "manager":
        return
    if not membership.is_current():
        # Already inactive — disabling it changes nothing about how many
        # managers can actually sign in, so it isn't gated by this at all.
        return
    if _count_active_managers(session, household_id) <= 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="this is the household's only active manager; promote someone else first",
        )
    # A time-limited manager grant is not a safety net: it lapses on its own,
    # which would leave the household with none if this permanent manager
    # steps down believing someone else can still sign in indefinitely.
    if (
        membership.expires_at is None
        and _count_active_managers(session, household_id, permanent_only=True) <= 1
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "no other manager has permanent access; promote someone with a permanent "
                "grant first, or the household could lose all manager access when a "
                "temporary one expires"
            ),
        )


@router.get("/members", response_model=list[MemberResponse])
def list_members(
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> list[MemberResponse]:
    rows = session.execute(
        select(Account, Membership)
        .join(Membership, Membership.account_id == Account.id)
        .where(Membership.household_id == principal.household_id)
        .order_by(Account.display_name)
    ).all()
    return [_response(account, membership) for account, membership in rows]


@router.post("/members", response_model=MemberResponse, status_code=status.HTTP_201_CREATED)
def create_member(
    payload: MemberCreate,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> MemberResponse:
    """Add a person to the household.

    The starting password is handed over out of band and is marked as needing
    replacement, so it grants a sign-in and nothing else.
    """

    login_name = payload.login_name.strip()
    existing = session.scalar(
        select(Account).where(
            Account.household_id == principal.household_id,
            Account.login_name == login_name,
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="that login name is already taken"
        )
    if payload.expires_at is not None and payload.expires_at <= datetime.now(UTC):
        raise HTTPException(status_code=422, detail="expires_at must be in the future")

    account = Account(
        household_id=principal.household_id,
        login_name=login_name,
        display_name=payload.display_name,
        password_hash=hash_password(payload.initial_password),
        password_reset_required=True,
    )
    session.add(account)
    session.flush()

    membership = Membership(
        household_id=principal.household_id,
        account_id=account.id,
        role=payload.role,
        expires_at=payload.expires_at,
    )
    session.add(membership)
    session.flush()

    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "member.created",
        "account",
        account.id,
        {
            "role": payload.role,
            "expires_at": payload.expires_at.isoformat() if payload.expires_at else None,
        },
        security_mandatory=True,
    )
    return _response(account, membership)


@router.post("/members/{account_id}/disable", response_model=MemberResponse)
def disable_member(
    account_id: UUID,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> MemberResponse:
    """Revoke someone's access, keeping their recorded history intact."""

    membership = _membership(session, principal.household_id, account_id)
    account = session.get(Account, account_id)
    assert account is not None

    if account.disabled_at is None:
        _lock_household(session, principal.household_id)
        _guard_last_manager(session, principal.household_id, membership)
        account.disabled_at = datetime.now(UTC)
        # Disabling must end access now, not whenever the token happens to
        # expire, so every live session for the account is revoked.
        _revoke_all_sessions(session, account_id)
        record_audit(
            session,
            principal.household_id,
            principal.account_id,
            "member.disabled",
            "account",
            account_id,
            security_mandatory=True,
        )
    return _response(account, membership)


@router.post("/members/{account_id}/enable", response_model=MemberResponse)
def enable_member(
    account_id: UUID,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> MemberResponse:
    membership = _membership(session, principal.household_id, account_id)
    account = session.get(Account, account_id)
    assert account is not None

    if account.disabled_at is not None:
        account.disabled_at = None
        record_audit(
            session,
            principal.household_id,
            principal.account_id,
            "member.enabled",
            "account",
            account_id,
            security_mandatory=True,
        )
    return _response(account, membership)


@router.post("/members/{account_id}/reset-password", response_model=MemberResponse)
def reset_member_password(
    account_id: UUID,
    payload: PasswordResetRequest,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> MemberResponse:
    """Set a replacement password for someone who is locked out.

    This is the household's recovery path. The new password is marked as
    needing replacement so the manager who set it cannot keep using it.
    """

    membership = _membership(session, principal.household_id, account_id)
    account = session.get(Account, account_id)
    assert account is not None

    account.password_hash = hash_password(payload.new_password)
    account.password_reset_required = True
    _revoke_all_sessions(session, account_id)
    # A member who reached the sign-in throttle before asking for a reset
    # would otherwise still be blocked on their very first attempt with the
    # new password, until the old failures aged out on their own.
    throttle.mark_recovered(
        session,
        account.login_name,
        scope_key=_throttle_scope(principal.household_slug),
    )
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "member.password_reset",
        "account",
        account_id,
        security_mandatory=True,
    )
    return _response(account, membership)


@router.post("/auth/password", status_code=status.HTTP_204_NO_CONTENT)
def change_own_password(
    payload: PasswordChange,
    principal: AnyPrincipal,
    request: Request,
    session: Session = Depends(get_db),
) -> None:
    """Replace your own password.

    Reachable while `password_reset_required` is set, because it is the only
    way out of that state.
    """

    account = session.get(Account, principal.account_id)
    assert account is not None

    # A valid bearer token otherwise gets unlimited scrypt-backed guesses at
    # the current password, same threat as sign-in — a stolen token could
    # convert temporary session access into a lasting password takeover.
    client_ip = resolve_client_ip(request)
    throttle_scope = _throttle_scope(principal.household_slug)
    state = throttle.check(
        session,
        account.login_name,
        client_ip,
        scope_key=throttle_scope,
    )
    if state.blocked:
        seconds = int(state.retry_after.total_seconds()) if state.retry_after else 60
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="too many attempts; try again later",
            headers={"Retry-After": str(max(seconds, 1))},
        )

    if not verify_password(payload.current_password, account.password_hash):
        throttle.record(
            session,
            account.login_name,
            client_ip,
            successful=False,
            scope_key=throttle_scope,
        )
        throttle.prune(session)
        session.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="the current password is incorrect"
        )
    if payload.new_password == payload.current_password:
        raise HTTPException(
            status_code=422, detail="the new password must differ from the current one"
        )

    throttle.record(
        session,
        account.login_name,
        client_ip,
        successful=True,
        scope_key=throttle_scope,
    )
    account.password_hash = hash_password(payload.new_password)
    account.password_reset_required = False
    # Every other session predates the change; a stolen token must not outlive
    # the password it was obtained with.
    _revoke_all_sessions(session, account.id, keep=principal.session_id)
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "account.password_changed",
        "account",
        account.id,
        security_mandatory=True,
    )


def _revoke_all_sessions(session: Session, account_id: UUID, keep: UUID | None = None) -> int:
    records = session.scalars(
        select(AuthSession).where(
            AuthSession.account_id == account_id,
            AuthSession.revoked_at.is_(None),
        )
    )
    moment = datetime.now(UTC)
    revoked = 0
    for record in records:
        if keep is not None and record.id == keep:
            continue
        record.revoked_at = moment
        session.execute(
            SessionTokenDirectory.__table__.delete().where(
                SessionTokenDirectory.auth_session_id == record.id
            )
        )
        revoked += 1
    return revoked
