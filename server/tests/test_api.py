"""System endpoints and the schedule preview."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from dosehearth.api import _notification_worker_interval_seconds


def test_reminder_worker_interval_rejects_invalid_configuration(monkeypatch) -> None:
    monkeypatch.setenv("DOSEHEARTH_REMINDER_WORKER_SECONDS", "soon")

    with pytest.raises(RuntimeError, match="must be an integer"):
        _notification_worker_interval_seconds()


def test_reminder_worker_interval_keeps_a_safe_minimum(monkeypatch) -> None:
    monkeypatch.setenv("DOSEHEARTH_REMINDER_WORKER_SECONDS", "2")

    assert _notification_worker_interval_seconds() == 10


def test_health_and_capability_boundary(client: TestClient) -> None:
    health = client.get("/healthz")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    capabilities = client.get("/api/v1/system/capabilities")
    assert capabilities.status_code == 200
    body = capabilities.json()
    assert body["medical_capability"] == "administrative_only"
    assert body["cloud_ai"] is False
    assert body["push_relay_enabled_by_default"] is False
    assert "encrypted_documents_and_local_ocr_review" in body["implemented"]
    assert "mobile_document_capture_and_on_device_ocr" in body["implemented"]
    assert "encrypted_verified_backup_and_pre_upgrade_snapshot" in body["implemented"]
    assert "postgresql_disposable_restore_verification" in body["implemented"]
    assert "review_gated_fhir_r4_r5_exchange" in body["implemented"]
    assert "multi_household_operator_tenant_provisioning" in body["implemented"]
    # Engineering capabilities remain distinct from release qualification and
    # from integrations that have no executable adapter yet.
    assert "production_mobile_signing_and_real_device_qualification" in body["not_implemented"]
    assert "healthkit_and_health_connect" in body["not_implemented"]


def test_setup_status_flips_once_configured(client: TestClient) -> None:
    assert client.get("/api/v1/setup/status").json() == {
        "configured": False,
        "deployment_mode": "single_household",
    }
    client.post(
        "/api/v1/setup",
        json={
            "household_name": "House",
            "manager_login_name": "manager",
            "manager_display_name": "Manager",
            "manager_password": "correct-horse-battery",
        },
    )
    assert client.get("/api/v1/setup/status").json() == {
        "configured": True,
        "deployment_mode": "single_household",
    }


def test_schedule_preview_is_deterministic(client: TestClient, manager: dict[str, str]) -> None:
    payload: dict[str, Any] = {
        "schedule_rule": {"kind": "fixed", "local_times": ["08:00", "20:00"]},
        "home_timezone": "Asia/Kolkata",
        "window_start": "2026-08-01T00:00:00Z",
        "window_end": "2026-08-02T00:00:00Z",
    }
    first = client.post("/api/v1/schedule/preview", headers=manager, json=payload)
    second = client.post("/api/v1/schedule/preview", headers=manager, json=payload)

    assert first.status_code == 200
    assert first.json() == second.json()
    assert len(first.json()) == 2
    assert first.json()[0]["scheduled_at"] == "2026-08-01T02:30:00Z"
    UUID(first.json()[0]["occurrence_id"])


def test_schedule_preview_rejects_unknown_timezone(
    client: TestClient, manager: dict[str, str]
) -> None:
    response = client.post(
        "/api/v1/schedule/preview",
        headers=manager,
        json={
            "schedule_rule": {"kind": "fixed", "local_times": ["08:00"]},
            "home_timezone": "Mars/Olympus_Mons",
            "window_start": "2026-08-01T00:00:00Z",
            "window_end": "2026-08-02T00:00:00Z",
        },
    )
    assert response.status_code == 422
    assert "unknown IANA timezone" in response.json()["detail"]


def test_schedule_preview_of_prn_rule_has_no_occurrences(
    client: TestClient, manager: dict[str, str]
) -> None:
    response = client.post(
        "/api/v1/schedule/preview",
        headers=manager,
        json={
            "schedule_rule": {
                "kind": "prn",
                "max_doses": 4,
                "rolling_window_hours": "24",
            },
            "home_timezone": "Asia/Kolkata",
            "window_start": "2026-08-01T00:00:00Z",
            "window_end": "2026-08-08T00:00:00Z",
        },
    )
    assert response.status_code == 200
    assert response.json() == []


def test_schedule_preview_rejects_an_excessive_window(
    client: TestClient, manager: dict[str, str]
) -> None:
    response = client.post(
        "/api/v1/schedule/preview",
        headers=manager,
        json={
            "schedule_rule": {"kind": "fixed", "local_times": ["08:00"]},
            "home_timezone": "UTC",
            "window_start": "2026-01-01T00:00:00Z",
            "window_end": "2027-01-01T00:00:00Z",
        },
    )
    assert response.status_code == 422
