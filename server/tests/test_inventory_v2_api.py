"""Inventory unit validation and forecast classification."""

from __future__ import annotations

from fastapi.testclient import TestClient

from dosehearth import services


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


def test_forecast_lets_travel_local_regimens_load_their_persisted_travel_context(
    client: TestClient,
    household: dict,
    monkeypatch,
) -> None:
    """The daily-use projection used to pass an explicit travel_timezone for
    every travel_local regimen. occurrences_for_regimen only looks up the
    regimen's persisted TravelContext history when travel_timezone is None,
    so that override silently forecast a traveling profile's consumption
    against the home zone instead of the same schedule /schedule/today and
    everything else actually enforces.
    """

    regimen = client.post(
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
            "start_at": "2026-08-01T00:00:00Z",
        },
    )
    assert regimen.status_code == 201, regimen.text

    captured: list[str | None] = []
    original = services.occurrences_for_regimen

    def spy(*args, **kwargs):
        captured.append(kwargs.get("travel_timezone"))
        return original(*args, **kwargs)

    monkeypatch.setattr(services, "occurrences_for_regimen", spy)

    forecast = client.get(
        f"/api/v1/inventory/forecast/{household['medication']['id']}",
        headers=household["headers"],
    )
    assert forecast.status_code == 200, forecast.text
    assert captured, "expected occurrences_for_regimen to be called"
    assert all(value is None for value in captured), captured
