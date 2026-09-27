"""Session visibility and revocation, and the audit log read surface.

A bearer token that cannot be revoked is a credential you can only wait out.
An audit trail nobody can read is a table, not a control.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from dosehearth.auth import CurrentPrincipal, RequireManager
from dosehearth.db import get_db
from dosehearth.models import AuditEvent, AuthSession, SessionTokenDirectory
from dosehearth.schemas import AuditEventResponse, SessionSummary
from dosehearth.services import record_audit

router = APIRouter(prefix="/api/v1", tags=["sessions and audit"])


@router.get("/auth/sessions", response_model=list[SessionSummary])
def list_sessions(
    principal: CurrentPrincipal,
    session: Session = Depends(get_db),
) -> list[SessionSummary]:
    """Every live session for the signed-in account, newest first."""

    records = session.scalars(
        select(AuthSession)
        .where(
            AuthSession.account_id == principal.account_id,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > datetime.now(UTC),
        )
        .order_by(AuthSession.created_at.desc())
    )
    return [
        SessionSummary(
            id=record.id,
            client_label=record.client_label,
            created_at=record.created_at,
            last_used_at=record.last_used_at,
            expires_at=record.expires_at,
            current=record.id == principal.session_id,
        )
        for record in records
    ]


@router.delete("/auth/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_one_session(
    session_id: UUID,
    principal: CurrentPrincipal,
    session: Session = Depends(get_db),
) -> None:
    """Sign a single device out.

    Scoped to the caller's own account, so one member cannot end another's
    session; a manager removes access by disabling the account instead.
    """

    record = session.scalar(
        select(AuthSession).where(
            AuthSession.id == session_id,
            AuthSession.account_id == principal.account_id,
        )
    )
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="session not found")
    if record.revoked_at is None:
        record.revoked_at = datetime.now(UTC)
        session.execute(
            SessionTokenDirectory.__table__.delete().where(
                SessionTokenDirectory.auth_session_id == record.id
            )
        )
        record_audit(
            session,
            principal.household_id,
            principal.account_id,
            "session.revoked",
            "auth_session",
            record.id,
            security_mandatory=True,
        )


@router.post("/auth/sessions/revoke-others")
def revoke_other_sessions(
    principal: CurrentPrincipal,
    session: Session = Depends(get_db),
) -> dict[str, int]:
    """Sign out everywhere except here — the response to a lost phone."""

    moment = datetime.now(UTC)
    records = session.scalars(
        select(AuthSession).where(
            AuthSession.account_id == principal.account_id,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > moment,
        )
    )
    revoked = 0
    for record in records:
        if record.id == principal.session_id:
            continue
        record.revoked_at = moment
        session.execute(
            SessionTokenDirectory.__table__.delete().where(
                SessionTokenDirectory.auth_session_id == record.id
            )
        )
        revoked += 1

    if revoked:
        record_audit(
            session,
            principal.household_id,
            principal.account_id,
            "session.revoked_others",
            "account",
            principal.account_id,
            {"count": revoked},
            security_mandatory=True,
        )
    return {"revoked": revoked}


@router.get("/audit", response_model=list[AuditEventResponse])
def list_audit_events(
    principal: RequireManager,
    security_only: bool = False,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_db),
) -> list[AuditEventResponse]:
    """Read the household's audit trail, newest first.

    Scoped to the caller's household, so a manager of one household can never
    read another's activity.
    """

    statement = select(AuditEvent).where(AuditEvent.household_id == principal.household_id)
    if security_only:
        statement = statement.where(AuditEvent.security_mandatory.is_(True))
    events = session.scalars(
        statement.order_by(AuditEvent.occurred_at.desc()).offset(offset).limit(limit)
    )
    return [
        AuditEventResponse(
            id=event.id,
            actor_account_id=event.actor_account_id,
            event_type=event.event_type,
            target_type=event.target_type,
            target_id=event.target_id,
            security_mandatory=event.security_mandatory,
            details=event.details or {},
            occurred_at=event.occurred_at,
        )
        for event in events
    ]
