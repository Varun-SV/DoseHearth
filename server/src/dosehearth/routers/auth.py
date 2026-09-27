"""First-run setup and session management."""

from __future__ import annotations

import os
import re
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from dosehearth import throttle
from dosehearth.access import profile_capabilities_for_account, profile_scope_for_account
from dosehearth.auth import (
    BROWSER_CSRF_COOKIE,
    BROWSER_SESSION_COOKIE,
    INVALID_CREDENTIALS,
    AnyPrincipal,
    authenticate,
    household_exists,
    issue_session,
    revoke_session,
)
from dosehearth.db import get_db, set_household_context
from dosehearth.models import Account, Household, Membership, Profile, TenantDirectory
from dosehearth.schemas import (
    LoginRequest,
    PrincipalResponse,
    SessionResponse,
    SetupRequest,
)
from dosehearth.security import hash_password, verify_password
from dosehearth.services import record_audit

router = APIRouter(prefix="/api/v1", tags=["authentication"])


def _request_is_https(request: Request) -> bool:
    forwarded = request.headers.get("X-Forwarded-Proto", "").split(",", 1)[0].strip()
    return forwarded.lower() == "https" or request.url.scheme == "https"


def _set_browser_cookies(
    response: Response,
    request: Request,
    token: str,
    csrf_token: str,
    *,
    expires_at,
) -> None:
    secure = _request_is_https(request)
    max_age = max(1, int((expires_at - datetime.now(UTC)).total_seconds()))
    response.set_cookie(
        BROWSER_SESSION_COOKIE,
        token,
        max_age=max_age,
        expires=expires_at,
        path="/",
        secure=secure,
        httponly=True,
        samesite="strict",
    )
    response.set_cookie(
        BROWSER_CSRF_COOKIE,
        csrf_token,
        max_age=max_age,
        expires=expires_at,
        path="/",
        secure=secure,
        httponly=False,
        samesite="strict",
    )


def _clear_browser_cookies(response: Response) -> None:
    response.delete_cookie(BROWSER_SESSION_COOKIE, path="/", samesite="strict")
    response.delete_cookie(BROWSER_CSRF_COOKIE, path="/", samesite="strict")


class ProfileCapabilityResponse(BaseModel):
    profile_id: UUID
    actions: list[str]
    record_categories: list[str]
    expires_at: datetime | None


class ProfileScopeResponse(BaseModel):
    mode: Literal["household", "self", "delegated", "none"]
    profile_ids: list[UUID]
    capabilities: list[ProfileCapabilityResponse]


class ScopedSessionResponse(SessionResponse):
    profile_scope: ProfileScopeResponse


class ScopedPrincipalResponse(PrincipalResponse):
    profile_scope: ProfileScopeResponse


def _profile_scope(
    session: Session,
    household_id: UUID,
    account_id: UUID,
    role: str,
) -> ProfileScopeResponse:
    mode, profile_ids = profile_scope_for_account(
        session,
        household_id,
        account_id,
        role,
    )
    capabilities = [
        ProfileCapabilityResponse(
            profile_id=profile_id,
            actions=actions,
            record_categories=record_categories,
            expires_at=expires_at,
        )
        for profile_id, actions, record_categories, expires_at in (
            profile_capabilities_for_account(
                session,
                household_id,
                account_id,
                role,
            )
        )
    ]
    return ProfileScopeResponse(
        mode=mode,
        profile_ids=list(profile_ids),
        capabilities=capabilities,
    )


@router.get("/setup/status")
def setup_status(session: Session = Depends(get_db)) -> dict[str, bool | str]:
    """Lets the web shell decide between the setup wizard and the login form."""

    return {
        "configured": household_exists(session),
        "deployment_mode": os.getenv("DOSEHEARTH_DEPLOYMENT_MODE", "single_household"),
    }


