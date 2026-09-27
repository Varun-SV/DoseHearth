"""As-needed (PRN) dosing limits.

These limits come from what a prescriber wrote and the household entered.
Enforcing them is administrative record-keeping, not clinical judgement.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

DEVICE = "22222222-2222-2222-2222-222222222222"


@pytest.fixture()
def prn_regimen(client: TestClient, household: dict[str, Any]) -> dict[str, Any]:
    response = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {
                "kind": "prn",
                "max_doses": 2,
                "rolling_window_hours": "24",
                "minimum_interval_hours": "6",
            },
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "Asia/Kolkata",
            "start_at": (datetime.now(UTC) - timedelta(days=1)).isoformat(),
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _take(
    client: TestClient,
    household: dict[str, Any],
    regimen_id: str,
    when: datetime,
    sequence: int,
) -> Any:
    return client.post(
        "/api/v1/doses",
        headers=household["headers"],
        json={
            "regimen_id": regimen_id,
            # A PRN administration is deliberately client-created UUIDv4;
            # scheduled logical slots occupy the UUIDv5 identity space.
            "occurrence_id": f"33333333-3333-4333-8333-{sequence:012d}",
            "action": "taken",
            "occurred_at": when.isoformat(),
            "device_id": DEVICE,
            "device_sequence": sequence,
        },
    )


def test_prn_regimen_generates_no_scheduled_doses(
    client: TestClient, household: dict[str, Any], prn_regimen: dict[str, Any]
) -> None:
    """An as-needed medicine has no scheduled instant, so it must never appear
    as a missed dose."""

    assert client.get("/api/v1/schedule/today", headers=household["headers"]).json() == []


def test_prn_check_permits_a_first_dose(
    client: TestClient, household: dict[str, Any], prn_regimen: dict[str, Any]
) -> None:
    response = client.get(
        f"/api/v1/doses/prn-check/{prn_regimen['id']}", headers=household["headers"]
    )
    assert response.status_code == 200
    assert response.json()["permitted"] is True


def test_minimum_interval_blocks_a_dose_taken_too_soon(
    client: TestClient, household: dict[str, Any], prn_regimen: dict[str, Any]
) -> None:
    now = datetime.now(UTC)
    first = _take(client, household, prn_regimen["id"], now - timedelta(hours=1), 1)
    assert first.status_code == 201

    too_soon = _take(client, household, prn_regimen["id"], now, 2)
    assert too_soon.status_code == 409
    assert "minimum_interval" in too_soon.json()["detail"]


def test_prn_dose_rejects_a_materially_future_device_timestamp(
    client: TestClient,
    household: dict[str, Any],
    prn_regimen: dict[str, Any],
) -> None:
    response = _take(
        client,
        household,
        prn_regimen["id"],
        datetime.now(UTC) + timedelta(minutes=10),
        1,
    )
    assert response.status_code == 422
    assert "cannot be materially in the future" in response.text


def test_rolling_limit_blocks_the_third_dose_in_a_day(
    client: TestClient, household: dict[str, Any], prn_regimen: dict[str, Any]
) -> None:
    now = datetime.now(UTC)
    first = _take(client, household, prn_regimen["id"], now - timedelta(hours=20), 1)
    assert first.status_code == 201
    first = _take(client, household, prn_regimen["id"], now - timedelta(hours=10), 2)
    assert first.status_code == 201

    third = _take(client, household, prn_regimen["id"], now, 3)
    assert third.status_code == 409
    assert "rolling_limit" in third.json()["detail"]


def test_limit_clears_once_the_window_moves_on(
    client: TestClient, household: dict[str, Any], prn_regimen: dict[str, Any]
) -> None:
    now = datetime.now(UTC)
    _take(client, household, prn_regimen["id"], now - timedelta(hours=40), 1)
    _take(client, household, prn_regimen["id"], now - timedelta(hours=30), 2)

    # Both earlier doses have fallen outside the 24-hour window.
    assert _take(client, household, prn_regimen["id"], now, 3).status_code == 201


def test_skipping_a_prn_dose_is_not_limited(
    client: TestClient, household: dict[str, Any], prn_regimen: dict[str, Any]
) -> None:
    """Only confirmed doses count against a limit."""

    now = datetime.now(UTC)
    _take(client, household, prn_regimen["id"], now - timedelta(hours=20), 1)
    _take(client, household, prn_regimen["id"], now - timedelta(hours=10), 2)

    skipped = client.post(
        "/api/v1/doses",
        headers=household["headers"],
        json={
            "regimen_id": prn_regimen["id"],
            "occurrence_id": "44444444-4444-4444-8444-444444444444",
            "action": "skipped",
            "occurred_at": now.isoformat(),
            "device_id": DEVICE,
            "device_sequence": 9,
        },
    )
    assert skipped.status_code == 201


def test_prn_check_on_a_fixed_regimen_is_rejected(
    client: TestClient, household: dict[str, Any], fixed_regimen: dict[str, Any]
) -> None:
    response = client.get(
        f"/api/v1/doses/prn-check/{fixed_regimen['id']}", headers=household["headers"]
    )
    assert response.status_code == 422


def test_prn_check_after_regimen_end_is_rejected(
    client: TestClient,
    household: dict[str, Any],
) -> None:
    now = datetime.now(UTC)
    regimen = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {
                "kind": "prn",
                "max_doses": 2,
                "rolling_window_hours": "24",
            },
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "Asia/Kolkata",
            "start_at": (now - timedelta(days=2)).isoformat(),
            "end_at": (now - timedelta(days=1)).isoformat(),
        },
    )
    assert regimen.status_code == 201, regimen.text

    response = client.get(
        f"/api/v1/doses/prn-check/{regimen.json()['id']}",
        headers=household["headers"],
    )
    assert response.status_code == 422
    assert "outside the regimen effective period" in response.json()["detail"]
