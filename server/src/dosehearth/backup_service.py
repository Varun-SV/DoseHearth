"""Database-backed scheduling and health state around the backup kernel."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from dosehearth.backup import (
    BackupArtifact,
    BackupError,
    apply_retention,
    backup_filename,
    create_verified_backup,
    upload_s3,
    upload_webdav,
)
from dosehearth.models import BackupRun, BackupSettings, OperationalAlert
from dosehearth.tenancy import deployment_mode


def default_backup_directory() -> Path:
    configured = os.getenv("DOSEHEARTH_BACKUP_DIR")
    if configured:
        return Path(configured).expanduser()
    state = os.getenv("DOSEHEARTH_STATE_DIR") or os.getenv("DOSEHEARTH_DATA_DIR")
    if state:
        return Path(state).expanduser() / "backups"
    return Path.home() / ".local/share/dosehearth/backups"


def backup_directory(settings: BackupSettings) -> Path:
    return (
        Path(settings.local_directory).expanduser()
        if settings.local_directory
        else default_backup_directory()
    )


def _alert_failure(session: Session, run: BackupRun) -> None:
    existing = session.scalar(
        select(OperationalAlert).where(
            OperationalAlert.household_id == run.household_id,
            OperationalAlert.category == "backup_failed",
            OperationalAlert.status != "resolved",
        )
    )
    summary = "Encrypted backup or disposable restore verification failed."
    if existing is None:
        session.add(
            OperationalAlert(
                household_id=run.household_id,
                category="backup_failed",
                summary=summary,
                source_type="backup_run",
                source_id=run.id,
            )
        )
    else:
        existing.status = "open"
        existing.summary = summary
        existing.source_id = run.id
        existing.acknowledged_by = None
        existing.acknowledged_at = None
        existing.resolved_at = None
        existing.updated_at = datetime.now(UTC)


def _resolve_failure_alerts(session: Session, household_id) -> None:
    moment = datetime.now(UTC)
    for alert in session.scalars(
        select(OperationalAlert).where(
            OperationalAlert.household_id == household_id,
            OperationalAlert.category == "backup_failed",
            OperationalAlert.status != "resolved",
        )
    ):
        alert.status = "resolved"
        alert.resolved_at = moment
        alert.updated_at = moment


def _deliver(artifact: BackupArtifact, settings: BackupSettings) -> dict[str, str]:
    results = {"local": "verified"}
    if settings.webdav_enabled:
        if not settings.webdav_url:
            raise BackupError("webdav_configuration", "WebDAV is enabled without a URL")
        upload_webdav(
            artifact,
            base_url=settings.webdav_url,
            username=settings.webdav_username,
            password=settings.webdav_password,
        )
        results["webdav"] = "uploaded"
    if settings.s3_enabled:
        required = (
            settings.s3_endpoint,
            settings.s3_bucket,
            settings.s3_access_key,
            settings.s3_secret_key,
        )
        if not all(required):
            raise BackupError("s3_configuration", "S3-compatible backup settings are incomplete")
        upload_s3(
            artifact,
            endpoint=settings.s3_endpoint or "",
            bucket=settings.s3_bucket or "",
            prefix=settings.s3_prefix,
            region=settings.s3_region,
            access_key=settings.s3_access_key or "",
            secret_key=settings.s3_secret_key or "",
        )
        results["s3"] = "uploaded"
    return results


def run_backup(
    session: Session,
    engine: Engine,
    settings: BackupSettings,
    *,
    kind: str,
) -> BackupRun:
    if not settings.encryption_passphrase:
        raise BackupError(
            "missing_passphrase", "configure and retain a backup recovery passphrase first"
        )
    previous_next = settings.next_run_at
    claimed = session.execute(
        update(BackupSettings)
        .where(
            BackupSettings.household_id == settings.household_id,
            BackupSettings.next_run_at == previous_next
            if previous_next is not None
            else BackupSettings.next_run_at.is_(None),
        )
        .values(next_run_at=datetime.now(UTC) + timedelta(hours=settings.interval_hours))
        .execution_options(synchronize_session=False)
    )
    if claimed.rowcount != 1:
        raise BackupError("backup_in_progress", "another backup already claimed these settings")
    directory = backup_directory(settings).resolve()
    filename = backup_filename()
    run = BackupRun(
        household_id=settings.household_id,
        kind=kind,
        status="running",
        backup_name=filename,
        local_path=str(directory / filename),
    )
    session.add(run)
    session.flush()
    try:
        directory.mkdir(parents=True, exist_ok=True)
        artifact = create_verified_backup(
            engine, directory / filename, settings.encryption_passphrase
        )
        run.sha256 = artifact.sha256
        run.size_bytes = artifact.size_bytes
        run.schema_revision = artifact.schema_revision
        run.restore_verified_at = artifact.restore_verified_at
        # The local archive is already verified and durable at this point,
        # independent of whether a remote destination is reachable, so
        # apply retention now. Deferring it until after _deliver() succeeds
        # means a remote outage leaves every scheduled retry's local
        # archive undeleted, eventually exhausting the server volume.
        apply_retention(directory, settings.retention_count)
        run.destinations = _deliver(artifact, settings)
        run.status = "succeeded"
        run.completed_at = datetime.now(UTC)
        settings.last_run_at = run.completed_at
        settings.next_run_at = run.completed_at + timedelta(hours=settings.interval_hours)
        _resolve_failure_alerts(session, settings.household_id)
    except BackupError as exc:
        run.status = "failed"
        run.error_code = exc.code
        run.error_detail = str(exc)[:1000]
        run.completed_at = datetime.now(UTC)
        settings.last_run_at = run.completed_at
        settings.next_run_at = run.completed_at + timedelta(hours=settings.interval_hours)
        _alert_failure(session, run)
    except Exception:
        run.status = "failed"
        run.error_code = "unexpected_error"
        run.error_detail = "unexpected backup failure; inspect redacted server logs"
        run.completed_at = datetime.now(UTC)
        settings.last_run_at = run.completed_at
        settings.next_run_at = run.completed_at + timedelta(hours=settings.interval_hours)
        _alert_failure(session, run)
    session.flush()
    return run


def process_due_backups(
    session: Session,
    engine: Engine,
    *,
    household_id: UUID | None = None,
) -> int:
    if deployment_mode() == "multi_household":
        # A backup is installation-scoped: create_verified_backup() snapshots
        # the whole database through the read-all backup role, not one
        # household's rows. In multi-household mode that snapshot spans every
        # tenant, while the BackupSettings row driving it belongs to a single
        # household and carries that household's WebDAV/S3 destination and
        # passphrase -- so running it would deliver every tenant's data to one
        # tenant's storage.
        #
        # The settings API already refuses to configure backups in this mode
        # (routers/backups.py `_supported`), but a row enabled *before* the
        # operator switched an existing installation to multi-household
        # survives that change and stays eligible here. Skip those rows
        # rather than disabling them: the operator's original configuration
        # is preserved if they switch back, and the settings response already
        # reports `deployment_supported: false` so the household UI does not
        # claim backups are running. Installation backups in this mode are
        # the operator's own responsibility (`dosehearth-server backup`).
        return 0
    now = datetime.now(UTC)
    statement = select(BackupSettings).where(
        BackupSettings.enabled.is_(True),
        (BackupSettings.next_run_at.is_(None) | (BackupSettings.next_run_at <= now)),
    )
    if household_id is not None:
        statement = statement.where(BackupSettings.household_id == household_id)
    settings_rows = list(session.scalars(statement))
    completed = 0
    for settings in settings_rows:
        try:
            run_backup(session, engine, settings, kind="scheduled")
        except BackupError as error:
            if error.code != "backup_in_progress":
                raise
        else:
            completed += 1
    return completed
