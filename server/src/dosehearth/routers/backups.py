"""Manager backup settings, verified runs, downloads, and health alerts."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from dosehearth.auth import RequireManager
from dosehearth.backup import BackupError
from dosehearth.backup_service import backup_directory, run_backup
from dosehearth.db import get_db, get_engine
from dosehearth.models import BackupRun, BackupSettings, OperationalAlert
from dosehearth.services import record_audit
from dosehearth.url_validation import normalize_http_url

router = APIRouter(prefix="/api/v1/backups", tags=["backup and restore"])


class BackupSettingsResponse(BaseModel):
    enabled: bool
    interval_hours: int
    retention_count: int
    local_directory: str
    passphrase_configured: bool
    webdav_enabled: bool
    webdav_url: str | None
    webdav_username: str | None
    webdav_password_configured: bool
    s3_enabled: bool
    s3_endpoint: str | None
    s3_bucket: str | None
    s3_prefix: str
    s3_region: str
    s3_credentials_configured: bool
    next_run_at: datetime | None
    last_run_at: datetime | None
    deployment_supported: bool


class BackupSettingsUpdate(BaseModel):
    enabled: bool | None = None
    interval_hours: int | None = Field(default=None, ge=1, le=24 * 31)
    retention_count: int | None = Field(default=None, ge=1, le=1000)
    local_directory: str | None = Field(default=None, max_length=2048)
    encryption_passphrase: str | None = Field(default=None, min_length=16, max_length=1024)
    clear_encryption_passphrase: bool = False
    webdav_enabled: bool | None = None
    webdav_url: str | None = Field(default=None, max_length=2048)
    webdav_username: str | None = Field(default=None, max_length=512)
    webdav_password: str | None = Field(default=None, max_length=2048)
    clear_webdav_password: bool = False
    s3_enabled: bool | None = None
    s3_endpoint: str | None = Field(default=None, max_length=2048)
    s3_bucket: str | None = Field(default=None, max_length=255)
    s3_prefix: str | None = Field(default=None, max_length=512)
    s3_region: str | None = Field(default=None, max_length=64)
    s3_access_key: str | None = Field(default=None, max_length=512)
    s3_secret_key: str | None = Field(default=None, max_length=2048)
    clear_s3_credentials: bool = False

    @model_validator(mode="after")
    def _exclusive_secret_actions(self) -> BackupSettingsUpdate:
        pairs = (
            (self.clear_encryption_passphrase, self.encryption_passphrase),
            (self.clear_webdav_password, self.webdav_password),
            (
                self.clear_s3_credentials,
                (self.s3_access_key or "") + (self.s3_secret_key or ""),
            ),
        )
        if any(clear and value for clear, value in pairs):
            raise ValueError("a credential cannot be replaced and cleared in the same request")
        return self


class BackupRunResponse(BaseModel):
    id: UUID
    kind: str
    status: str
    backup_name: str | None
    sha256: str | None
    size_bytes: int | None
    schema_revision: str | None
    destinations: dict[str, str]
    restore_verified_at: datetime | None
    error_code: str | None
    error_detail: str | None
    started_at: datetime
    completed_at: datetime | None


class OperationalAlertResponse(BaseModel):
    id: UUID
    category: str
    status: str
    summary: str
    source_type: str | None
    source_id: UUID | None
    acknowledged_by: UUID | None
    acknowledged_at: datetime | None
    resolved_at: datetime | None
    created_at: datetime
    updated_at: datetime


def _supported() -> bool:
    return os.getenv("DOSEHEARTH_DEPLOYMENT_MODE", "single_household") == "single_household"


def _settings(session: Session, household_id: UUID) -> BackupSettings:
    row = session.get(BackupSettings, household_id)
    if row is None:
        row = BackupSettings(household_id=household_id)
        session.add(row)
        session.flush()
    return row


def _settings_response(row: BackupSettings) -> BackupSettingsResponse:
    return BackupSettingsResponse(
        enabled=row.enabled,
        interval_hours=row.interval_hours,
        retention_count=row.retention_count,
        local_directory=str(backup_directory(row)),
        passphrase_configured=bool(row.encryption_passphrase),
        webdav_enabled=row.webdav_enabled,
        webdav_url=row.webdav_url,
        webdav_username=row.webdav_username,
        webdav_password_configured=bool(row.webdav_password),
        s3_enabled=row.s3_enabled,
        s3_endpoint=row.s3_endpoint,
        s3_bucket=row.s3_bucket,
        s3_prefix=row.s3_prefix,
        s3_region=row.s3_region,
        s3_credentials_configured=bool(row.s3_access_key and row.s3_secret_key),
        next_run_at=row.next_run_at,
        last_run_at=row.last_run_at,
        deployment_supported=_supported(),
    )


def _run_response(row: BackupRun) -> BackupRunResponse:
    return BackupRunResponse.model_validate(row, from_attributes=True)


@router.get("/settings", response_model=BackupSettingsResponse)
def get_backup_settings(
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> BackupSettingsResponse:
    return _settings_response(_settings(session, principal.household_id))


@router.post("/settings", response_model=BackupSettingsResponse)
def update_backup_settings(
    payload: BackupSettingsUpdate,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> BackupSettingsResponse:
    if not _supported():
        raise HTTPException(
            status_code=409,
            detail=(
                "multi-household backups are installation-scoped and must be "
                "configured by the operator CLI"
            ),
        )
    row = _settings(session, principal.household_id)
    fields = payload.model_fields_set
    previous_interval_hours = row.interval_hours
    for name in (
        "enabled",
        "interval_hours",
        "retention_count",
        "webdav_enabled",
        "s3_enabled",
    ):
        value = getattr(payload, name)
        if name in fields and value is not None:
            setattr(row, name, value)
    if "local_directory" in fields:
        cleaned = (payload.local_directory or "").strip()
        row.local_directory = cleaned or None
    if payload.clear_encryption_passphrase:
        row.encryption_passphrase = None
    elif payload.encryption_passphrase:
        row.encryption_passphrase = payload.encryption_passphrase

    for name in ("webdav_username", "s3_bucket", "s3_prefix", "s3_region"):
        if name in fields:
            cleaned = (getattr(payload, name) or "").strip()
            setattr(row, name, cleaned or ("dosehearth" if name == "s3_prefix" else None))
    if "webdav_url" in fields:
        raw = (payload.webdav_url or "").strip()
        row.webdav_url = (
            normalize_http_url(raw, field_name="WebDAV URL", allow_path=True) if raw else None
        )
    if "s3_endpoint" in fields:
        raw = (payload.s3_endpoint or "").strip()
        row.s3_endpoint = (
            normalize_http_url(raw, field_name="S3 endpoint", allow_path=True) if raw else None
        )
    if payload.clear_webdav_password:
        row.webdav_password = None
    elif payload.webdav_password:
        row.webdav_password = payload.webdav_password
    if payload.clear_s3_credentials:
        row.s3_access_key = None
        row.s3_secret_key = None
    elif payload.s3_access_key or payload.s3_secret_key:
        if not payload.s3_access_key or not payload.s3_secret_key:
            raise HTTPException(
                status_code=422, detail="both S3 access and secret keys are required"
            )
        row.s3_access_key = payload.s3_access_key
        row.s3_secret_key = payload.s3_secret_key

    if row.enabled and not row.encryption_passphrase:
        raise HTTPException(
            status_code=422, detail="scheduled backups require a recovery passphrase"
        )
    if row.webdav_enabled and not row.webdav_url:
        raise HTTPException(status_code=422, detail="enabled WebDAV requires a destination URL")
    if row.s3_enabled and not all(
        (row.s3_endpoint, row.s3_bucket, row.s3_access_key, row.s3_secret_key)
    ):
        raise HTTPException(status_code=422, detail="enabled S3 destination is incomplete")
    if row.webdav_url and not row.webdav_url.startswith("https://"):
        raise HTTPException(status_code=422, detail="WebDAV backup URL must use HTTPS")
    if row.s3_endpoint and not row.s3_endpoint.startswith("https://"):
        raise HTTPException(status_code=422, detail="S3 endpoint must use HTTPS")
    interval_changed = (
        "interval_hours" in fields
        and payload.interval_hours is not None
        and payload.interval_hours != previous_interval_hours
    )
    if row.enabled and (row.next_run_at is None or interval_changed):
        # A change to interval_hours must retime the next run from now,
        # not just seed it when there wasn't one yet: otherwise switching
        # a monthly schedule to hourly leaves the next backup up to a
        # month away, and switching hourly to monthly still fires an
        # unexpectedly near-term backup off the old deadline.
        row.next_run_at = datetime.now(UTC) + timedelta(hours=row.interval_hours)
    if not row.enabled:
        row.next_run_at = None
    row.updated_at = datetime.now(UTC)
    session.flush()
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "backup.settings_updated",
        "household",
        principal.household_id,
        {
            "enabled": row.enabled,
            "interval_hours": row.interval_hours,
            "retention_count": row.retention_count,
            "passphrase_configured": bool(row.encryption_passphrase),
            "webdav_enabled": row.webdav_enabled,
            "s3_enabled": row.s3_enabled,
        },
        security_mandatory=True,
    )
    return _settings_response(row)


@router.post("/run", response_model=BackupRunResponse, status_code=status.HTTP_201_CREATED)
def run_backup_now(
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> BackupRunResponse:
    if not _supported():
        raise HTTPException(
            status_code=409,
            detail="multi-household backups are installation-scoped; use the operator CLI",
        )
    settings = _settings(session, principal.household_id)
    try:
        row = run_backup(session, get_engine(), settings, kind="manual")
    except BackupError as exc:
        code = 409 if exc.code == "backup_in_progress" else 422
        raise HTTPException(status_code=code, detail=str(exc)) from exc
    record_audit(
        session,
        principal.household_id,
        principal.account_id,
        "backup.run_completed",
        "backup_run",
        row.id,
        {
            "status": row.status,
            "restore_verified": row.restore_verified_at is not None,
            "destinations": row.destinations,
            "error_code": row.error_code,
        },
        security_mandatory=True,
    )
    return _run_response(row)


@router.get("/runs", response_model=list[BackupRunResponse])
def list_backup_runs(
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> list[BackupRunResponse]:
    rows = session.scalars(
        select(BackupRun)
        .where(BackupRun.household_id == principal.household_id)
        .order_by(BackupRun.started_at.desc())
        .limit(100)
    )
    return [_run_response(row) for row in rows]


@router.get("/runs/{run_id}/download")
def download_backup(
    run_id: UUID,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> FileResponse:
    # Eligibility follows the local archive's own evidence, not the run's
    # overall status. run_backup() marks the whole run "failed" when a
    # configured WebDAV or S3 upload fails, but by then the local file has
    # already been created, hashed, and proven restorable
    # (restore_verified_at is set). Keying the download off status alone
    # turned a perfectly good recovery artifact into a 404 purely because a
    # remote destination was unreachable -- exactly when an operator is most
    # likely to want the local copy in hand.
    row = session.scalar(
        select(BackupRun).where(
            BackupRun.id == run_id,
            BackupRun.household_id == principal.household_id,
            BackupRun.restore_verified_at.is_not(None),
        )
    )
    if row is None or not row.local_path or not row.backup_name or not row.sha256:
        raise HTTPException(status_code=404, detail="verified backup file not found")
    path = Path(row.local_path)
    if path.name != row.backup_name or path.suffix != ".dhbackup" or not path.is_file():
        raise HTTPException(status_code=404, detail="verified backup file not found")
    return FileResponse(
        path,
        filename=row.backup_name,
        media_type="application/vnd.dosehearth.backup",
        headers={"Cache-Control": "private, no-store", "X-Content-SHA256": row.sha256 or ""},
    )


@router.get("/alerts", response_model=list[OperationalAlertResponse])
def list_operational_alerts(
    principal: RequireManager,
    include_resolved: bool = False,
    session: Session = Depends(get_db),
) -> list[OperationalAlertResponse]:
    statement = select(OperationalAlert).where(
        OperationalAlert.household_id == principal.household_id
    )
    if not include_resolved:
        statement = statement.where(OperationalAlert.status != "resolved")
    return [
        OperationalAlertResponse.model_validate(row, from_attributes=True)
        for row in session.scalars(statement.order_by(OperationalAlert.updated_at.desc()))
    ]


@router.post("/alerts/{alert_id}/acknowledge", response_model=OperationalAlertResponse)
def acknowledge_operational_alert(
    alert_id: UUID,
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> OperationalAlertResponse:
    row = session.scalar(
        select(OperationalAlert)
        .where(
            OperationalAlert.id == alert_id,
            OperationalAlert.household_id == principal.household_id,
        )
        .with_for_update()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="operational alert not found")
    if row.status == "open":
        row.status = "acknowledged"
        row.acknowledged_by = principal.account_id
        row.acknowledged_at = datetime.now(UTC)
        row.updated_at = datetime.now(UTC)
    session.flush()
    return OperationalAlertResponse.model_validate(row, from_attributes=True)
