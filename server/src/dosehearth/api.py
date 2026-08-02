from __future__ import annotations

import os
import sys
from datetime import datetime, time
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from dosehearth import __version__
from dosehearth.domain.inventory import (
    ConversionGraph,
    StockLot,
    UnitConversion,
    forecast_runout,
)
from dosehearth.domain.scheduling import (
    AmbiguousTimePolicy,
    FixedLocalRule,
    TimezoneBehavior,
    generate_fixed_occurrences,
)


class FixedSchedulePreviewRequest(BaseModel):
    regimen_version_id: UUID
    rule_id: UUID
    local_times: list[str] = Field(min_length=1)
    home_timezone: str
    timezone_behavior: Literal["home", "travel_local"] = "home"
    travel_timezone: str | None = None
    weekdays: list[int] = Field(default_factory=lambda: list(range(7)))
    ambiguous_time_policy: Literal["earlier", "later"] = "earlier"
    dose_variant: str = "default"
    window_start: datetime
    window_end: datetime


class OccurrenceResponse(BaseModel):
    occurrence_id: UUID
    scheduled_at: datetime
    nominal_local: datetime | None
    timezone: str | None
    dose_variant: str


class ConversionInput(BaseModel):
    from_unit: str
    to_unit: str
    multiplier: Decimal = Field(gt=0)


class StockLotInput(BaseModel):
    lot_id: UUID
    quantity: Decimal = Field(ge=0)
    unit: str
    expires_on: datetime | None = None
    acquired_on: datetime | None = None


class InventoryForecastRequest(BaseModel):
    lots: list[StockLotInput]
    conversions: list[ConversionInput] = Field(default_factory=list)
    projected_daily_use: Decimal = Field(ge=0)
    unit: str
    as_of: datetime
    expiry_warning_days: int = Field(default=30, ge=0, le=3650)


def _allowed_origins() -> list[str]:
    raw = os.getenv("DOSEHEARTH_ALLOWED_ORIGINS", "https://localhost")
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


def _web_root() -> str | None:
    configured = os.getenv("DOSEHEARTH_WEB_ROOT")
    if configured and os.path.isdir(configured):
        return configured
    bundle_root = getattr(sys, "_MEIPASS", None)
    if bundle_root:
        candidate = os.path.join(bundle_root, "dosehearth_web")
        if os.path.isdir(candidate):
            return candidate
    return None


app = FastAPI(
    title="DoseHearth API",
    version=__version__,
    description="Administrative medication scheduling and inventory API. No medical advice.",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
)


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
        "implemented_foundation": [
            "fixed_time_schedule_preview",
            "timezone_and_dst_resolution",
            "inventory_unit_conversion",
            "runout_forecast",
        ],
    }


@app.post(
    "/api/v1/schedules/preview",
    response_model=list[OccurrenceResponse],
    tags=["scheduling"],
)
def preview_fixed_schedule(request: FixedSchedulePreviewRequest) -> list[OccurrenceResponse]:
    try:
        parsed_times = tuple(time.fromisoformat(value) for value in request.local_times)
        rule = FixedLocalRule(
            rule_id=request.rule_id,
            local_times=parsed_times,
            home_timezone=request.home_timezone,
            timezone_behavior=TimezoneBehavior(request.timezone_behavior),
            weekdays=frozenset(request.weekdays),
            ambiguous_time_policy=AmbiguousTimePolicy(request.ambiguous_time_policy),
            dose_variant=request.dose_variant,
        )
        occurrences = generate_fixed_occurrences(
            request.regimen_version_id,
            rule,
            request.window_start,
            request.window_end,
            travel_timezone=request.travel_timezone,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    return [
        OccurrenceResponse(
            occurrence_id=occurrence.occurrence_id,
            scheduled_at=occurrence.scheduled_at,
            nominal_local=occurrence.nominal_local,
            timezone=occurrence.timezone,
            dose_variant=occurrence.dose_variant,
        )
        for occurrence in occurrences
    ]


@app.post("/api/v1/inventory/forecast", tags=["inventory"])
def inventory_forecast(request: InventoryForecastRequest) -> dict[str, object]:
    graph = ConversionGraph(
        [
            UnitConversion(item.from_unit, item.to_unit, item.multiplier)
            for item in request.conversions
        ]
    )
    lots = [
        StockLot(
            lot_id=item.lot_id,
            quantity=item.quantity,
            unit=item.unit,
            expires_on=item.expires_on.date() if item.expires_on else None,
            acquired_on=item.acquired_on.date() if item.acquired_on else None,
        )
        for item in request.lots
    ]
    try:
        result = forecast_runout(
            lots,
            request.projected_daily_use,
            request.unit,
            graph,
            as_of=request.as_of,
            expiry_warning_days=request.expiry_warning_days,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    return {
        "usable_quantity": str(result.usable_quantity),
        "unit": result.unit,
        "projected_daily_use": str(result.projected_daily_use),
        "days_remaining": str(result.days_remaining) if result.days_remaining is not None else None,
        "projected_runout_at": result.projected_runout_at,
        "expired_lot_ids": result.expired_lot_ids,
        "expiring_lot_ids": result.expiring_lot_ids,
        "disclaimer": (
            "Forecast from recorded inventory and regimen only; it is not medical advice."
        ),
    }


web_root = _web_root()
if web_root:
    app.mount("/", StaticFiles(directory=web_root, html=True), name="web-admin")
