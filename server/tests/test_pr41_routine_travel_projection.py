"""Regressions for PR #41 routine-event retiming and travel preview parity."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

KOLKATA = ZoneInfo("Asia/Kolkata")

_CLOCK_MODULES = (
    "models",
    "schemas",
    "services",
    "schedule_context",
    "routers.routines",
    "routers.schedule",
    "routers.regimens",
    "routers.doses",
    "routers.travel",
)


def _freeze(monkeypatch: pytest.MonkeyPatch, now: datetime) -> None:
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            return now.astimezone(tz) if tz is not None else now.replace(tzinfo=None)

    for module in _CLOCK_MODULES:
        monkeypatch.setattr(f"dosehearth.{module}.datetime", Clock)


def _create_relative_regimen(
    client: TestClient,
    household: dict[str, Any],
    anchor_id: str,
    *,
    anchor_date: str,
    start_at: str,
    offset_minutes: int = 30,
) -> dict[str, Any]:
    variant_id = str(uuid4())
    response = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule": {
                "version": 2,
                "dose_variants": [
                    {
                        "variant_id": variant_id,
                        "label": "After dinner",
                        "prescribed_quantity": "1",
                        "prescribed_unit": "tablet",
                        "inventory_quantity": "1",
                        "inventory_unit": "tablet",
                    }
                ],
                "rules": [
                    {
                        "kind": "relative",
                        "dose_variant_id": variant_id,
                        "routine_anchor_id": anchor_id,
                        "offset_minutes": offset_minutes,
                        "recurrence": {"kind": "daily", "anchor_date": anchor_date},
                    }
                ],
            },
            "home_timezone": "Asia/Kolkata",
            "start_at": start_at,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_routine_event_cannot_retime_an_already_resolved_relative_dose(
    client: TestClient, household: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An observed routine event must not move a dose someone already resolved."""

    now = datetime(2026, 8, 21, 12, tzinfo=UTC)  # 17:30 IST, before the 20:30 dose
    _freeze(monkeypatch, now)
    target_date = now.astimezone(KOLKATA).date()
    target = target_date.isoformat()
    next_day = (target_date + timedelta(days=1)).isoformat()

    anchor = client.post(
        "/api/v1/routines/anchors",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "label": "Dinner",
            "default_local_time": "20:00:00",
        },
    )
    assert anchor.status_code == 201, anchor.text
    anchor_id = anchor.json()["id"]

    regimen = _create_relative_regimen(
        client,
        household,
        anchor_id,
        anchor_date=target,
        start_at=f"{(target_date - timedelta(days=1)).isoformat()}T00:00:00Z",
    )

    params = {"window_start": f"{target}T00:00:00Z", "window_end": f"{next_day}T00:00:00Z"}
    planned = client.get(
        "/api/v1/schedule", headers=household["headers"], params=params
    ).json()
    assert len(planned) == 1, planned
    dose = planned[0]
    # 20:00 IST dinner + 30 min = 20:30 IST = 15:00 UTC, still in the future.
    assert dose["scheduled_at"] == "2026-08-21T15:00:00Z"

    # A caregiver resolves the future dose early, which the override path
    # already treats as making the occurrence's timing authoritative.
    resolved = client.post(
        "/api/v1/doses",
        headers=household["headers"],
        json={
            "regimen_id": regimen["id"],
            "occurrence_id": dose["occurrence_id"],
            "scheduled_at": dose["scheduled_at"],
            "action": "taken",
            "occurred_at": now.isoformat(),
            "device_id": str(uuid4()),
            "device_sequence": 1,
        },
    )
    assert resolved.status_code == 201, resolved.text

    # Dinner is then observed early. Left unguarded this retimes the very
    # occurrence the dose above was recorded against.
    rejected = client.post(
        "/api/v1/routines/events",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "routine_anchor_id": anchor_id,
            "occurred_at": (now - timedelta(minutes=5)).isoformat(),
            "device_id": str(uuid4()),
            "device_sequence": 1,
        },
    )
    assert rejected.status_code == 409, rejected.text

    after = client.get(
        "/api/v1/schedule", headers=household["headers"], params=params
    ).json()
    assert len(after) == 1
    assert after[0]["occurrence_id"] == dose["occurrence_id"]
    assert after[0]["scheduled_at"] == dose["scheduled_at"]
    assert after[0]["status"] == "taken"


def _schedule_map(
    client: TestClient, household: dict[str, Any], params: dict[str, str]
) -> dict[str, str]:
    response = client.get("/api/v1/schedule", headers=household["headers"], params=params)
    assert response.status_code == 200, response.text
    return {item["occurrence_id"]: item["scheduled_at"] for item in response.json()}


