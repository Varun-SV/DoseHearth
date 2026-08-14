from __future__ import annotations

from fastapi.testclient import TestClient


def test_mobile_data_revision_changes_after_household_mutation(
    client: TestClient,
    manager: dict[str, str],
) -> None:
    before = client.get("/api/v1/mobile/data-revision", headers=manager)
    assert before.status_code == 200, before.text

    created = client.post(
        "/api/v1/profiles",
        headers=manager,
        json={
            "display_name": "Revision test profile",
            "profile_type": "adult",
            "timezone": "Asia/Kolkata",
        },
    )
    assert created.status_code == 201, created.text

    after = client.get("/api/v1/mobile/data-revision", headers=manager)
    assert after.status_code == 200, after.text
    assert after.json()["revision"] != before.json()["revision"]


def test_manager_revision_ignores_session_audit_activity(
    client: TestClient,
    manager: dict[str, str],
    manager_password: str,
) -> None:
    before = client.get("/api/v1/mobile/data-revision", headers=manager)
    assert before.status_code == 200, before.text

    login = client.post(
        "/api/v1/auth/login",
        json={
            "login_name": "manager",
            "password": manager_password,
            "client_label": "revision-regression-test",
        },
    )
    assert login.status_code == 200, login.text

    after = client.get("/api/v1/mobile/data-revision", headers=manager)
    assert after.status_code == 200, after.text
    assert after.json()["revision"] == before.json()["revision"]
