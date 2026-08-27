"""Inventory unit validation and forecast classification."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient


def test_stock_entry_rejects_a_unit_without_a_conversion_path(
    client: TestClient,
    household: dict,
) -> None:
    response = client.post(
        "/api/v1/inventory/lots",
        headers=household["headers"],
        json={
            "medication_id": household["medication"]["id"],
            "quantity": "2",
            "canonical_unit": "crate",
        },
    )
    assert response.status_code == 422
    assert "cannot be converted" in response.json()["detail"]


def test_prn_forecast_is_explicitly_not_deterministic(
    client: TestClient,
    household: dict,
) -> None:
    regimen = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {
                "kind": "prn",
                "max_doses": 4,
                "rolling_window_hours": "24",
                "minimum_interval_hours": "4",
            },
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "Asia/Kolkata",
            "start_at": "2026-08-01T00:00:00Z",
        },
    )
    assert regimen.status_code == 201, regimen.text
    forecast = client.get(
        f"/api/v1/inventory/forecast/{household['medication']['id']}",
        headers=household["headers"],
    )
    assert forecast.status_code == 200, forecast.text
    assert forecast.json()["forecastability"] == "prn_not_deterministically_forecastable"
    assert forecast.json()["projected_daily_use"] == "0"


def test_forecast_excludes_a_prn_regimen_whose_end_at_has_already_passed(
    client: TestClient,
    household: dict,
) -> None:
    """A regimen's stored status stays "active" until someone explicitly
    stops it, even after its own end_at has passed. The PRN uncertainty
    that keeps a forecast from being deterministic must be judged from the
    regimen's effective window, not its lingering database status, or a
    finished PRN course blocks a deterministic forecast forever."""

    now = datetime.now(UTC)
    regimen = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {
                "kind": "prn",
                "max_doses": 4,
                "rolling_window_hours": "24",
                "minimum_interval_hours": "4",
            },
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "Asia/Kolkata",
            "start_at": (now - timedelta(days=10)).isoformat(),
            "end_at": (now - timedelta(days=1)).isoformat(),
        },
    )
    assert regimen.status_code == 201, regimen.text

    forecast = client.get(
        f"/api/v1/inventory/forecast/{household['medication']['id']}",
        headers=household["headers"],
    )
    assert forecast.status_code == 200, forecast.text
    assert forecast.json()["forecastability"] == "no_scheduled_consumption"