def test_travel_preview_matches_the_schedule_that_saving_it_produces(
    client: TestClient, household: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Previewing then saving one proposal must yield the same occurrences.

    The boundary here is eastward: the 08:00 local slot on the transition day
    lands after the outgoing context in its old zone and before the incoming
    one in its new zone, so no segment claims it. Applying the proposed zone
    uniformly across the window -- as the preview used to -- loses it.
    """

    now = datetime(2026, 8, 20, tzinfo=UTC)
    _freeze(monkeypatch, now)
    boundary = datetime(2026, 8, 22, tzinfo=UTC)
    until = boundary + timedelta(days=3)

    created = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {"kind": "fixed", "local_times": ["08:00"]},
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "Asia/Kolkata",
            "timezone_behavior": "travel_local",
            "start_at": (now - timedelta(days=1)).isoformat(),
        },
    )
    assert created.status_code == 201, created.text

    outgoing = client.post(
        "/api/v1/travel-contexts",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "timezone": "America/Los_Angeles",
            "effective_from": (boundary - timedelta(days=2)).isoformat(),
            "effective_until": boundary.isoformat(),
        },
    )
    assert outgoing.status_code == 201, outgoing.text

    proposal = {
        "profile_id": household["profile"]["id"],
        "timezone": "Asia/Tokyo",
        "effective_from": boundary.isoformat(),
        "effective_until": until.isoformat(),
    }
    params = {"window_start": boundary.isoformat(), "window_end": until.isoformat()}

    before = _schedule_map(client, household, params)
    preview = client.post(
        "/api/v1/travel-contexts/preview", headers=household["headers"], json=proposal
    )
    assert preview.status_code == 200, preview.text

    predicted = dict(before)
    for change in preview.json():
        if change["after_scheduled_at"] is None:
            predicted.pop(change["occurrence_id"], None)
        else:
            predicted[change["occurrence_id"]] = change["after_scheduled_at"]

    saved = client.post(
        "/api/v1/travel-contexts", headers=household["headers"], json=proposal
    )
    assert saved.status_code == 201, saved.text

    assert predicted == _schedule_map(client, household, params)


def test_resolved_dose_guard_survives_a_flush_assigned_recorded_at(
    client: TestClient, household: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The guard must not depend on the clock standing still across the flush.

    RoutineEvent.created_at is `default=_now`, which SQLAlchemy evaluates
    during session.flush() -- strictly after the router captured its own
    comparison instant. generate_relative_occurrences() skips any observation
    whose recorded_at is later than that instant, so the freshly inserted
    event was invisible to the "after" projection: nothing looked changed and
    the guard passed a mutation it exists to refuse. The earlier regression
    missed this only because it froze the clock in dosehearth.models too,
    which made created_at land exactly on the captured instant.

    Here models' clock runs one microsecond ahead, which is what a real flush
    does.
    """

    now = datetime(2026, 8, 21, 12, tzinfo=UTC)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            return now.astimezone(tz) if tz is not None else now.replace(tzinfo=None)

    class FlushClock(datetime):
        """models._now() resolves at flush, after the router's instant."""

        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            moment = now + timedelta(microseconds=1)
            return moment.astimezone(tz) if tz is not None else moment.replace(tzinfo=None)

    for module in (
        "schemas", "services", "schedule_context",
        "routers.routines", "routers.schedule", "routers.regimens", "routers.doses",
    ):
        monkeypatch.setattr(f"dosehearth.{module}.datetime", Clock)
    monkeypatch.setattr("dosehearth.models.datetime", FlushClock)

    target_date = now.astimezone(KOLKATA).date()
    target = target_date.isoformat()
    next_day = (target_date + timedelta(days=1)).isoformat()

    anchor = client.post(
        "/api/v1/routines/anchors",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "label": "Dinner",
            "default_local_time": "20:00:00",
        },
    )
    assert anchor.status_code == 201, anchor.text
    anchor_id = anchor.json()["id"]

    regimen = _create_relative_regimen(
        client,
        household,
        anchor_id,
        anchor_date=target,
        start_at=f"{(target_date - timedelta(days=1)).isoformat()}T00:00:00Z",
    )

    params = {"window_start": f"{target}T00:00:00Z", "window_end": f"{next_day}T00:00:00Z"}
    dose = client.get(
        "/api/v1/schedule", headers=household["headers"], params=params
    ).json()[0]
    assert dose["scheduled_at"] == "2026-08-21T15:00:00Z"

    resolved = client.post(
        "/api/v1/doses",
        headers=household["headers"],
        json={
            "regimen_id": regimen["id"],
            "occurrence_id": dose["occurrence_id"],
            "scheduled_at": dose["scheduled_at"],
            "action": "taken",
            "occurred_at": now.isoformat(),
            "device_id": str(uuid4()),
            "device_sequence": 1,
        },
    )
    assert resolved.status_code == 201, resolved.text

    rejected = client.post(
        "/api/v1/routines/events",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "routine_anchor_id": anchor_id,
            "occurred_at": (now - timedelta(minutes=5)).isoformat(),
            "device_id": str(uuid4()),
            "device_sequence": 1,
        },
    )
    assert rejected.status_code == 409, rejected.text

    after = client.get(
        "/api/v1/schedule", headers=household["headers"], params=params
    ).json()
    assert after[0]["scheduled_at"] == dose["scheduled_at"]
