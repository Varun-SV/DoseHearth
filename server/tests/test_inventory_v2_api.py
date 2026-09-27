"""Inventory unit validation and forecast classification."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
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


def test_forecast_rate_excludes_idle_time_before_a_late_starting_regimen(
    client: TestClient,
    household: dict,
) -> None:
    """A regimen that only starts partway through the 90-day forecast
    horizon must not have its steady-state daily rate diluted by the idle
    days before it begins."""

    now = datetime.now(UTC)
    start_at = now + timedelta(days=80)
    regimen = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {
                "kind": "interval",
                "anchor_utc": start_at.isoformat(),
                "every_hours": "24",
            },
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "Asia/Kolkata",
            "timezone_behavior": "elapsed",
            "start_at": start_at.isoformat(),
        },
    )
    assert regimen.status_code == 201, regimen.text

    forecast = client.get(
        f"/api/v1/inventory/forecast/{household['medication']['id']}",
        headers=household["headers"],
    )
    assert forecast.status_code == 200, forecast.text
    # A daily dose that has only been running for the last ~10 days of the
    # 90-day horizon must project at close to its own steady-state rate of
    # 1/day, not diluted down toward 10/90 (~0.11/day) by the ~80 idle days
    # before the regimen started.
    rate = Decimal(forecast.json()["projected_daily_use"])
    assert rate > Decimal("0.5"), rate


def test_forecast_ignores_an_occurrence_already_resolved_ahead_of_its_slot(
    client: TestClient,
    household: dict,
) -> None:
    """The dashboard lets a household resolve an occurrence before its
    scheduled instant, so a forecast window starting at "now" can still
    contain occurrences that are already decided. Projecting a taken dose
    counts it twice -- the stock this forecast starts from already reflects
    it -- and projecting a skipped dose subtracts stock nothing consumed. In
    both cases the runout comes out earlier than the truth."""

    now = datetime.now(UTC)
    regimen = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {"kind": "fixed", "local_times": ["08:00", "20:00"]},
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "Asia/Kolkata",
            "start_at": (now - timedelta(days=1)).isoformat(),
        },
    )
    assert regimen.status_code == 201, regimen.text
    regimen_id = regimen.json()["id"]

    window_end = now + timedelta(days=2)
    schedule = client.get(
        "/api/v1/schedule",
        headers=household["headers"],
        params={
            "window_start": now.isoformat(),
            "window_end": window_end.isoformat(),
        },
    )
    assert schedule.status_code == 200, schedule.text
    upcoming = [
        item for item in schedule.json() if item["regimen_id"] == regimen_id
    ]
    assert upcoming, schedule.text
    target = upcoming[0]

    baseline = client.get(
        f"/api/v1/inventory/forecast/{household['medication']['id']}",
        headers=household["headers"],
    )
    assert baseline.status_code == 200, baseline.text

    # Resolve the next occurrence early as "skipped": it consumes nothing,
    # so it must simply drop out of the projected consumption timeline.
    skipped = client.post(
        "/api/v1/doses",
        headers=household["headers"],
        json={
            "regimen_id": regimen_id,
            "occurrence_id": target["occurrence_id"],
            "scheduled_at": target["scheduled_at"],
            "action": "skipped",
            "occurred_at": now.isoformat(),
            "device_id": "22222222-2222-4222-8222-222222222222",
            "device_sequence": 1,
        },
    )
    assert skipped.status_code in (200, 201), skipped.text

    after = client.get(
        f"/api/v1/inventory/forecast/{household['medication']['id']}",
        headers=household["headers"],
    )
    assert after.status_code == 200, after.text

    # A skipped dose consumes nothing, so dropping it from the projected
    # timeline must push the runout strictly later -- by one dose's worth of
    # supply. Before this fix both numbers came back byte-identical to the
    # baseline, because the skipped occurrence was still being subtracted.
    assert baseline.json()["projected_runout_at"] is not None, baseline.text
    assert after.json()["projected_runout_at"] is not None, after.text
    assert (
        after.json()["projected_runout_at"]
        > baseline.json()["projected_runout_at"]
    ), (baseline.text, after.text)


def test_forecast_bounds_expansion_for_a_distant_minute_schedule(
    client: TestClient,
    household: dict,
) -> None:
    now = datetime.now(UTC)
    variant_id = str(uuid4())
    regimen = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule": {
                "version": 2,
                "dose_variants": [{
                    "variant_id": variant_id,
                    "label": "Minute dose",
                    "prescribed_quantity": "1",
                    "prescribed_unit": "tablet",
                    "inventory_quantity": "1",
                    "inventory_unit": "tablet",
                }],
                "rules": [{
                    "kind": "elapsed_interval",
                    "dose_variant_id": variant_id,
                    "anchor_utc": (now - timedelta(minutes=1)).isoformat(),
                    "every_minutes": "1",
                }],
            },
            "home_timezone": "UTC",
            "timezone_behavior": "elapsed",
            "start_at": (now - timedelta(days=1)).isoformat(),
            "end_at": (now + timedelta(days=3650)).isoformat(),
        },
    )
    assert regimen.status_code == 201, regimen.text

    forecast = client.get(
        f"/api/v1/inventory/forecast/{household['medication']['id']}",
        headers=household["headers"],
    )
    assert forecast.status_code == 409, forecast.text
    assert "too many occurrences to forecast safely" in forecast.json()["detail"]


@pytest.mark.parametrize("action", ["taken", "skipped"])
def test_forecast_does_not_consume_an_early_resolved_dose_again(
    client: TestClient, household: dict, action: str,
) -> None:
    now = datetime.now(UTC)
    start = now + timedelta(hours=1)
    medication = client.post(
        "/api/v1/medications", headers=household["headers"],
        json={"exact_wording": "Forecast regression", "canonical_unit": "tablet"},
    ).json()
    lot = client.post(
        "/api/v1/inventory/lots", headers=household["headers"],
        json={"medication_id": medication["id"], "quantity": "1", "canonical_unit": "tablet"},
    )
    assert lot.status_code == 201, lot.text
    regimen = client.post(
        "/api/v1/regimens", headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"], "medication_id": medication["id"],
            "schedule_rule": {"kind": "interval", "anchor_utc": start.isoformat(),
                              "every_hours": "24"},
            "dose_quantity": "1", "dose_unit": "tablet", "home_timezone": "UTC",
            "timezone_behavior": "elapsed", "start_at": start.isoformat(),
            "end_at": (start + timedelta(days=1, minutes=1)).isoformat(),
        },
    )
    assert regimen.status_code == 201, regimen.text
    schedule = client.get(
        "/api/v1/schedule", headers=household["headers"],
        params={"window_start": now.isoformat(),
                "window_end": (now + timedelta(days=2)).isoformat()},
    ).json()
    assert len(schedule) == 2
    target = schedule[0]
    resolved = client.post(
        "/api/v1/doses", headers=household["headers"],
        json={
            "regimen_id": regimen.json()["id"], "occurrence_id": target["occurrence_id"],
            "occurrence_kind": "scheduled", "scheduled_at": target["scheduled_at"],
            "expected_revision": 0, "action": action, "occurred_at": now.isoformat(),
            "device_id": str(uuid4()), "device_sequence": 1,
        },
    )
    assert resolved.status_code == 201, resolved.text
    forecast = client.get(
        f"/api/v1/inventory/forecast/{medication['id']}", headers=household["headers"],
    ).json()
    if action == "taken":
        assert forecast["projected_runout_at"] == schedule[1]["scheduled_at"]
    else:
        assert forecast["projected_runout_at"] is None


def test_forecast_tail_waits_for_a_regimen_beyond_the_horizon(
    client: TestClient,
    household: dict,
) -> None:
    now = datetime.now(UTC)
    start_at = now + timedelta(days=120)
    medication_response = client.post(
        "/api/v1/medications",
        headers=household["headers"],
        json={
            "exact_wording": "Future forecast regression",
            "canonical_unit": "tablet",
        },
    )
    assert medication_response.status_code == 201, medication_response.text
    medication = medication_response.json()

    lot = client.post(
        "/api/v1/inventory/lots",
        headers=household["headers"],
        json={
            "medication_id": medication["id"],
            "quantity": "2",
            "canonical_unit": "tablet",
        },
    )
    assert lot.status_code == 201, lot.text

    regimen = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": medication["id"],
            "schedule_rule": {
                "kind": "interval",
                "anchor_utc": start_at.isoformat(),
                "every_hours": "24",
            },
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "UTC",
            "timezone_behavior": "elapsed",
            "start_at": start_at.isoformat(),
        },
    )
    assert regimen.status_code == 201, regimen.text

    forecast_response = client.get(
        f"/api/v1/inventory/forecast/{medication['id']}",
        headers=household["headers"],
    )
    assert forecast_response.status_code == 200, forecast_response.text
    forecast = forecast_response.json()
    runout_at = datetime.fromisoformat(forecast["projected_runout_at"])

    assert runout_at >= start_at
    assert abs((runout_at - (start_at + timedelta(days=2))).total_seconds()) < 1
    assert forecast["forecastability"] == "deterministic_schedule"
