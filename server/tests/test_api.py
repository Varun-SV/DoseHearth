from datetime import UTC, datetime
from uuid import UUID

from fastapi.testclient import TestClient

from dosehearth.api import app

client = TestClient(app)


def test_health_and_capability_boundary() -> None:
    health = client.get("/healthz")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    capabilities = client.get("/api/v1/system/capabilities")
    assert capabilities.status_code == 200
    body = capabilities.json()
    assert body["medical_capability"] == "administrative_only"
    assert body["cloud_ai"] is False
    assert body["push_relay_enabled_by_default"] is False


def test_schedule_preview_is_deterministic() -> None:
    payload = {
        "regimen_version_id": "ed81a7ec-bd13-4a71-a77d-3bc1b0063bde",
        "rule_id": "f35d1ad8-a474-44c2-95d7-954643f84228",
        "local_times": ["08:00", "20:00"],
        "home_timezone": "Asia/Kolkata",
        "window_start": "2026-08-01T00:00:00Z",
        "window_end": "2026-08-02T00:00:00Z",
    }
    first = client.post("/api/v1/schedules/preview", json=payload)
    second = client.post("/api/v1/schedules/preview", json=payload)

    assert first.status_code == 200
    assert first.json() == second.json()
    assert len(first.json()) == 2
    assert first.json()[0]["scheduled_at"] == "2026-08-01T02:30:00Z"
    UUID(first.json()[0]["occurrence_id"])


def test_inventory_forecast_handles_nested_packaging() -> None:
    payload = {
        "lots": [
            {
                "lot_id": "02fa2356-e95c-43fd-b38d-a3facaf4e7a1",
                "quantity": "1.2",
                "unit": "strip",
                "expires_on": "2026-08-20T00:00:00Z",
            }
        ],
        "conversions": [
            {"from_unit": "strip", "to_unit": "tablet", "multiplier": "10"}
        ],
        "projected_daily_use": "2",
        "unit": "tablet",
        "as_of": datetime(2026, 8, 1, tzinfo=UTC).isoformat(),
        "expiry_warning_days": 30,
    }
    response = client.post("/api/v1/inventory/forecast", json=payload)

    assert response.status_code == 200
    assert response.json()["usable_quantity"] == "12.0"
    assert response.json()["days_remaining"] == "6.0"
    assert response.json()["projected_runout_at"] == "2026-08-07T00:00:00Z"


def test_schedule_preview_rejects_unknown_timezone() -> None:
    response = client.post(
        "/api/v1/schedules/preview",
        json={
            "regimen_version_id": "ed81a7ec-bd13-4a71-a77d-3bc1b0063bde",
            "rule_id": "f35d1ad8-a474-44c2-95d7-954643f84228",
            "local_times": ["08:00"],
            "home_timezone": "Mars/Olympus_Mons",
            "window_start": "2026-08-01T00:00:00Z",
            "window_end": "2026-08-02T00:00:00Z",
        },
    )
    assert response.status_code == 422
    assert "unknown IANA timezone" in response.json()["detail"]
