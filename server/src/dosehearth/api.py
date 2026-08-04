"""DoseHearth household server application.

Administrative medication scheduling, inventory, and dose logging. DoseHearth
does not give medical advice, check interactions, or change a dosage.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from dosehearth import __version__
from dosehearth.db import create_all
from dosehearth.routers import auth, doses, household, inventory, regimens, schedule


def _allowed_origins() -> list[str]:
    raw = os.getenv("DOSEHEARTH_ALLOWED_ORIGINS", "https://localhost")
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # A household server is expected to look after itself; creating the schema
    # on first boot is what makes the single-household SQLite profile installable
    # without a migration step.
    if os.getenv("DOSEHEARTH_AUTO_CREATE_SCHEMA", "true").lower() != "false":
        create_all()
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
app.include_router(household.router)
app.include_router(regimens.router)
app.include_router(schedule.router)
app.include_router(doses.router)
app.include_router(inventory.router)


@app.get("/healthz", tags=["system"])
def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


@app.get("/api/v1/system/capabilities", tags=["system"])
def capabilities() -> dict[str, object]:
    return {
        "deployment_mode": os.getenv("DOSEHEARTH_DEPLOYMENT_MODE", "single_household"),
        "medical_capability": "administrative_only",
        "cloud_ai": False,
        "push_relay_enabled_by_default": False,
        "implemented": [
            "household_setup_and_authentication",
            "profiles_and_medication_catalogue",
            "regimens_with_explicit_supersession",
            "fixed_interval_and_prn_schedules",
            "timezone_and_dst_resolution",
            "dose_logging_with_offline_idempotency",
            "inventory_lots_transactions_and_runout_forecast",
        ],
        "not_implemented": [
            "document_capture_and_ocr_extraction",
            "push_notification_relay",
            "caregiver_escalation_workflow",
        ],
    }
