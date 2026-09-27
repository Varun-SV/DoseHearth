"""Offline emergency cards and expiring precomputed read-only shares."""

from __future__ import annotations

import hashlib
import html
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from dosehearth.access import require_profile_capability
from dosehearth.auth import CurrentPrincipal, RequireManager
from dosehearth.db import get_db, set_household_context
from dosehearth.models import (
    Document,
    DoseEvent,
    Medication,
    OccurrenceState,
    Profile,
    Regimen,
    ShareGrant,
    ShareTokenDirectory,
    StockLot,
)
from dosehearth.services import parse_schedule_plan, record_audit

router = APIRouter(prefix="/api/v1", tags=["emergency sharing"])
PUBLIC_CATEGORIES = frozenset({"medications", "schedule", "dose_history", "inventory", "documents"})


class ShareCreate(BaseModel):
    profile_id: UUID
    categories: list[
        Literal["medications", "schedule", "dose_history", "inventory", "documents"]
    ] = Field(min_length=1)
    expires_in_hours: int = Field(default=24, ge=1, le=24 * 30)


class ShareCreated(BaseModel):
    id: UUID
    token: str
    relative_url: str
    expires_at: datetime
    categories: list[str]


class ShareSummary(BaseModel):
    id: UUID
    profile_id: UUID
    status: str
    categories: list[str]
    expires_at: datetime
    revoked_at: datetime | None
    created_at: datetime
    last_accessed_at: datetime | None


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _projection(
    session: Session,
    household_id: UUID,
    profile: Profile,
    categories: set[str],
) -> dict[str, Any]:
    generated_at = datetime.now(UTC)
    result: dict[str, Any] = {
        "schema": "dosehearth-emergency-card-v1",
        "generated_at": generated_at.isoformat(),
        "administrative_only": True,
        "disclaimer": (
            "This is a household-entered administrative summary. It may be incomplete and "
            "does not replace clinician or pharmacy records."
        ),
        "profile": {
            "display_name": profile.display_name,
            "profile_type": profile.profile_type,
        },
    }
    regimens = [
        item
        for item in session.scalars(
            select(Regimen).where(
                Regimen.household_id == household_id,
                Regimen.profile_id == profile.id,
                Regimen.status == "active",
            )
        )
        if item.is_active_at(generated_at)
    ]
    medication_ids = {item.medication_id for item in regimens}
    medications = {
        item.id: item
        for item in session.scalars(
            select(Medication).where(
                Medication.household_id == household_id,
                Medication.id.in_(medication_ids),
            )
        )
    }
    if "medications" in categories:
        result["medications"] = [
            {
                "id": str(item.id),
                "exact_wording": item.exact_wording,
                "active_ingredient": item.active_ingredient,
                "strength_value": str(item.strength_value) if item.strength_value else None,
                "strength_unit": item.strength_unit,
                "dose_form": item.dose_form,
            }
            for item in medications.values()
        ]
    if "schedule" in categories:
        result["regimens"] = [
            {
                "id": str(item.id),
                "medication_id": str(item.medication_id),
                "medication_wording": medications[item.medication_id].exact_wording,
                "instructions_as_written": item.instructions_as_written,
                "schedule": parse_schedule_plan(item.schedule_rule).model_dump(mode="json"),
                "home_timezone": item.home_timezone,
                "timezone_behavior": item.timezone_behavior,
                "start_at": item.start_at.isoformat(),
                "end_at": item.end_at.isoformat() if item.end_at else None,
            }
            for item in regimens
        ]
    if "dose_history" in categories:
        states = list(
            session.scalars(
                select(OccurrenceState)
                .where(
                    OccurrenceState.household_id == household_id,
                    OccurrenceState.profile_id == profile.id,
                )
                .order_by(OccurrenceState.updated_at.desc())
                .limit(100)
            )
        )
        events = {
            event.id: event
            for event in session.scalars(
                select(DoseEvent).where(
                    DoseEvent.id.in_([state.current_event_id for state in states])
                )
            )
        }
        result["recorded_dose_history"] = [
            {
                "occurrence_id": str(state.occurrence_id),
                "regimen_id": str(state.regimen_id),
                "action": state.action,
                "occurred_at": events[state.current_event_id].occurred_at.isoformat(),
                "recorded_at": events[state.current_event_id].recorded_at.isoformat(),
            }
            for state in states
            if state.current_event_id in events
        ]
    if "inventory" in categories:
        result["inventory"] = [
            {
                "medication_id": str(lot.medication_id),
                "medication_wording": medications[lot.medication_id].exact_wording,
                "quantity": str(lot.quantity),
                "unit": lot.canonical_unit,
                "expires_on": lot.expires_on.isoformat() if lot.expires_on else None,
            }
            for lot in session.scalars(
                select(StockLot).where(
                    StockLot.household_id == household_id,
                    StockLot.medication_id.in_(medication_ids),
                    StockLot.quantity > 0,
                )
            )
        ]
    if "documents" in categories:
        result["document_index"] = [
            {
                "document_type": item.document_type,
                "original_filename": item.original_filename,
                "created_at": item.created_at.isoformat(),
                "review_status": item.status,
            }
            for item in session.scalars(
                select(Document).where(
                    Document.household_id == household_id,
                    Document.profile_id == profile.id,
                )
            )
        ]
    return result


