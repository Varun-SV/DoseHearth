from fastapi.testclient import TestClient

STRONG = "a-sufficiently-long-password"


def test_manager_can_clear_a_members_self_profile_link(
    client: TestClient, manager: dict[str, str]
) -> None:
    profile = client.post(
        "/api/v1/profiles",
        headers=manager,
        json={"display_name": "Alex", "profile_type": "adult", "timezone": "UTC"},
    ).json()
    account = client.post(
        "/api/v1/members",
        headers=manager,
        json={
            "login_name": "alex",
            "display_name": "Alex",
            "role": "member",
            "initial_password": STRONG,
        },
    ).json()
    linked = client.post(
        f"/api/v1/members/{account['account_id']}/profile-link",
        headers=manager,
        json={"profile_id": profile["id"]},
    )
    assert linked.status_code == 200, linked.text
    assert linked.json()["self_profile_id"] == profile["id"]

    cleared = client.delete(
        f"/api/v1/members/{account['account_id']}/profile-link", headers=manager
    )
    assert cleared.status_code == 204, cleared.text

    access = client.get("/api/v1/profile-access", headers=manager).json()
    alex = next(item for item in access if item["account_id"] == account["account_id"])
    assert alex["self_profile_id"] is None
