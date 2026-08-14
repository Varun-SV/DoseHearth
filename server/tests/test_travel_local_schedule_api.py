from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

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


def test_today_requires_explicit_travel_context(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    _create_travel_local_regimen(client, household)

    response = client.get("/api/v1/schedule/today", headers=household["headers"])

    assert response.status_code == 422
    assert "travel_timezone is required" in response.json()["detail"]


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