@router.get("/emergency-card/{profile_id}")
def emergency_card(
    profile_id: UUID,
    principal: CurrentPrincipal,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    profile = require_profile_capability(
        session,
        principal,
        profile_id,
        action="view_schedule",
        category="emergency",
    )
    return _projection(
        session,
        principal.household_id,
        profile,
        {"medications", "schedule"},
    )


@router.post("/shares", response_model=ShareCreated, status_code=status.HTTP_201_CREATED)
def create_share(
    payload: ShareCreate,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> ShareCreated:
    profile = require_profile_capability(
        session,
        principal,
        payload.profile_id,
        action="create_emergency_share",
        category="emergency",
    )
    categories = sorted(set(payload.categories))
    if not categories or not set(categories) <= PUBLIC_CATEGORIES:
        raise HTTPException(status_code=422, detail="share categories are invalid")
    token = secrets.token_urlsafe(32)
    token_hash = _hash_token(token)
    expires_at = datetime.now(UTC) + timedelta(hours=payload.expires_in_hours)
    grant = ShareGrant(
        household_id=principal.household_id,
        profile_id=profile.id,
        token_hash=token_hash,
        categories=categories,
        projection=_projection(session, principal.household_id, profile, set(categories)),
        expires_at=expires_at,
        created_by=principal.account_id,
    )
    session.add(grant)
    session.flush()
    session.add(
        ShareTokenDirectory(
            token_hash=token_hash,
            household_id=principal.household_id,
            share_grant_id=grant.id,
            expires_at=expires_at,
        )
    )
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "share.created",
        "share_grant",
        grant.id,
        {
            "profile_id": str(profile.id),
            "categories": categories,
            "expires_at": expires_at.isoformat(),
        },
        security_mandatory=True,
    )
    return ShareCreated(
        id=grant.id,
        token=token,
        relative_url=f"/api/v1/public/shares/{token}",
        expires_at=expires_at,
        categories=categories,
    )


@router.get("/shares", response_model=list[ShareSummary])
def list_shares(
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> list[ShareSummary]:
    now = datetime.now(UTC)
    rows = list(
        session.scalars(
            select(ShareGrant)
            .where(ShareGrant.household_id == principal.household_id)
            .order_by(ShareGrant.created_at.desc())
        )
    )
    for row in rows:
        if row.status == "active" and row.expires_at <= now:
            row.status = "expired"
    return [ShareSummary.model_validate(row, from_attributes=True) for row in rows]


@router.delete("/shares/{share_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_share(
    share_id: UUID,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> None:
    row = session.scalar(
        select(ShareGrant).where(
            ShareGrant.id == share_id,
            ShareGrant.household_id == principal.household_id,
        )
    )
    if row is None:
        raise HTTPException(status_code=404, detail="share not found")
    if row.status == "active":
        row.status = "revoked"
        row.revoked_at = datetime.now(UTC)
        session.execute(
            ShareTokenDirectory.__table__.delete().where(
                ShareTokenDirectory.token_hash == row.token_hash
            )
        )
        record_audit(
            session,
            principal.household_id,
            principal.account_id,
            "share.revoked",
            "share_grant",
            row.id,
            security_mandatory=True,
        )


def _public_projection(token: str, session: Session) -> dict[str, Any]:
    if len(token) < 32 or len(token) > 256:
        raise HTTPException(status_code=404, detail="share not found")
    token_hash = _hash_token(token)
    directory = session.get(ShareTokenDirectory, token_hash)
    now = datetime.now(UTC)
    if directory is None or directory.expires_at <= now:
        raise HTTPException(status_code=404, detail="share not found")
    set_household_context(session, directory.household_id)
    grant = session.scalar(
        select(ShareGrant).where(
            ShareGrant.id == directory.share_grant_id,
            ShareGrant.household_id == directory.household_id,
            ShareGrant.status == "active",
            ShareGrant.expires_at > now,
        )
    )
    if grant is None or not secrets.compare_digest(grant.token_hash, token_hash):
        raise HTTPException(status_code=404, detail="share not found")
    grant.last_accessed_at = now
    return grant.projection


# This projection can contain medications, dose history, inventory, and
# document metadata for an unauthenticated token holder. Both the JSON and
# print views share these headers so neither a browser nor an intermediary
# retains the response after the grant is revoked or expires.
_SHARE_RESPONSE_HEADERS = {
    "Cache-Control": "private, no-store",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}


@router.get("/public/shares/{token}")
def view_public_share(token: str, session: Session = Depends(get_db)) -> Response:
    projection = _public_projection(token, session)
    return JSONResponse(content=projection, headers=_SHARE_RESPONSE_HEADERS)


@router.get("/public/shares/{token}/print")
def print_public_share(token: str, session: Session = Depends(get_db)) -> Response:
    projection = _public_projection(token, session)
    profile = projection.get("profile", {})
    medications = projection.get("medications", [])
    regimens = projection.get("regimens", [])
    medication_rows = "".join(
        f"<li><strong>{html.escape(str(item.get('exact_wording', '')))}</strong></li>"
        for item in medications
        if isinstance(item, dict)
    )
    regimen_rows = "".join(
        "<li>"
        + html.escape(str(item.get("medication_wording", "")))
        + " — "
        + html.escape(str(item.get("instructions_as_written") or "Schedule recorded in DoseHearth"))
        + "</li>"
        for item in regimens
        if isinstance(item, dict)
    )
    dose_rows = "".join(
        "<li>"
        + html.escape(str(item.get("action", "Recorded"))).capitalize()
        + " — "
        + html.escape(str(item.get("occurred_at", "")))
        + "</li>"
        for item in projection.get("recorded_dose_history", [])
        if isinstance(item, dict)
    )
    inventory_rows = "".join(
        "<li><strong>"
        + html.escape(str(item.get("medication_wording", "")))
        + "</strong> — "
        + html.escape(str(item.get("quantity", "")))
        + " "
        + html.escape(str(item.get("unit", "")))
        + (
            " (expires " + html.escape(str(item["expires_on"])) + ")"
            if item.get("expires_on")
            else ""
        )
        + "</li>"
        for item in projection.get("inventory", [])
        if isinstance(item, dict)
    )
    document_rows = "".join(
        "<li><strong>"
        + html.escape(str(item.get("original_filename", "")))
        + "</strong> — "
        + html.escape(str(item.get("document_type", ""))).replace("_", " ")
        + " · "
        + html.escape(str(item.get("review_status", "")))
        + "</li>"
        for item in projection.get("document_index", [])
        if isinstance(item, dict)
    )
    sections: list[str] = []
    if "medications" in projection:
        sections.append(f"<h2>Medications</h2><ul>{medication_rows}</ul>")
    if "regimens" in projection:
        sections.append(f"<h2>Current instructions</h2><ul>{regimen_rows}</ul>")
    if "recorded_dose_history" in projection:
        sections.append(f"<h2>Recorded dose history</h2><ul>{dose_rows}</ul>")
    if "inventory" in projection:
        sections.append(f"<h2>Inventory</h2><ul>{inventory_rows}</ul>")
    if "document_index" in projection:
        sections.append(f"<h2>Document index</h2><ul>{document_rows}</ul>")
    page = f"""<!doctype html><html><head><meta charset="utf-8">
<title>Medication summary</title>
<style>
body{{font:16px system-ui;max-width:52rem;margin:2rem auto;padding:0 1rem}}
small{{color:#555}}
</style>
</head><body><h1>{html.escape(str(profile.get("display_name", "Medication summary")))}</h1>
<p><small>{html.escape(str(projection.get("disclaimer", "")))}</small></p>
{''.join(sections)}
<p><small>Use your browser's print command to print or save this summary.</small></p>
</body></html>"""
    return Response(
        page,
        media_type="text/html",
        headers={
            **_SHARE_RESPONSE_HEADERS,
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
        },
    )
