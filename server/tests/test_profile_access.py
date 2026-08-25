"""Profile-level privacy boundaries for household roles."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

STRONG = "a-sufficiently-long-password"
OWN = "another-sufficiently-long-one"


def _invite(client: TestClient, manager: dict[str, str], name: str, role: str):
    response = client.post(
        "/api/v1/members",
        headers=manager,
        json={
            "login_name": name,
            "display_name": name.title(),
            "role": role,
            "initial_password": STRONG,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _activate(client: TestClient, name: str) -> dict[str, str]:
    login = client.post("/api/v1/auth/login", json={"login_name": name, "password": STRONG})
    assert login.status_code == 200, login.text
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    changed = client.post(
        "/api/v1/auth/password",
        headers=headers,
        json={"current_password": STRONG, "new_password": OWN},
    )
    assert changed.status_code == 204, changed.text
    login = client.post("/api/v1/auth/login", json={"login_name": name, "password": OWN})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _profile(client: TestClient, manager: dict[str, str], name: str) -> dict:
    response = client.post(
        "/api/v1/profiles",
        headers=manager,
        json={"display_name": name, "profile_type": "adult", "timezone": "Asia/Kolkata"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _medication(client: TestClient, manager: dict[str, str], wording: str) -> dict:
    response = client.post(
        "/api/v1/medications",
        headers=manager,
        json={"exact_wording": wording, "canonical_unit": "tablet"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _regimen(client: TestClient, manager: dict[str, str], profile: dict, medication: dict) -> dict:
    response = client.post(
        "/api/v1/regimens",
        headers=manager,
        json={
            "profile_id": profile["id"],
            "medication_id": medication["id"],
            "schedule_rule": {"kind": "fixed", "local_times": ["08:00", "20:00"]},
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "Asia/Kolkata",
            "start_at": (datetime.now(UTC) - timedelta(days=1)).isoformat(),
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _lot(client: TestClient, manager: dict[str, str], medication: dict) -> dict:
    response = client.post(
        "/api/v1/inventory/lots",
        headers=manager,
        json={
            "medication_id": medication["id"],
            "quantity": "20",
            "canonical_unit": "tablet",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _two_people(client: TestClient, manager: dict[str, str]):
    amma = _profile(client, manager, "Amma")
    appa = _profile(client, manager, "Appa")
    amma_med = _medication(client, manager, "Amma medicine")
    appa_med = _medication(client, manager, "Appa medicine")
    amma_regimen = _regimen(client, manager, amma, amma_med)
    appa_regimen = _regimen(client, manager, appa, appa_med)
    amma_lot = _lot(client, manager, amma_med)
    appa_lot = _lot(client, manager, appa_med)
    return amma, appa, amma_med, appa_med, amma_regimen, appa_regimen, amma_lot, appa_lot


def test_unlinked_member_fails_closed(client: TestClient, manager: dict[str, str]) -> None:
    _two_people(client, manager)
    _invite(client, manager, "member", "member")
    member = _activate(client, "member")
    assert client.get("/api/v1/profiles", headers=member).json() == []
    assert client.get("/api/v1/regimens", headers=member).json() == []
    assert client.get("/api/v1/medications", headers=member).json() == []
    assert client.get("/api/v1/inventory/lots", headers=member).json() == []
    assert client.get("/api/v1/auth/me", headers=member).json()["profile_scope"] == {
        "mode": "none",
        "profile_ids": [],
        "capabilities": [],
    }


def test_member_sees_only_its_linked_profile(client: TestClient, manager: dict[str, str]) -> None:
    amma, appa, amma_med, appa_med, amma_regimen, _, amma_lot, _ = _two_people(client, manager)
    account = _invite(client, manager, "amma-user", "member")
    linked = client.post(
        f"/api/v1/members/{account['account_id']}/profile-link",
        headers=manager,
        json={"profile_id": amma["id"]},
    )
    assert linked.status_code == 200, linked.text
    member = _activate(client, "amma-user")

    profile_scope = client.get("/api/v1/auth/me", headers=member).json()["profile_scope"]
    assert profile_scope["mode"] == "self"
    assert profile_scope["profile_ids"] == [amma["id"]]
    assert profile_scope["capabilities"][0]["profile_id"] == amma["id"]
    assert "log_dose" in profile_scope["capabilities"][0]["actions"]
    assert "view_records" in profile_scope["capabilities"][0]["actions"]

    profiles = client.get("/api/v1/profiles", headers=member).json()
    assert [item["id"] for item in profiles] == [amma["id"]]
    assert (
        client.get(
            "/api/v1/schedule/today", headers=member, params={"profile_id": appa["id"]}
        ).status_code
        == 404
    )

    regimens = client.get("/api/v1/regimens", headers=member).json()
    assert {item["id"] for item in regimens} == {amma_regimen["id"]}
    medications = client.get("/api/v1/medications", headers=member).json()
    assert {item["id"] for item in medications} == {amma_med["id"]}
    lots = client.get("/api/v1/inventory/lots", headers=member).json()
    assert {item["id"] for item in lots} == {amma_lot["id"]}
    assert (
        client.get(f"/api/v1/inventory/forecast/{appa_med['id']}", headers=member).status_code
        == 404
    )


def test_profile_cannot_be_self_linked_to_two_accounts(
    client: TestClient, manager: dict[str, str]
) -> None:
    amma = _profile(client, manager, "Amma")
    first = _invite(client, manager, "first", "member")
    second = _invite(client, manager, "second", "member")
    assert (
        client.post(
            f"/api/v1/members/{first['account_id']}/profile-link",
            headers=manager,
            json={"profile_id": amma["id"]},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/members/{second['account_id']}/profile-link",
            headers=manager,
            json={"profile_id": amma["id"]},
        ).status_code
        == 409
    )


def test_caregiver_sees_only_explicit_grants(client: TestClient, manager: dict[str, str]) -> None:
    amma, appa, _, _, amma_regimen, appa_regimen, _, _ = _two_people(client, manager)
    account = _invite(client, manager, "care", "caregiver")
    granted = client.post(
        f"/api/v1/members/{account['account_id']}/profile-grants",
        headers=manager,
        json={"profile_id": amma["id"]},
    )
    assert granted.status_code == 200, granted.text
    caregiver = _activate(client, "care")
    profile_scope = client.get("/api/v1/auth/me", headers=caregiver).json()["profile_scope"]
    assert profile_scope["mode"] == "delegated"
    assert profile_scope["profile_ids"] == [amma["id"]]
    assert profile_scope["capabilities"][0]["profile_id"] == amma["id"]
    assert profile_scope["capabilities"][0]["actions"] == [
        "acknowledge_attention",
        "log_dose",
        "view_attention",
        "view_documents",
        "view_inventory",
        "view_schedule",
    ]
    assert {item["id"] for item in client.get("/api/v1/profiles", headers=caregiver).json()} == {
        amma["id"]
    }
    assert (
        client.get(f"/api/v1/doses/prn-check/{appa_regimen['id']}", headers=caregiver).status_code
        == 404
    )
    # The accessible regimen reaches the endpoint (it is fixed, so the result
    # is a domain validation error rather than an authorization 404).
    assert (
        client.get(f"/api/v1/doses/prn-check/{amma_regimen['id']}", headers=caregiver).status_code
        == 422
    )

    revoked = client.delete(
        f"/api/v1/members/{account['account_id']}/profile-grants/{amma['id']}",
        headers=manager,
    )
    assert revoked.status_code == 204, revoked.text
    assert client.get("/api/v1/auth/me", headers=caregiver).json()["profile_scope"] == {
        "mode": "none",
        "profile_ids": [],
        "capabilities": [],
    }


def test_explicit_empty_action_list_revokes_permissions_instead_of_defaulting(
    client: TestClient, manager: dict[str, str]
) -> None:
    """`actions: []` (or `record_categories: []`) means "remove all
    effective permissions while keeping the profile grant" -- distinct
    from omitting the field, which asks for the role's default
    permissions. Both must stay distinguishable: an explicit empty list
    must not silently fall back to the broad role defaults."""

    amma, _, _, _, _, _, _, _ = _two_people(client, manager)
    account = _invite(client, manager, "care", "caregiver")
    granted = client.post(
        f"/api/v1/members/{account['account_id']}/profile-grants",
        headers=manager,
        json={"profile_id": amma["id"]},
    )
    assert granted.status_code == 200, granted.text
    assert granted.json()["grants"][0]["actions"] != []

    narrowed = client.post(
        f"/api/v1/members/{account['account_id']}/profile-grants",
        headers=manager,
        json={"profile_id": amma["id"], "actions": [], "record_categories": []},
    )
    assert narrowed.status_code == 200, narrowed.text
    grant = narrowed.json()["grants"][0]
    assert grant["actions"] == []
    assert grant["record_categories"] == []

    caregiver = _activate(client, "care")
    profile_scope = client.get("/api/v1/auth/me", headers=caregiver).json()["profile_scope"]
    assert profile_scope["capabilities"][0]["actions"] == []


def test_guest_is_read_only_even_when_profile_is_granted(
    client: TestClient, manager: dict[str, str]
) -> None:
    amma, _, _, _, amma_regimen, _, _, _ = _two_people(client, manager)
    account = _invite(client, manager, "guest", "guest")
    assert (
        client.post(
            f"/api/v1/members/{account['account_id']}/profile-grants",
            headers=manager,
            json={"profile_id": amma["id"]},
        ).status_code
        == 200
    )
    guest = _activate(client, "guest")
    assert len(client.get("/api/v1/profiles", headers=guest).json()) == 1
    response = client.post(
        "/api/v1/doses",
        headers=guest,
        json={
            "regimen_id": amma_regimen["id"],
            "occurrence_id": "00000000-0000-0000-0000-000000000001",
            "action": "taken",
            "occurred_at": datetime.now(UTC).isoformat(),
            "device_id": "00000000-0000-0000-0000-000000000002",
            "device_sequence": 1,
        },
    )
    assert response.status_code == 403


def test_manager_can_review_all_profile_access_assignments(
    client: TestClient, manager: dict[str, str]
) -> None:
    amma = _profile(client, manager, "Amma")
    member = _invite(client, manager, "member", "member")
    client.post(
        f"/api/v1/members/{member['account_id']}/profile-link",
        headers=manager,
        json={"profile_id": amma["id"]},
    )
    rows = client.get("/api/v1/profile-access", headers=manager)
    assert rows.status_code == 200, rows.text
    by_account = {item["account_id"]: item for item in rows.json()}
    assert by_account[member["account_id"]]["self_profile_id"] == amma["id"]
    assert client.get("/api/v1/auth/me", headers=manager).json()["profile_scope"] == {
        "mode": "household",
        "profile_ids": [],
        "capabilities": [],
    }
