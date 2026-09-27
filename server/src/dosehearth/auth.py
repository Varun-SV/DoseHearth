"""Request authentication, household scoping, and role enforcement."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from dosehearth.db import get_db, set_household_context
from dosehearth.models import (
    Account,
    AuthSession,
    Household,
    Membership,
    SessionTokenDirectory,
    TenantDirectory,
)
from dosehearth.security import generate_session_token, hash_session_token, verify_password

# Roles ordered from most to least privileged. Every mutation states the
# minimum role it needs; read endpoints accept any current membership.
ROLE_RANK = {"manager": 3, "member": 2, "caregiver": 1, "guest": 0}
BROWSER_SESSION_COOKIE = "dosehearth_session"
BROWSER_CSRF_COOKIE = "dosehearth_csrf"
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})

# The single sign-in rejection. Every failed-login path must raise exactly
# this object -- same status, same detail, same headers. A second, separately
# worded 401 elsewhere is an enumeration oracle even when the timing matches,
# because the caller can simply read which message came back.
INVALID_CREDENTIALS = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="invalid login name or password",
    headers={"WWW-Authenticate": "Bearer"},
)
_INVALID_CREDENTIALS = INVALID_CREDENTIALS
_NOT_AUTHENTICATED = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="authentication required",
    headers={"WWW-Authenticate": "Bearer"},
)


def session_lifetime() -> timedelta:
    hours = int(os.getenv("DOSEHEARTH_SESSION_HOURS", "12"))
    if hours <= 0:
        raise ValueError("DOSEHEARTH_SESSION_HOURS must be positive")
    return timedelta(hours=hours)


@dataclass(frozen=True, slots=True)
class Principal:
    """The authenticated caller, already scoped to a single household."""

    account: Account
    household_id: UUID
    role: str
    session_id: UUID
    auth_source: str = "bearer"
    household_slug: str = ""

    @property
    def account_id(self) -> UUID:
        return self.account.id

    @property
    def must_change_password(self) -> bool:
        return self.account.password_reset_required

    def has_role(self, minimum: str) -> bool:
        return ROLE_RANK.get(self.role, -1) >= ROLE_RANK[minimum]


def authenticate(
    session: Session,
    login_name: str,
    password: str,
    *,
    household_id: UUID | None = None,
) -> tuple[Account, Membership]:
    statement = select(Account).where(Account.login_name == login_name)
    if household_id is not None:
        set_household_context(session, household_id)
        statement = statement.where(Account.household_id == household_id)
    account = session.scalar(statement)
    if account is None:
        # Run a verification against a dummy digest anyway so that a missing
        # account and a wrong password take comparable time.
        verify_password(password, "scrypt$32768$8$1$00$00")
        raise _INVALID_CREDENTIALS
    if not verify_password(password, account.password_hash):
        raise _INVALID_CREDENTIALS
    if not account.is_active:
        raise _INVALID_CREDENTIALS

    membership_statement = select(Membership).where(
        Membership.account_id == account.id,
        Membership.expires_at.is_(None) | (Membership.expires_at > datetime.now(UTC)),
    )
    if household_id is not None:
        membership_statement = membership_statement.where(Membership.household_id == household_id)
    memberships = list(session.scalars(membership_statement))
    membership = memberships[0] if len(memberships) == 1 else None
    if membership is None:
        if len(memberships) > 1:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="select a household before signing in",
            )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="account has no current household membership",
        )
    return account, membership


def issue_session(
    session: Session,
    account: Account,
    membership: Membership,
    *,
    client_label: str | None = None,
    browser: bool = False,
) -> tuple[str, str | None, AuthSession]:
    token = generate_session_token()
    csrf_token = generate_session_token() if browser else None
    record = AuthSession(
        account_id=account.id,
        household_id=membership.household_id,
        token_hash=hash_session_token(token),
        csrf_token_hash=hash_session_token(csrf_token) if csrf_token else None,
        client_label=client_label,
        expires_at=datetime.now(UTC) + session_lifetime(),
    )
    session.add(record)
    session.flush()
    session.add(
        SessionTokenDirectory(
            token_hash=record.token_hash,
            household_id=record.household_id,
            auth_session_id=record.id,
            expires_at=record.expires_at,
        )
    )
    return token, csrf_token, record


def revoke_session(session: Session, session_id: UUID) -> None:
    record = session.get(AuthSession, session_id)
    if record is not None and record.revoked_at is None:
        record.revoked_at = datetime.now(UTC)
        session.execute(
            SessionTokenDirectory.__table__.delete().where(
                SessionTokenDirectory.auth_session_id == record.id
            )
        )


def _bearer_token(authorization: str | None) -> str:
    if not authorization:
        raise _NOT_AUTHENTICATED
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise _NOT_AUTHENTICATED
    return token.strip()


def get_principal(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    session: Session = Depends(get_db),
) -> Principal:
    auth_source = "bearer"
    if authorization:
        token = _bearer_token(authorization)
    else:
        token = request.cookies.get(BROWSER_SESSION_COOKIE, "").strip()
        if not token:
            raise _NOT_AUTHENTICATED
        auth_source = "cookie"
    token_hash = hash_session_token(token)
    directory = session.get(SessionTokenDirectory, token_hash)
    if directory is None or directory.expires_at <= datetime.now(UTC):
        raise _NOT_AUTHENTICATED
    set_household_context(session, directory.household_id)
    record = session.scalar(
        select(AuthSession).where(
            AuthSession.id == directory.auth_session_id,
            AuthSession.token_hash == token_hash,
            AuthSession.household_id == directory.household_id,
        )
    )
    if record is None or not record.is_usable():
        raise _NOT_AUTHENTICATED

    account = session.get(Account, record.account_id)
    if account is None or not account.is_active:
        raise _NOT_AUTHENTICATED

    membership = session.scalar(
        select(Membership).where(
            Membership.account_id == account.id,
            Membership.household_id == record.household_id,
        )
    )
    if membership is None or not membership.is_current():
        # A caregiver grant that lapsed mid-session loses access immediately
        # rather than at token expiry.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="household membership is no longer current",
        )

    household = session.get(Household, record.household_id)
    if household is None:
        raise _NOT_AUTHENTICATED

    if auth_source == "cookie" and request.method.upper() not in _SAFE_METHODS:
        csrf_token = request.headers.get("X-CSRF-Token", "").strip()
        csrf_cookie = request.cookies.get(BROWSER_CSRF_COOKIE, "").strip()
        valid = bool(
            csrf_token
            and csrf_cookie
            and record.csrf_token_hash
            and secrets.compare_digest(csrf_token, csrf_cookie)
            and secrets.compare_digest(hash_session_token(csrf_token), record.csrf_token_hash)
        )
        if not valid:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="missing or invalid browser request token",
            )

    _touch(record)
    return Principal(
        account=account,
        household_id=record.household_id,
        role=membership.role,
        session_id=record.id,
        auth_source=auth_source,
        household_slug=household.slug,
    )


# Recording activity on every request would turn each read into a write. A
# minute's resolution is enough to tell a stale session from a live one when
# someone is deciding which device to revoke.
_ACTIVITY_RESOLUTION = timedelta(minutes=1)


def _touch(record: AuthSession) -> None:
    moment = datetime.now(UTC)
    if record.last_used_at is None or moment - record.last_used_at > _ACTIVITY_RESOLUTION:
        record.last_used_at = moment


def get_active_principal(
    principal: Annotated[Principal, Depends(get_principal)],
) -> Principal:
    """Reject a caller who is still carrying a manager-set password.

    A password chosen by someone else is a handover secret, not a credential.
    Until the holder replaces it, the session may reach only the endpoints that
    let them do so — otherwise a manager could read and write a member's
    medication records through a password they set themselves.
    """

    if principal.must_change_password:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="this password was set by someone else and must be replaced before continuing",
            headers={"X-DoseHearth-Password-Reset-Required": "true"},
        )
    return principal


# The default for every endpoint. The few that exist so a person can replace
# their own password depend on get_principal directly instead.
CurrentPrincipal = Annotated[Principal, Depends(get_active_principal)]
AnyPrincipal = Annotated[Principal, Depends(get_principal)]


def require_role(minimum: str):
    """Dependency factory enforcing a minimum role within the household."""

    if minimum not in ROLE_RANK:
        raise ValueError(f"unknown role: {minimum}")

    def dependency(principal: CurrentPrincipal) -> Principal:
        if not principal.has_role(minimum):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"this action requires the {minimum} role",
            )
        return principal

    return dependency


RequireManager = Annotated[Principal, Depends(require_role("manager"))]
RequireMember = Annotated[Principal, Depends(require_role("member"))]
RequireCaregiver = Annotated[Principal, Depends(require_role("caregiver"))]


def household_exists(session: Session) -> bool:
    return session.scalar(select(TenantDirectory.household_id).limit(1)) is not None