def _slug(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")
    if len(cleaned) < 3:
        cleaned = f"home-{cleaned or 'household'}"
    return cleaned[:64].rstrip("-")


@router.post("/setup", response_model=ScopedSessionResponse, status_code=status.HTTP_201_CREATED)
def run_setup(
    payload: SetupRequest,
    request: Request,
    response: Response,
    session: Session = Depends(get_db),
) -> ScopedSessionResponse:
    """Create the household and its first manager.

    Only available while the server is unconfigured. Once a household exists
    this returns 409 so an exposed server cannot be claimed by a stranger.
    """

    if os.getenv("DOSEHEARTH_DEPLOYMENT_MODE", "single_household") == "multi_household":
        # household_exists() checks whether ANY household exists anywhere in
        # the cluster, which is meaningless here: a multi-household server is
        # expected to gain new tenants over its lifetime through the
        # supervised `dosehearth-server tenant create` path. Without this
        # check, a fresh multi-household deployment is briefly wide open --
        # before the operator provisions the first tenant, household_exists()
        # is false and this endpoint is unauthenticated, so any network
        # caller can create a household and manager session, claiming the
        # first tenant themselves.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="self-service setup is disabled in multi-household mode; "
            "use `dosehearth-server tenant create`",
        )

    if household_exists(session):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="this server is already configured",
        )

    household_id = uuid4()
    household_slug = payload.household_slug or _slug(payload.household_name)
    if session.scalar(select(TenantDirectory).where(TenantDirectory.slug == household_slug)):
        raise HTTPException(status_code=409, detail="that household identifier is already used")
    set_household_context(session, household_id)
    household = Household(
        id=household_id,
        slug=household_slug,
        name=payload.household_name,
        default_timezone=payload.default_timezone,
    )
    session.add(household)
    session.flush()
    session.add(TenantDirectory(household_id=household.id, slug=household.slug))

    account = Account(
        household_id=household.id,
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

    browser = payload.client_kind == "web"
    token, csrf_token, record = issue_session(session, account, membership, browser=browser)
    if browser:
        assert csrf_token is not None
        _set_browser_cookies(response, request, token, csrf_token, expires_at=record.expires_at)
    return ScopedSessionResponse(
        access_token="" if browser else token,
        expires_at=record.expires_at,
        account_id=account.id,
        household_id=household.id,
        household_slug=household.slug,
        role="manager",
        display_name=account.display_name,
        password_reset_required=account.password_reset_required,
        browser_session=browser,
        profile_scope=_profile_scope(session, household.id, account.id, "manager"),
    )


def resolve_client_ip(request: Request) -> str | None:
    """The caller's address as the proxy reports it.

    Caddy sets X-Forwarded-For in the shipped configuration. A client can forge
    the header when the server is exposed directly, which is why the
    per-address limit is a second line of defence rather than the only one.
    """

    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64] or None
    return request.client.host[:64] if request.client else None


