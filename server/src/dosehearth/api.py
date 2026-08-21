"""DoseHearth household server application.

Administrative medication scheduling, inventory, and dose logging. DoseHearth
does not give medical advice, check interactions, or change a dosage.
"""

from __future__ import annotations

import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from dosehearth import __version__
from dosehearth.migrate import ensure_current, verify_current
from dosehearth.routers import (
    ai_settings,
    auth,
    doses,
    household,
    inventory,
    members,
    profile_access,
    regimens,
    routines,
    schedule,
    sessions,
    system,
    travel,
)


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


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # A household server has no database administrator, so it migrates itself
    # on boot. Set DOSEHEARTH_AUTO_MIGRATE=false where an operator runs
    # `alembic upgrade head` as a separate, supervised deployment step —
    # that disables the upgrade, not the check: the server still refuses to
    # start against a stale or unversioned database either way.
    if os.getenv("DOSEHEARTH_AUTO_MIGRATE", "true").lower() != "false":
        ensure_current()
    else:
        verify_current()
    yield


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
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
)

app.include_router(auth.router)
app.include_router(ai_settings.router)
app.include_router(members.router)
app.include_router(profile_access.router)
app.include_router(sessions.router)
app.include_router(household.router)
app.include_router(regimens.router)
app.include_router(routines.router)
app.include_router(travel.router)
app.include_router(schedule.router)
app.include_router(doses.router)
app.include_router(inventory.router)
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
            "manager_ai_provider_configuration",
        ],
        "not_implemented": [
            "mobile_dose_outbox_and_native_reminder_orchestration",
            "verified_backup_restore_and_upgrade_rollback",
            "document_capture_and_ocr_extraction",
            "push_notification_relay",
            "caregiver_escalation_workflow",
            "multi_household_postgresql_rls",
            "fhir_integrations_and_emergency_sharing",
        ],
    }


# Mounted last so a catch-all static route cannot shadow an API route.
_root = _web_root()
if _root:
    app.mount("/", StaticFiles(directory=_root, html=True), name="web-admin")
