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


def test_mobile_data_revision_changes_after_a_routine_anchor_mutation(
    client: TestClient,
    manager: dict[str, str],
) -> None:
    """travel_context, routine_anchor, and routine_event mutations must be
    included in the mobile revision token, same as any other schedule-
    driving change -- otherwise a client can keep a stale /schedule/today
    snapshot cached across a routine or travel edit.
    """

    profile = client.post(
        "/api/v1/profiles",
        headers=manager,
        json={
            "display_name": "Revision anchor profile",
            "profile_type": "adult",
            "timezone": "Asia/Kolkata",
        },
    )
    assert profile.status_code == 201, profile.text

    before = client.get("/api/v1/mobile/data-revision", headers=manager)
    assert before.status_code == 200, before.text

    anchor = client.post(
        "/api/v1/routines/anchors",
        headers=manager,
        json={
            "profile_id": profile.json()["id"],
            "label": "Breakfast",
            "default_local_time": "08:00:00",
        },
    )
    assert anchor.status_code == 201, anchor.text

    after = client.get("/api/v1/mobile/data-revision", headers=manager)
    assert after.status_code == 200, after.text
    assert after.json()["revision"] != before.json()["revision"]


def test_scoped_caregiver_revision_changes_after_a_travel_context_mutation(
    client: TestClient,
    manager: dict[str, str],
) -> None:
    profile = client.post(
        "/api/v1/profiles",
        headers=manager,
        json={
            "display_name": "Scoped travel profile",
            "profile_type": "adult",
            "timezone": "Asia/Kolkata",
        },
    )
    assert profile.status_code == 201, profile.text
    profile_id = profile.json()["id"]

    account = client.post(
        "/api/v1/members",
        headers=manager,
        json={
            "login_name": "care-revision",
            "display_name": "Care Revision",
            "role": "caregiver",
            "initial_password": "a-sufficiently-long-password",
        },
    )
    assert account.status_code == 201, account.text
    granted = client.post(
        f"/api/v1/members/{account.json()['account_id']}/profile-grants",
        headers=manager,
        json={"profile_id": profile_id},
    )
    assert granted.status_code == 200, granted.text

    login = client.post(
        "/api/v1/auth/login",
        json={"login_name": "care-revision", "password": "a-sufficiently-long-password"},
    )
    assert login.status_code == 200, login.text
    caregiver = {"Authorization": f"Bearer {login.json()['access_token']}"}
    changed = client.post(
        "/api/v1/auth/password",
        headers=caregiver,
        json={
            "current_password": "a-sufficiently-long-password",
            "new_password": "another-sufficiently-long-one",
        },
    )
    assert changed.status_code == 204, changed.text
    login = client.post(
        "/api/v1/auth/login",
        json={"login_name": "care-revision", "password": "another-sufficiently-long-one"},
    )
    assert login.status_code == 200, login.text
    caregiver = {"Authorization": f"Bearer {login.json()['access_token']}"}

    before = client.get("/api/v1/mobile/data-revision", headers=caregiver)
    assert before.status_code == 200, before.text

    context = client.post(
        "/api/v1/travel-contexts",
        headers=manager,
        json={
            "profile_id": profile_id,
            "timezone": "Europe/London",
            "effective_from": "2026-08-01T00:00:00Z",
            "effective_until": "2026-08-10T00:00:00Z",
        },
    )
    assert context.status_code == 201, context.text

    after = client.get("/api/v1/mobile/data-revision", headers=caregiver)
    assert after.status_code == 200, after.text
    assert after.json()["revision"] != before.json()["revision"]


def test_scoped_caregiver_revision_changes_when_their_grant_is_narrowed(
    client: TestClient,
    manager: dict[str, str],
) -> None:
    """A manager narrowing a caregiver's capabilities (e.g. dropping
    view_inventory) must invalidate that caregiver's own revision token,
    even though their granted profile set is unchanged -- profile-grant
    changes are audited against "account", not a profile, so they are
    otherwise invisible to a scoped caller's revision query."""

    password = "a-sufficiently-long-password"
    profile = client.post(
        "/api/v1/profiles",
        headers=manager,
        json={"display_name": "Amma", "profile_type": "adult", "timezone": "Asia/Kolkata"},
    ).json()
    account = client.post(
        "/api/v1/members",
        headers=manager,
        json={
            "login_name": "care",
            "display_name": "Care",
            "role": "caregiver",
            "initial_password": password,
        },
    ).json()
    granted = client.post(
        f"/api/v1/members/{account['account_id']}/profile-grants",
        headers=manager,
        json={"profile_id": profile["id"]},
    )
    assert granted.status_code == 200, granted.text

    login = client.post(
        "/api/v1/auth/login", json={"login_name": "care", "password": password}
    )
    assert login.status_code == 200, login.text
    temp_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    new_password = "another-sufficiently-long-one"
    changed = client.post(
        "/api/v1/auth/password",
        headers=temp_headers,
        json={"current_password": password, "new_password": new_password},
    )
    assert changed.status_code == 204, changed.text
    login = client.post(
        "/api/v1/auth/login", json={"login_name": "care", "password": new_password}
    )
    assert login.status_code == 200, login.text
    caregiver = {"Authorization": f"Bearer {login.json()['access_token']}"}

    before = client.get("/api/v1/mobile/data-revision", headers=caregiver)
    assert before.status_code == 200, before.text

    narrowed = client.post(
        f"/api/v1/members/{account['account_id']}/profile-grants",
        headers=manager,
        json={"profile_id": profile["id"], "actions": ["view_schedule", "log_dose"]},
    )
    assert narrowed.status_code == 200, narrowed.text

    after = client.get("/api/v1/mobile/data-revision", headers=caregiver)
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
