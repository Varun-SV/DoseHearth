from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient


def _create_travel_local_regimen(
    client: TestClient,
    household: dict[str, Any],
) -> dict[str, Any]:
    response = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {
                "kind": "fixed",
                "local_times": ["08:00", "20:00"],
            },
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "Asia/Kolkata",
            "timezone_behavior": "travel_local",
            "start_at": (datetime.now(UTC) - timedelta(days=1)).isoformat(),
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _create_home_regimen(
    client: TestClient,
    household: dict[str, Any],
) -> dict[str, Any]:
    response = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {
                "kind": "fixed",
                "local_times": ["09:00", "21:00"],
            },
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "Asia/Kolkata",
            "timezone_behavior": "home",
            "start_at": (datetime.now(UTC) - timedelta(days=1)).isoformat(),
            "acknowledge_concurrent": True,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_today_uses_home_timezone_until_travel_is_explicitly_recorded(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    _create_travel_local_regimen(client, household)

    response = client.get("/api/v1/schedule/today", headers=household["headers"])

    assert response.status_code == 200, response.text
    assert response.json()
    assert {item["timezone"] for item in response.json()} == {"Asia/Kolkata"}


def test_today_can_omit_only_unresolved_travel_local_occurrences(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    travel = _create_travel_local_regimen(client, household)
    home = _create_home_regimen(client, household)

    response = client.get(
        "/api/v1/schedule/today",
        headers=household["headers"],
        params={"omit_unresolved_travel_local": "true"},
    )

    assert response.status_code == 200, response.text
    scheduled = response.json()
    assert scheduled
    regimen_ids = {item["regimen_id"] for item in scheduled}
    assert home["id"] in regimen_ids
    assert travel["id"] not in regimen_ids


def test_today_keeps_a_travel_local_regimen_whose_context_is_verified_when_omitting(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    """omit_unresolved_travel_local must only drop travel-local regimens
    that are genuinely unresolved. A profile with a persisted, applicable
    TravelContext should be projected the normal way, not filtered out
    just because its regimen kind is travel_local."""

    travel = _create_travel_local_regimen(client, household)
    home = _create_home_regimen(client, household)
    now = datetime.now(UTC)
    context = client.post(
        "/api/v1/travel-contexts",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "timezone": "Europe/London",
            "effective_from": (now - timedelta(days=1)).isoformat(),
            "effective_until": (now + timedelta(days=2)).isoformat(),
            "note": "Verified before travel",
        },
    )
    assert context.status_code == 201, context.text

    response = client.get(
        "/api/v1/schedule/today",
        headers=household["headers"],
        params={"omit_unresolved_travel_local": "true"},
    )

    assert response.status_code == 200, response.text
    scheduled = response.json()
    regimen_ids = {item["regimen_id"] for item in scheduled}
    assert home["id"] in regimen_ids
    assert travel["id"] in regimen_ids
    travel_items = [item for item in scheduled if item["regimen_id"] == travel["id"]]
    assert travel_items
    assert all(item["timezone"] == "Europe/London" for item in travel_items)


def test_today_rejects_unscoped_travel_timezone(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    _create_travel_local_regimen(client, household)

    response = client.get(
        "/api/v1/schedule/today",
        headers=household["headers"],
        params={"travel_timezone": "Europe/London"},
    )

    assert response.status_code == 422
    assert "profile_id is required" in response.json()["detail"]


def test_today_accepts_profile_scoped_verified_travel_timezone(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    _create_travel_local_regimen(client, household)

    response = client.get(
        "/api/v1/schedule/today",
        headers=household["headers"],
        params={
            "profile_id": household["profile"]["id"],
            "travel_timezone": "Europe/London",
        },
    )

    assert response.status_code == 200, response.text
    scheduled = response.json()
    assert scheduled
    assert all(item["timezone"] == "Europe/London" for item in scheduled)


def test_persisted_travel_context_drives_schedule_without_request_timezone(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    _create_travel_local_regimen(client, household)
    now = datetime.now(UTC)
    payload = {
        "profile_id": household["profile"]["id"],
        "timezone": "Europe/London",
        "effective_from": (now - timedelta(days=1)).isoformat(),
        "effective_until": (now + timedelta(days=2)).isoformat(),
        "note": "Verified before travel",
    }
    preview = client.post(
        "/api/v1/travel-contexts/preview",
        headers=household["headers"],
        json=payload,
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()
    assert {item["after_timezone"] for item in preview.json()} == {"Europe/London"}
    context = client.post(
        "/api/v1/travel-contexts",
        headers=household["headers"],
        json=payload,
    )
    assert context.status_code == 201, context.text

    response = client.get(
        "/api/v1/schedule/today",
        headers=household["headers"],
        params={"profile_id": household["profile"]["id"]},
    )
    assert response.status_code == 200, response.text
    assert response.json()
    assert {item["timezone"] for item in response.json()} == {"Europe/London"}

    # Dose validation regenerates the occurrence from the persisted travel
    # context. Client-supplied UTC metadata is not trusted or required.
    target = min(
        response.json(),
        key=lambda item: abs(
            datetime.fromisoformat(item["scheduled_at"]).timestamp() - now.timestamp()
        ),
    )
    logged = client.post(
        "/api/v1/doses",
        headers=household["headers"],
        json={
            "regimen_id": target["regimen_id"],
            "occurrence_id": target["occurrence_id"],
            "action": "skipped",
            "occurred_at": now.isoformat(),
            "device_id": str(uuid4()),
            "device_sequence": 1,
        },
    )
    assert logged.status_code == 201, logged.text
    assert datetime.fromisoformat(logged.json()["scheduled_at"]) == datetime.fromisoformat(
        target["scheduled_at"]
    )


def test_travel_contexts_for_one_profile_cannot_overlap(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    now = datetime.now(UTC)
    first = client.post(
        "/api/v1/travel-contexts",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "timezone": "Europe/London",
            "effective_from": now.isoformat(),
            "effective_until": (now + timedelta(days=4)).isoformat(),
        },
    )
    assert first.status_code == 201, first.text
    overlap = client.post(
        "/api/v1/travel-contexts",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "timezone": "Europe/Paris",
            "effective_from": (now + timedelta(days=2)).isoformat(),
            "effective_until": (now + timedelta(days=5)).isoformat(),
        },
    )
    assert overlap.status_code == 409
