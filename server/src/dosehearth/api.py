"""DoseHearth household server application.

Administrative medication scheduling, inventory, and dose logging. DoseHearth
does not give medical advice, check interactions, or change a dosage.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi import Request as FastAPIRequest
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError

from dosehearth import __version__
from dosehearth.backup import backup_filename, create_verified_backup
from dosehearth.backup_service import process_due_backups
from dosehearth.db import get_engine, get_migration_engine, session_scope
from dosehearth.migrate import (
    current_revision,
    ensure_current,
    head_revision,
    legacy_baseline_state,
    verify_current,
)
from dosehearth.models import Household, TenantDirectory
from dosehearth.notification_delivery import process_notification_deliveries
from dosehearth.routers import (
    ai_settings,
    auth,
    backups,
    documents,
    doses,
    fhir,
    household,
    inventory,
    members,
    profile_access,
    regimens,
    reminders,
    routines,
    schedule,
    sessions,
    sharing,
    system,
    travel,
)
from dosehearth.secrets import MasterKeyError, decrypt_secret, native_pre_upgrade_passphrase
from dosehearth.services import advance_reminders
from dosehearth.tenancy import verify_runtime_tenant_isolation

logger = logging.getLogger(__name__)


def _allowed_origins() -> list[str]:
    raw = os.getenv("DOSEHEARTH_ALLOWED_ORIGINS", "https://localhost")
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


def _web_root() -> str | None:
    """Locate the bundled web UI, if this process is serving it directly.

    Under Compose, nginx serves the UI and this returns None. In the native
    single-process runtime the built assets travel inside the executable, so
    the server serves them itself and the household needs no second service.
    """

    configured = os.getenv("DOSEHEARTH_WEB_ROOT")
    if configured and os.path.isdir(configured):
        return configured
    bundle_root = getattr(sys, "_MEIPASS", None)
    if bundle_root:
        candidate = os.path.join(bundle_root, "dosehearth_web")
        if os.path.isdir(candidate):
            return candidate
    return None


def _notification_tick() -> None:
    # Reminder advancement takes FOR UPDATE locks on every regimen in the
    # household — the same rows record_dose needs — and on SQLite it holds the
    # single write lane. Delivery then makes outbound HTTP and SMTP calls that
    # block for their full timeout, so running both in one transaction let an
    # unreachable relay or mail host stall dose recording for minutes at a
    # time. Committing the advancement here releases those locks before the
    # first byte goes out; delivery manages its own short transactions.
    with session_scope() as session:
        household_ids = list(session.scalars(select(TenantDirectory.household_id)))
    for household_id in household_ids:
        with session_scope(household_id) as session:
            advance_reminders(session, household_id)
        # Each delivery phase owns a short tenant-scoped transaction; never
        # keep reminder advancement locks open across provider/network I/O.
        process_notification_deliveries(
            session_factory=lambda household_id=household_id: session_scope(household_id)
        )
        with session_scope(household_id) as session:
            process_due_backups(session, get_engine(), household_id=household_id)


def _notification_worker_interval_seconds() -> int:
    configured = os.getenv("DOSEHEARTH_REMINDER_WORKER_SECONDS", "30")
    try:
        return max(10, int(configured))
    except ValueError as error:
        raise RuntimeError(
            "DOSEHEARTH_REMINDER_WORKER_SECONDS must be an integer number of seconds"
        ) from error


async def _notification_worker(interval: int) -> None:
    while True:
        await asyncio.sleep(interval)
        try:
            await asyncio.to_thread(_notification_tick)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("reminder delivery worker tick failed")


def _verified_pre_upgrade_backup() -> None:
    """Refuse a data-bearing automatic migration without a verified snapshot."""

    migration_engine = get_migration_engine()
    before = current_revision(migration_engine)
    after = head_revision()
    if before == after:
        return
    if before is None and legacy_baseline_state(migration_engine) == "empty":
        # No alembic_version row and none of the pre-Alembic tables either:
        # a genuinely fresh install, not a populated database that predates
        # Alembic. ensure_current() adopts a populated one at the baseline
        # revision below, which is exactly the "data-bearing" migration
        # this snapshot exists to protect.
        return
    passphrase = os.getenv("DOSEHEARTH_BACKUP_PASSPHRASE", "")
    single_household = (
        os.getenv("DOSEHEARTH_DEPLOYMENT_MODE", "single_household")
        == "single_household"
    )
    if not passphrase and single_household:
        # Prefer the household's explicitly retained recovery passphrase when
        # one already exists. Raw SQL keeps this tolerant of databases from
        # before backup_settings was introduced.
        stored: object | None = None
        try:
            with migration_engine.connect() as connection:
                stored = connection.execute(
                    text(
                        "SELECT encryption_passphrase FROM backup_settings "
                        "WHERE encryption_passphrase IS NOT NULL LIMIT 1"
                    )
                ).scalar()
        except SQLAlchemyError:
            stored = None
        if isinstance(stored, str):
            try:
                passphrase = decrypt_secret(stored)
            except MasterKeyError as exc:
                raise RuntimeError(
                    "the configured backup recovery passphrase cannot be decrypted "
                    "with this installation's master key"
                ) from exc

    if (
        not passphrase
        and single_household
        and os.getenv("DOSEHEARTH_NATIVE_RUNTIME", "").lower() == "true"
    ):
        # A first native upgrade can precede any manager-configured backup.
        # Derive a stable, domain-separated local rollback key from master.key
        # rather than either skipping the snapshot or requiring a clear secret
        # in the Windows service / launch daemon definition.
        passphrase = native_pre_upgrade_passphrase()
        logger.warning(
            "using host-protected native recovery key for pre-upgrade rollback snapshot; "
            "configure Backup & recovery for portable disaster recovery"
        )

    if not passphrase:
        raise RuntimeError(
            "database migration requires DOSEHEARTH_BACKUP_PASSPHRASE so DoseHearth "
            "can create and test a pre-upgrade recovery snapshot"
        )
    state = os.getenv("DOSEHEARTH_STATE_DIR") or os.getenv("DOSEHEARTH_DATA_DIR")
    directory = (
        Path(state).expanduser() / "backups" / "pre-upgrade"
        if state
        else Path.home() / ".local/share/dosehearth/backups/pre-upgrade"
    )
    target = directory / backup_filename()
    artifact = create_verified_backup(get_engine(), target, passphrase)
    logger.warning(
        "created verified pre-upgrade backup %s (%s -> %s, sha256=%s)",
        artifact.path,
        before,
        after,
        artifact.sha256,
    )


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # A household server has no database administrator, so it migrates itself
    # on boot. Set DOSEHEARTH_AUTO_MIGRATE=false where an operator runs
    # `alembic upgrade head` as a separate, supervised deployment step —
    # that disables the upgrade, not the check: the server still refuses to
    # start against a stale or unversioned database either way.
    if os.getenv("DOSEHEARTH_AUTO_MIGRATE", "true").lower() != "false":
        _verified_pre_upgrade_backup()
        ensure_current(get_migration_engine())
        verify_current(get_engine())
    else:
        verify_current()
    verify_runtime_tenant_isolation(get_engine(), get_migration_engine())
    if os.getenv("DOSEHEARTH_NATIVE_RUNTIME", "").lower() == "true":
        with get_engine().connect() as connection:
            missing = connection.execute(
                select(Household.id).outerjoin(
                    TenantDirectory, Household.id == TenantDirectory.household_id
                ).where(TenantDirectory.household_id.is_(None)).limit(1)
            ).first()
        if missing:
            raise RuntimeError(
                "existing household data is missing its tenant directory; an earlier "
                "upgrade may have removed dependent records. Stop the service and "
                "restore a verified pre-upgrade backup before restarting. See "
                "docs/operations.md, Windows upgrade recovery."
            )
    worker: asyncio.Task[None] | None = None
    if os.getenv("DOSEHEARTH_REMINDER_WORKER", "true").lower() != "false":
        worker = asyncio.create_task(
            _notification_worker(_notification_worker_interval_seconds())
        )
    try:
        yield
    finally:
        if worker is not None:
            worker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await worker


app = FastAPI(
    title="DoseHearth API",
    version=__version__,
    description=(
        "Administrative medication scheduling, inventory, and dose logging "
        "for a self-hosted household server. No medical advice."
    ),
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "Idempotency-Key",
        "X-CSRF-Token",
        "X-DoseHearth-Client",
        "X-DoseHearth-Filename",
        "X-DoseHearth-Filename-UTF8",
        "X-DoseHearth-Document-Type",
    ],
)


@app.middleware("http")
async def security_headers(request: FastAPIRequest, call_next):
    """Apply the same browser boundary to native and reverse-proxy serving."""

    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    response.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
    response.headers.setdefault(
        "Permissions-Policy",
        "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
    )
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; "
        "form-action 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
        "font-src 'self'; connect-src 'self'; worker-src 'self' blob:; manifest-src 'self'",
    )
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    elif response.headers.get("content-type", "").startswith("text/html"):
        # Revalidate the shell on every visit after an in-place upgrade. An
        # old shell may reference hashed assets absent from the new bundle.
        response.headers["Cache-Control"] = "no-cache"
    forwarded = request.headers.get("X-Forwarded-Proto", "").split(",", 1)[0].strip()
    if request.url.scheme == "https" or forwarded.lower() == "https":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return response


app.include_router(auth.router)
app.include_router(ai_settings.router)
app.include_router(documents.router)
app.include_router(backups.router)
app.include_router(fhir.router)
app.include_router(members.router)
app.include_router(profile_access.router)
app.include_router(sessions.router)
app.include_router(household.router)
app.include_router(regimens.router)
app.include_router(routines.router)
app.include_router(travel.router)
app.include_router(schedule.router)
app.include_router(doses.router)
app.include_router(reminders.router)
app.include_router(inventory.router)
app.include_router(sharing.router)
app.include_router(system.router)


@app.get("/healthz", tags=["system"])
def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


@app.get("/api/v1/system/capabilities", tags=["system"])
def capabilities() -> dict[str, object]:
    return {
        "deployment_mode": os.getenv("DOSEHEARTH_DEPLOYMENT_MODE", "single_household"),
        "medical_capability": "administrative_only",
        "cloud_ai": False,
        "external_ai_endpoint_configurable": True,
        "push_relay_enabled_by_default": False,
        "implemented": [
            "household_setup_and_authentication",
            "profiles_and_medication_catalogue",
            "regimens_with_explicit_supersession",
            "schedule_model_v2_calendar_elapsed_prn_phase_cycle_relative",
            "timezone_and_dst_resolution",
            "persisted_profile_travel_contexts",
            "dose_resolution_revisions_and_offline_idempotency",
            "compensating_inventory_corrections_and_attention_state",
            "unit_and_expiry_aware_inventory_forecast",
            "planned_and_observed_routine_anchors",
            "mobile_encrypted_dose_and_reminder_outboxes",
            "android_and_ios_local_reminder_orchestration",
            "caregiver_attention_and_escalation_state_machine",
            "opaque_push_relay_registration_and_wake_adapter",
            "smtp_and_signed_webhook_escalation",
            "operator_approved_mobile_http_transport",
            "manager_ai_provider_configuration",
            "encrypted_documents_and_local_ocr_review",
            "mobile_document_capture_and_on_device_ocr",
            "human_approved_prescription_activation",
            "encrypted_verified_backup_and_pre_upgrade_snapshot",
            "sqlite_offline_restore_with_recovery_copy",
            "postgresql_disposable_restore_verification",
            "expiring_selective_emergency_sharing",
            "review_gated_fhir_r4_r5_exchange",
            "postgresql_forced_row_level_tenant_isolation",
            "multi_household_operator_tenant_provisioning",
            "self_hostable_or_hosted_opaque_push_relay_service",
        ],
        "not_implemented": [
            "production_mobile_signing_and_real_device_qualification",
            "postgresql_operator_replacement_restore",
            "healthkit_and_health_connect",
            "calendar_widget_wearable_home_assistant_and_mqtt_integrations",
            "barcode_and_document_language_pack_qualification",
            "structured_lab_and_general_record_workflows",
            "human_reviewed_translations_and_accessibility_qualification",
        ],
    }


# Mounted last so a catch-all static route cannot shadow an API route.
_root = _web_root()
if _root:
    app.mount("/", StaticFiles(directory=_root, html=True), name="web-admin")
