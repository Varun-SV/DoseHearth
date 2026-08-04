"""First-run setup and session management."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from dosehearth.auth import (
    CurrentPrincipal,
    authenticate,
    household_exists,
    issue_session,
    revoke_session,
)
from dosehearth.db import get_db
from dosehearth.models import Account, Household, Membership, Profile
from dosehearth.schemas import (
    LoginRequest,
    PrincipalResponse,
    SessionResponse,
    SetupRequest,
)
from dosehearth.security import hash_password
from dosehearth.services import record_audit

router = APIRouter(prefix="/api/v1", tags=["authentication"])


@router.get("/setup/status")
def setup_status(session: Session = Depends(get_db)) -> dict[str, bool]:
    """Lets the web shell decide between the setup wizard and the login form."""

    return {"configured": household_exists(session)}


@router.post("/setup", response_model=SessionResponse, status_code=status.HTTP_201_CREATED)
def run_setup(payload: SetupRequest, session: Session = Depends(get_db)) -> SessionResponse:
    """Create the household and its first manager.

    Only available while the server is unconfigured. Once a household exists
    this returns 409 so an exposed server cannot be claimed by a stranger.
    """

    if household_exists(session):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="this server is already configured",
        )

    household = Household(
        name=payload.household_name,
        default_timezone=payload.default_timezone,
    )
    session.add(household)
    session.flush()

    account = Account(
        login_name=payload.manager_login_name,
        display_name=payload.manager_display_name,
        password_hash=hash_password(payload.manager_password),
    )
    session.add(account)
    session.flush()

    membership = Membership(
        household_id=household.id,
        account_id=account.id,
        role="manager",
    )
    session.add(membership)

    # A manager is a person in the household, so give them a profile to hang
    # their own regimens on without a second setup step.
    session.add(
        Profile(
            household_id=household.id,
            profile_type="adult",
            display_name=payload.manager_display_name,
            timezone=payload.default_timezone,
        )
    )
    session.flush()

    record_audit(
        session,
        household.id,
        account.id,
        "household.created",
        "household",
        household.id,
        security_mandatory=True,
    )

    token, record = issue_session(session, account, membership)
    return SessionResponse(
        access_token=token,
        expires_at=record.expires_at,
        household_id=household.id,
        role="manager",
        display_name=account.display_name,
    )


@router.post("/auth/login", response_model=SessionResponse)
def login(payload: LoginRequest, session: Session = Depends(get_db)) -> SessionResponse:
    account, membership = authenticate(session, payload.login_name, payload.password)
    token, record = issue_session(session, account, membership)
    record_audit(
        session,
        membership.household_id,
        account.id,
        "session.started",
        "account",
        account.id,
        security_mandatory=True,
    )
    return SessionResponse(
        access_token=token,
        expires_at=record.expires_at,
        household_id=membership.household_id,
        role=membership.role,
        display_name=account.display_name,
    )


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(principal: CurrentPrincipal, session: Session = Depends(get_db)) -> None:
    revoke_session(session, principal.session_id)
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "session.ended",
        "account",
        principal.account_id,
        security_mandatory=True,
    )


@router.get("/auth/me", response_model=PrincipalResponse)
def whoami(principal: CurrentPrincipal) -> PrincipalResponse:
    return PrincipalResponse(
        account_id=principal.account_id,
        login_name=principal.account.login_name,
        display_name=principal.account.display_name,
        household_id=principal.household_id,
        role=principal.role,
    )
