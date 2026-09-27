from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from dosehearth import db
from dosehearth.models import TenantDirectory
from dosehearth.provisioning import ProvisioningError, provision_household


def test_operator_can_provision_and_select_an_isolated_second_household(
    client: TestClient,
    manager: dict[str, str],
    monkeypatch,
) -> None:
    del manager
    with db.get_session_factory()() as session, session.begin():
        created = provision_household(
            session,
            household_name="Second Home",
            slug="second-home",
            default_timezone="Europe/London",
            manager_login_name="manager",
            manager_display_name="Second Manager",
            manager_password="second-home-initial-password",
            require_password_change=True,
        )

    monkeypatch.setenv("DOSEHEARTH_DEPLOYMENT_MODE", "multi_household")
    missing_selection = client.post(
        "/api/v1/auth/login",
        json={"login_name": "manager", "password": "second-home-initial-password"},
    )
    assert missing_selection.status_code == 422

    signed_in = client.post(
        "/api/v1/auth/login",
        json={
            "household_slug": "second-home",
            "login_name": "manager",
            "password": "second-home-initial-password",
        },
    )
    assert signed_in.status_code == 200, signed_in.text
    assert signed_in.json()["household_id"] == str(created.household_id)
    assert signed_in.json()["household_slug"] == "second-home"
    assert signed_in.json()["display_name"] == "Second Manager"
    assert signed_in.json()["password_reset_required"] is True

    headers = {"Authorization": f"Bearer {signed_in.json()['access_token']}"}
    changed = client.post(
        "/api/v1/auth/password",
        headers=headers,
        json={
            "current_password": "second-home-initial-password",
            "new_password": "second-home-private-password",
        },
    )
    assert changed.status_code == 204, changed.text
    signed_in = client.post(
        "/api/v1/auth/login",
        json={
            "household_slug": "second-home",
            "login_name": "manager",
            "password": "second-home-private-password",
        },
    )
    assert signed_in.status_code == 200, signed_in.text
    headers = {"Authorization": f"Bearer {signed_in.json()['access_token']}"}
    profiles = client.get("/api/v1/profiles", headers=headers)
    assert profiles.status_code == 200, profiles.text
    assert [item["display_name"] for item in profiles.json()] == ["Second Manager"]


def test_tenant_provisioning_duplicate_slug_rolls_back_cleanly(
    client: TestClient,
    manager: dict[str, str],
) -> None:
    del client, manager
    factory = db.get_session_factory()
    with factory() as session:
        before = session.scalar(select(func.count()).select_from(TenantDirectory))

    with (
        pytest.raises(ProvisioningError, match="already used"),
        factory() as session,
        session.begin(),
    ):
        provision_household(
            session,
            household_name="Duplicate",
            slug="test-household",
            default_timezone="UTC",
            manager_login_name="other-manager",
            manager_display_name="Other Manager",
            manager_password="other-manager-password",
            require_password_change=True,
        )

    with factory() as session:
        after = session.scalar(select(func.count()).select_from(TenantDirectory))
    assert after == before


def test_setup_rejects_unknown_timezone(client: TestClient) -> None:
    response = client.post(
        "/api/v1/setup",
        json={
            "household_name": "Home",
            "default_timezone": "Moon/Sea_of_Tranquility",
            "manager_login_name": "manager",
            "manager_display_name": "Manager",
            "manager_password": "correct-horse-battery",
        },
    )
    assert response.status_code == 422