@router.post("/auth/login", response_model=ScopedSessionResponse)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    session: Session = Depends(get_db),
) -> ScopedSessionResponse:
    client_ip = resolve_client_ip(request)
    deployment_mode = os.getenv("DOSEHEARTH_DEPLOYMENT_MODE", "single_household")
    throttle_scope = (
        payload.household_slug or "missing-household"
        if deployment_mode == "multi_household"
        else "single-household"
    )
    state = throttle.check(
        session,
        payload.login_name,
        client_ip,
        scope_key=throttle_scope,
    )
    if state.blocked:
        seconds = int(state.retry_after.total_seconds()) if state.retry_after else 60
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="too many sign-in attempts; try again later",
            headers={"Retry-After": str(max(seconds, 1))},
        )

    selected_household_id: UUID | None = None
    if deployment_mode == "multi_household":
        if not payload.household_slug:
            raise HTTPException(status_code=422, detail="household_slug is required")
        directory = session.scalar(
            select(TenantDirectory).where(TenantDirectory.slug == payload.household_slug)
        )
        if directory is None:
            # Do not reveal whether the slug or the credential was wrong, in
            # response text, headers, or timing. A valid slug with an unknown
            # login or wrong password reaches authenticate()'s own
            # dummy-digest verification below, so an unknown slug must pay
            # that same scrypt cost rather than returning immediately.
            #
            # Timing alone is not enough: raise the exact same exception
            # authenticate() raises, rather than a separately worded 401.
            # A distinct detail string ("invalid household, ...") or a
            # missing WWW-Authenticate header is a far easier oracle than
            # timing -- the caller just reads the response body and can
            # enumerate every household slug on the installation, which is
            # precisely what equalising the timing was meant to prevent.
            verify_password(payload.password, "scrypt$32768$8$1$00$00")
            throttle.record(
                session,
                payload.login_name,
                client_ip,
                successful=False,
                scope_key=throttle_scope,
            )
            session.commit()
            raise INVALID_CREDENTIALS
        selected_household_id = directory.household_id
    else:
        if payload.household_slug:
            directories = list(
                session.scalars(
                    select(TenantDirectory).where(
                        TenantDirectory.slug == payload.household_slug
                    )
                )
            )
        else:
            directories = list(session.scalars(select(TenantDirectory).limit(2)))
        if not directories:
            raise HTTPException(
                status_code=401, detail="invalid household, login name, or password"
            )
        if len(directories) != 1:
            raise HTTPException(
                status_code=409,
                detail=(
                    "this installation contains multiple households; "
                    "enable multi-household mode"
                ),
            )
        selected_household_id = directories[0].household_id

    try:
        account, membership = authenticate(
            session,
            payload.login_name,
            payload.password,
            household_id=selected_household_id,
        )
    except HTTPException:
        # Recorded before re-raising so a rejected attempt always counts, and
        # committed even though the request fails. An attacker who never
        # succeeds would otherwise never hit the prune() below either, letting
        # rejected attempts accumulate past their retention indefinitely.
        throttle.record(
            session,
            payload.login_name,
            client_ip,
            successful=False,
            scope_key=throttle_scope,
        )
        throttle.prune(session)
        session.commit()
        raise

    throttle.record(
        session,
        payload.login_name,
        client_ip,
        successful=True,
        scope_key=throttle_scope,
    )
    throttle.prune(session)

    browser = payload.client_kind == "web"
    token, csrf_token, record = issue_session(
        session,
        account,
        membership,
        client_label=payload.client_label,
        browser=browser,
    )
    household = session.get(Household, membership.household_id)
    assert household is not None
    if browser:
        assert csrf_token is not None
        _set_browser_cookies(response, request, token, csrf_token, expires_at=record.expires_at)
    record_audit(
        session,
        membership.household_id,
        account.id,
        "session.started",
        "account",
        account.id,
        security_mandatory=True,
    )
    return ScopedSessionResponse(
        access_token="" if browser else token,
        expires_at=record.expires_at,
        account_id=account.id,
        household_id=membership.household_id,
        household_slug=household.slug,
        role=membership.role,
        display_name=account.display_name,
        password_reset_required=account.password_reset_required,
        browser_session=browser,
        profile_scope=_profile_scope(
            session,
            membership.household_id,
            account.id,
            membership.role,
        ),
    )


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    response: Response,
    principal: AnyPrincipal,
    session: Session = Depends(get_db),
) -> None:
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
    _clear_browser_cookies(response)


@router.get("/auth/me", response_model=ScopedPrincipalResponse)
def whoami(
    principal: AnyPrincipal,
    session: Session = Depends(get_db),
) -> ScopedPrincipalResponse:
    """Reachable with a password that still needs replacing, so a client can
    discover that state and send the person to the change-password form."""

    return ScopedPrincipalResponse(
        account_id=principal.account_id,
        login_name=principal.account.login_name,
        display_name=principal.account.display_name,
        household_id=principal.household_id,
        household_slug=principal.household_slug,
        role=principal.role,
        password_reset_required=principal.must_change_password,
        profile_scope=_profile_scope(
            session,
            principal.household_id,
            principal.account_id,
            principal.role,
        ),
    )
