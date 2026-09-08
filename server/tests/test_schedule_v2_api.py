"""Executable Schedule Model V2 API coverage."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient


def test_multiple_calendar_rules_can_alternate_dose_variants(
    client: TestClient,
    household: dict,
) -> None:
    first_variant = str(uuid4())
    second_variant = str(uuid4())
    start = datetime(2026, 8, 21, tzinfo=UTC)
    created = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule": {
                "version": 2,
                "dose_variants": [
                    {
                        "variant_id": first_variant,
                        "label": "5 mg day",
                        "prescribed_quantity": "5",
                        "prescribed_unit": "mg",
                        "inventory_quantity": "1",
                        "inventory_unit": "tablet",
                    },
                    {
                        "variant_id": second_variant,
                        "label": "10 mg day",
                        "prescribed_quantity": "10",
                        "prescribed_unit": "mg",
                        "inventory_quantity": "2",
                        "inventory_unit": "tablet",
                    },
                ],
                "rules": [
                    {
                        "kind": "calendar",
                        "dose_variant_id": first_variant,
                        "local_times": ["08:00"],
                        "recurrence": {
                            "kind": "daily",
                            "anchor_date": "2026-08-21",
                            "interval": 2,
                        },
                    },
                    {
                        "kind": "calendar",
                        "dose_variant_id": second_variant,
                        "local_times": ["08:00"],
                        "recurrence": {
                            "kind": "daily",
                            "anchor_date": "2026-08-22",
                            "interval": 2,
                        },
                    },
                ],
            },
            "home_timezone": "UTC",
            "start_at": start.isoformat(),
        },
    )
    assert created.status_code == 201, created.text

    schedule = client.get(
        "/api/v1/schedule",
        headers=household["headers"],
        params={
            "window_start": start.isoformat(),
            "window_end": (start + timedelta(days=4)).isoformat(),
        },
    )
    assert schedule.status_code == 200, schedule.text
    rows = schedule.json()
    assert [row["dose_variant_label"] for row in rows] == [
        "5 mg day",
        "10 mg day",
        "5 mg day",
        "10 mg day",
    ]
    assert [row["dose_quantity"] for row in rows] == ["5", "10", "5", "10"]


def test_relative_schedule_uses_planned_override_then_actual_event(
    client: TestClient,
    household: dict,
) -> None:
    # This test needs one local calendar day that straddles "now": a past
    # instant for the observed routine event (schemas.py rejects a future
    # occurred_at) and a still-future planned slot, because an observation
    # recorded after its planned instant has already passed deliberately
    # does NOT retime the occurrence (generate_relative_occurrences'
    # `recorded_at >= planned_utc` guard -- it must not move a slot the
    # household may already have acted on).
    #
    # Pinning the zone made that straddle a property of the wall clock: with
    # Asia/Kolkata and a hardcoded 21:30 slot the test only passed when the
    # suite happened to run before 16:00 UTC, and CI went red the first time
    # it ran in the evening. Choose the zone from the clock instead, so local
    # "now" is always mid-morning and both instants exist on the same local
    # day whenever the suite runs. Etc/GMT zones are whole-hour and DST-free,
    # which keeps the arithmetic below exact (their sign is inverted: UTC+5
    # is "Etc/GMT-5").
    now = datetime.now(UTC)
    offset_hours = (10 - now.hour) % 24
    if offset_hours > 14:  # keep within the Etc/GMT-14..Etc/GMT+12 range
        offset_hours -= 24
    zone = ZoneInfo(f"Etc/GMT{-offset_hours:+d}")
    local_now = now.astimezone(zone)
    assert 10 <= local_now.hour < 11, local_now  # mid-morning, by construction

    target_date = local_now.date()
    target = target_date.isoformat()
    previous_day = (target_date - timedelta(days=1)).isoformat()
    # The query window must cover the full zone-local target day, not the UTC
    # calendar day sharing its date string: at a non-zero offset a local
    # instant can fall on the neighbouring UTC day, which a naive
    # f"{target}T00:00:00Z" boundary would exclude.
    window_start = datetime.combine(target_date, time.min, tzinfo=zone).astimezone(UTC)
    window_end = datetime.combine(
        target_date + timedelta(days=1), time.min, tzinfo=zone
    ).astimezone(UTC)
    # Two hours out, so the planned slot (override + 30min offset) is still
    # ahead of the observation recorded below and stays on the target day.
    override_time = (local_now + timedelta(hours=2)).time().replace(
        microsecond=0, second=0
    )
    planned_local = datetime.combine(target_date, override_time) + timedelta(minutes=30)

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
    override = client.post(
        f"/api/v1/routines/anchors/{anchor_id}/overrides",
        headers=household["headers"],
        json={"local_date": target, "local_time": override_time.isoformat()},
    )
    assert override.status_code == 200, override.text

    variant_id = str(uuid4())
    created = client.post(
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
                        "offset_minutes": 30,
                        "recurrence": {
                            "kind": "daily",
                            "anchor_date": target,
                        },
                    }
                ],
            },
            "home_timezone": str(zone),
            "start_at": f"{previous_day}T00:00:00Z",
        },
    )
    assert created.status_code == 201, created.text

    params = {
        "window_start": window_start.isoformat(),
        "window_end": window_end.isoformat(),
    }
    planned = client.get(
        "/api/v1/schedule", headers=household["headers"], params=params
    ).json()
    assert len(planned) == 1
    assert planned[0]["nominal_local"] == planned_local.isoformat()
    occurrence_id = planned[0]["occurrence_id"]

    # Just now (minus a small buffer so it is unambiguously in the past)
    # rather than a fixed clock time: occurred_at can no longer be a future
    # timestamp, so it must be derived from the same `now` as target_date.
    actual_utc = now - timedelta(minutes=1)
    expected_actual_local = (
        actual_utc.astimezone(zone) + timedelta(minutes=30)
    ).replace(tzinfo=None)
    routine_device_id = str(uuid4())
    event_payload = {
        "profile_id": household["profile"]["id"],
        "routine_anchor_id": anchor_id,
        "occurred_at": actual_utc.isoformat(),
        "device_id": routine_device_id,
        "device_sequence": 1,
    }
    event = client.post(
        "/api/v1/routines/events",
        headers=household["headers"],
        json=event_payload,
    )
    assert event.status_code == 201, event.text
    replay = client.post(
        "/api/v1/routines/events",
        headers=household["headers"],
        json=event_payload,
    )
    assert replay.status_code == 201
    assert replay.json()["duplicate"] is True
    collision = client.post(
        "/api/v1/routines/events",
        headers=household["headers"],
        json={
            **event_payload,
            "occurred_at": (actual_utc + timedelta(minutes=5)).isoformat(),
        },
    )
    assert collision.status_code == 409

    actual = client.get(
        "/api/v1/schedule", headers=household["headers"], params=params
    ).json()
    assert actual[0]["nominal_local"] == expected_actual_local.isoformat()
    assert actual[0]["occurrence_id"] == occurrence_id


def test_repeated_override_upserts_for_the_same_date_update_in_place(
    client: TestClient,
    household: dict,
) -> None:
    """upsert_override does a plain check-then-write: without serializing it
    with ``lock_anchor``, two requests for the same anchor and date that
    both see no existing row would both try to INSERT and one would fail on
    the unique constraint. Two sequential upserts for the same date must
    always converge on a single, updated row rather than a duplicate or an
    unhandled error."""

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

    # A date that has already concluded is rejected outright (see the
    # override endpoint's own validation), so this exercises the repeated
    # upsert against a day that is still open.
    target_date = (datetime.now(UTC) + timedelta(days=2)).date().isoformat()
    first = client.post(
        f"/api/v1/routines/anchors/{anchor_id}/overrides",
        headers=household["headers"],
        json={"local_date": target_date, "local_time": "21:00:00"},
    )
    assert first.status_code == 200, first.text

    second = client.post(
        f"/api/v1/routines/anchors/{anchor_id}/overrides",
        headers=household["headers"],
        json={"local_date": target_date, "local_time": "22:00:00", "note": "Pushed later"},
    )
    assert second.status_code == 200, second.text
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["local_time"] == "22:00:00"

    overrides = client.get(
        f"/api/v1/routines/anchors/{anchor_id}/overrides",
        headers=household["headers"],
    )
    assert overrides.status_code == 200, overrides.text
    matching = [item for item in overrides.json() if item["local_date"] == target_date]
    assert len(matching) == 1
    assert matching[0]["local_time"] == "22:00:00"
    assert matching[0]["note"] == "Pushed later"


def test_stopped_regimen_keeps_earlier_occurrences_in_today_history(
    client: TestClient,
    household: dict,
    fixed_regimen: dict,
) -> None:
    before = client.get("/api/v1/schedule/today", headers=household["headers"]).json()
    past = [
        item
        for item in before
        if datetime.fromisoformat(item["scheduled_at"]) <= datetime.now(UTC)
    ]
    assert past
    target = past[-1]
    logged = client.post(
        "/api/v1/doses",
        headers=household["headers"],
        json={
            "regimen_id": fixed_regimen["id"],
            "occurrence_id": target["occurrence_id"],
            "scheduled_at": target["scheduled_at"],
            "action": "taken",
            "occurred_at": target["scheduled_at"],
            "device_id": str(uuid4()),
            "device_sequence": 1,
        },
    )
    assert logged.status_code == 201, logged.text

    stopped = client.post(
        f"/api/v1/regimens/{fixed_regimen['id']}/stop",
        headers=household["headers"],
        json={"reason": "course changed"},
    )
    assert stopped.status_code == 200
    after = client.get("/api/v1/schedule/today", headers=household["headers"]).json()
    retained = next(
        item for item in after if item["occurrence_id"] == target["occurrence_id"]
    )
    assert retained["status"] == "taken"


def test_archiving_profile_with_active_regimen_requires_explicit_stop(
    client: TestClient,
    household: dict,
    fixed_regimen: dict,
) -> None:
    profile_id = household["profile"]["id"]
    blocked = client.delete(
        f"/api/v1/profiles/{profile_id}", headers=household["headers"]
    )
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["regimen_ids"] == [fixed_regimen["id"]]

    archived = client.delete(
        f"/api/v1/profiles/{profile_id}",
        headers=household["headers"],
        params={"stop_active_regimens": True},
    )
    assert archived.status_code == 204
    regimen = client.get(
        "/api/v1/regimens",
        headers=household["headers"],
        params={"include_stopped": True},
    ).json()[0]
    assert regimen["status"] == "stopped"

    rejected = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": profile_id,
            "medication_id": household["medication"]["id"],
            "schedule_rule": {"kind": "fixed", "local_times": ["08:00"]},
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "UTC",
            "start_at": datetime.now(UTC).isoformat(),
        },
    )
    assert rejected.status_code == 409
    assert "archived profile" in rejected.json()["detail"]


def test_elapsed_interval_rule_rejects_a_sub_minute_interval(
    client: TestClient,
    household: dict,
) -> None:
    """An interval far below a minute lets ``timedelta(minutes=float(...))``
    round to zero, and even a nonzero-but-tiny interval would make
    occurrence generation walk a huge number of steps across any real
    forecast window. Both are cut off at the API boundary."""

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
                        "label": "One tablet",
                        "prescribed_quantity": "1",
                        "prescribed_unit": "tablet",
                        "inventory_quantity": "1",
                        "inventory_unit": "tablet",
                    }
                ],
                "rules": [
                    {
                        "kind": "elapsed_interval",
                        "dose_variant_id": variant_id,
                        "anchor_utc": datetime.now(UTC).isoformat(),
                        "every_minutes": "0.0000001",
                    }
                ],
            },
            "home_timezone": "UTC",
            "timezone_behavior": "elapsed",
            "start_at": datetime.now(UTC).isoformat(),
        },
    )
    assert response.status_code == 422
