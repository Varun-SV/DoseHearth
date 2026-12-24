"""Manager-only AI / document-intelligence provider settings."""

from __future__ import annotations

from datetime import UTC, datetime
from time import monotonic

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from dosehearth.ai_provider import (
    AIProviderError,
    discover_models,
    ensure_local_base_url,
    is_cloud_model,
)
from dosehearth.auth import RequireManager
from dosehearth.db import get_db
from dosehearth.document_extraction import local_ocr_media_types
from dosehearth.models import AiSettings
from dosehearth.services import record_audit
from dosehearth.tenancy import deployment_mode

router = APIRouter(prefix="/api/v1/settings/ai", tags=["AI settings"])

FALLBACK_POLICY = "local_ocr_then_queue_model_required"


class AiSettingsResponse(BaseModel):
    provider_allowed: bool = Field(default_factory=lambda: deployment_mode() == "single_household")
    local_ocr_media_types: list[str] = Field(default_factory=local_ocr_media_types)
    provider: str = "openai_compatible"
    configured: bool
    base_url: str | None
    api_key_configured: bool
    ocr_model: str | None
    vision_model: str | None
    text_model: str | None
    request_timeout_seconds: int
    fallback_policy: str = FALLBACK_POLICY
    updated_at: datetime | None


class AiSettingsUpdate(BaseModel):
    base_url: str | None = Field(default=None, max_length=2048)
    api_key: str | None = Field(default=None, max_length=8192)
    clear_api_key: bool = False
    ocr_model: str | None = Field(default=None, max_length=512)
    vision_model: str | None = Field(default=None, max_length=512)
    text_model: str | None = Field(default=None, max_length=512)
    request_timeout_seconds: int | None = Field(default=None, ge=1, le=120)


class AiProviderProbe(BaseModel):
    status: str
    base_url: str
    model_count: int
    latency_ms: int


class AiModelCatalogue(BaseModel):
    base_url: str
    models: list[str]
    checked_at: datetime


def _row(session: Session, household_id) -> AiSettings | None:
    return session.scalar(select(AiSettings).where(AiSettings.household_id == household_id))


def _response(row: AiSettings | None) -> AiSettingsResponse:
    if row is None:
        return AiSettingsResponse(
            configured=False,
            base_url=None,
            api_key_configured=False,
            ocr_model=None,
            vision_model=None,
            text_model=None,
            request_timeout_seconds=10,
            updated_at=None,
        )
    return AiSettingsResponse(
        configured=bool(row.base_url),
        base_url=row.base_url,
        api_key_configured=bool(row.api_key),
        ocr_model=row.ocr_model,
        vision_model=row.vision_model,
        text_model=row.text_model,
        request_timeout_seconds=row.request_timeout_seconds,
        updated_at=row.updated_at,
    )


def _clean_model(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if is_cloud_model(cleaned):
        raise HTTPException(422, "choose a model that runs locally, without a cloud tag")
    return cleaned or None


def _require_configured(row: AiSettings | None) -> AiSettings:
    if row is None or not row.base_url:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="configure and save an OpenAI-compatible base URL first",
        )
    return row


def _models(row: AiSettings) -> list[str]:
    try:
        return discover_models(
            row.base_url,
            row.api_key,
            timeout_seconds=row.request_timeout_seconds,
        )
    except AIProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc


@router.get("", response_model=AiSettingsResponse)
def get_ai_settings(
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> AiSettingsResponse:
    return _response(_row(session, principal.household_id))


@router.post("", response_model=AiSettingsResponse)
def update_ai_settings(
    payload: AiSettingsUpdate,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> AiSettingsResponse:
    if payload.clear_api_key and payload.api_key and payload.api_key.strip():
        raise HTTPException(
            status_code=422,
            detail="cannot replace and clear the API key in the same request",
        )

    row = _row(session, principal.household_id)
    if row is None:
        row = AiSettings(household_id=principal.household_id)
        session.add(row)

    fields = payload.model_fields_set
    previous_base_url = row.base_url
    replacement_api_key: str | None = None
    if "api_key" in fields and payload.api_key is not None:
        candidate = payload.api_key.strip()
        if candidate:
            replacement_api_key = candidate

    endpoint_cleared = False
    endpoint_changed = False
    if "base_url" in fields:
        raw = (payload.base_url or "").strip()
        if raw:
            try:
                normalized_base_url = ensure_local_base_url(raw)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            endpoint_changed = normalized_base_url != previous_base_url
            row.base_url = normalized_base_url
        else:
            # Clearing the endpoint also removes credentials/model ids so a
            # stale secret cannot survive as invisible configuration.
            row.base_url = None
            row.api_key = None
            row.ocr_model = None
            row.vision_model = None
            row.text_model = None
            endpoint_cleared = True

    if not endpoint_cleared:
        if replacement_api_key is not None:
            row.api_key = replacement_api_key
        elif payload.clear_api_key or endpoint_changed:
            # A credential belongs to the endpoint it was configured for. Never
            # carry it to a different host/API root unless this same request
            # explicitly supplies a replacement credential.
            row.api_key = None

        for field_name in ("ocr_model", "vision_model", "text_model"):
            if field_name in fields:
                setattr(row, field_name, _clean_model(getattr(payload, field_name)))
    if "request_timeout_seconds" in fields and payload.request_timeout_seconds is not None:
        row.request_timeout_seconds = payload.request_timeout_seconds

    if not row.base_url and any((row.ocr_model, row.vision_model, row.text_model)):
        raise HTTPException(
            status_code=422, detail="a base URL is required before assigning models"
        )

    row.updated_at = datetime.now(UTC)
    session.flush()
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "ai.settings.updated",
        "household",
        principal.household_id,
        {
            "provider": "openai_compatible",
            "configured": bool(row.base_url),
            "api_key_configured": bool(row.api_key),
            "ocr_model": row.ocr_model,
            "vision_model": row.vision_model,
            "text_model": row.text_model,
            "request_timeout_seconds": row.request_timeout_seconds,
        },
    )
    return _response(row)


@router.post("/test", response_model=AiProviderProbe)
def test_ai_provider(
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> AiProviderProbe:
    row = _require_configured(_row(session, principal.household_id))
    started = monotonic()
    models = _models(row)
    elapsed = max(0, round((monotonic() - started) * 1000))
    return AiProviderProbe(
        status="ok",
        base_url=row.base_url,
        model_count=len(models),
        latency_ms=elapsed,
    )


@router.post("/models", response_model=AiModelCatalogue)
def discover_ai_models(
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> AiModelCatalogue:
    row = _require_configured(_row(session, principal.household_id))
    return AiModelCatalogue(
        base_url=row.base_url,
        models=_models(row),
        checked_at=datetime.now(UTC),
    )
