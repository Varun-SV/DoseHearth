"""Authentication, session handling, and role enforcement."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from dosehearth import db
from dosehearth.models import Account, AuthSession, Membership
from dosehearth.security import hash_password, hash_session_token, verify_password


def test_password_hash_round_trip() -> None:
    encoded = hash_password("a-sufficiently-long-password")
    assert encoded.startswith("scrypt$")
    assert "a-sufficiently-long-password" not in encoded
    assert verify_password("a-sufficiently-long-password", encoded)
    assert not verify_password("wrong", encoded)


def test_password_hashes_are_salted() -> None:
    assert hash_password("same-password-twice") != hash_password("same-password-twice")


def test_malformed_digest_fails_closed() -> None:
    assert not verify_password("anything", "not-a-digest")
    assert not verify_password("anything", "")


def test_setup_rejects_a_login_name_with_whitespace(client: TestClient) -> None:
    """login_name is stored verbatim and compared exactly (case- and
    whitespace-sensitive), so a padded name here could otherwise collide with
    an invited member's identically-spelled-but-trimmed one and share its
    sign-in throttle budget."""

    response = client.post(
        "/api/v1/setup",
        json={
            "household_name": "Test Household",
            "manager_login_name": "manager ",
            "manager_display_name": "Manager",
            "manager_password": "correct-horse-battery",
        },
    )
    assert response.status_code == 422


def test_setup_rejects_an_unknown_timezone(client: TestClient) -> None:
    """default_timezone is copied straight onto the household and the
    manager's own initial profile with no validation; an invalid value here
    previously made every later inventory forecast raise
    ZoneInfoNotFoundError and return 500, instead of failing setup itself."""

    response = client.post(
        "/api/v1/setup",
        json={
            "household_name": "Test Household",
            "default_timezone": "Not/A_Real_Timezone",
            "manager_login_name": "manager",
            "manager_display_name": "Manager",
            "manager_password": "correct-horse-battery",
        },
    )
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert any("IANA timezone" in item["msg"] for item in detail)
    assert client.get("/api/v1/setup/status").json()["configured"] is False


def test_setup_is_single_use(client: TestClient, manager: dict[str, str]) -> None:
    second = client.post(
        "/api/v1/setup",
        json={
            "household_name": "Intruder",
            "manager_login_name": "intruder",
            "manager_display_name": "Intruder",
            "manager_password": "another-long-password",
        },
    )
    assert second.status_code == 409


def test_login_and_logout(
    client: TestClient, manager: dict[str, str], manager_password: str
) -> None:
    response = client.post(
        "/api/v1/auth/login",
        json={"login_name": "manager", "password": manager_password},
    )
    assert response.status_code == 200
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}

    assert client.get("/api/v1/auth/me", headers=headers).status_code == 200
    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 204
    # The session is revoked, so the same token must stop working.
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401


def test_login_rejects_a_wrong_password(client: TestClient, manager: dict[str, str]) -> None:
    response = client.post(
        "/api/v1/auth/login", json={"login_name": "manager", "password": "not-the-password"}
    )
    assert response.status_code == 401


def test_login_rejects_an_unknown_account(
    client: TestClient, manager: dict[str, str], manager_password: str
) -> None:
    response = client.post(
        "/api/v1/auth/login", json={"login_name": "nobody", "password": manager_password}
    )
    assert response.status_code == 401


@pytest.mark.parametrize(
    "header",
    [None, "", "Basic abc", "Bearer", "Bearer   ", "not-a-scheme token"],
)
def test_malformed_authorization_is_rejected(
    client: TestClient, manager: dict[str, str], header: str | None
) -> None:
    headers = {} if header is None else {"Authorization": header}
    assert client.get("/api/v1/profiles", headers=headers).status_code == 401


def test_unknown_token_is_rejected(client: TestClient, manager: dict[str, str]) -> None:
    assert (
        client.get("/api/v1/profiles", headers={"Authorization": "Bearer made-up"}).status_code
        == 401
    )


def test_only_the_token_hash_is_stored(client: TestClient, manager: dict[str, str]) -> None:
    token = manager["Authorization"].removeprefix("Bearer ")
    with db.session_scope() as session:
        stored = list(session.scalars(select(AuthSession.token_hash)))
    assert stored, "expected a session row"
    assert token not in stored
    assert hash_session_token(token) in stored


def test_expired_session_is_rejected(client: TestClient, manager: dict[str, str]) -> None:
    with db.session_scope() as session:
        record = session.scalars(select(AuthSession)).one()
        record.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    assert client.get("/api/v1/auth/me", headers=manager).status_code == 401


def test_lapsed_caregiver_membership_loses_access(
    client: TestClient, manager: dict[str, str]
) -> None:
    """A time-limited grant must stop working when it lapses, not when the
    bearer token happens to expire."""

    with db.session_scope() as session:
        membership = session.scalars(select(Membership)).one()
        membership.expires_at = datetime.now(UTC) - timedelta(seconds=1)

    assert client.get("/api/v1/auth/me", headers=manager).status_code == 403


def test_disabled_account_loses_access(client: TestClient, manager: dict[str, str]) -> None:
    with db.session_scope() as session:
        account = session.scalars(select(Account)).one()
        account.disabled_at = datetime.now(UTC)

    assert client.get("/api/v1/auth/me", headers=manager).status_code == 401


def test_caregiver_cannot_change_regimens(client: TestClient, household: dict) -> None:
    """Caregivers log doses; they do not alter medication schedules."""

    with db.session_scope() as session:
        membership = session.scalars(select(Membership)).one()
        membership.role = "caregiver"

    response = client.post(
        "/api/v1/regimens",
        headers=household["headers"],
        json={
            "profile_id": household["profile"]["id"],
            "medication_id": household["medication"]["id"],
            "schedule_rule": {"kind": "fixed", "local_times": ["08:00"]},
            "dose_quantity": "1",
            "dose_unit": "tablet",
            "home_timezone": "UTC",
            "start_at": datetime.now(UTC).isoformat(),
        },
    )
    assert response.status_code == 403
    assert "manager" in response.json()["detail"]


def test_guest_cannot_log_doses(client: TestClient, fixed_regimen: dict, household: dict) -> None:
    with db.session_scope() as session:
        membership = session.scalars(select(Membership)).one()
        membership.role = "guest"

    response = client.post(
        "/api/v1/doses",
        headers=household["headers"],
        json={
            "regimen_id": fixed_regimen["id"],
            "occurrence_id": "0f9d4d1e-9d0a-4d1e-8d0a-4d1e9d0a4d1e",
            "action": "taken",
            "occurred_at": datetime.now(UTC).isoformat(),
            "device_id": "11111111-1111-1111-1111-111111111111",
            "device_sequence": 1,
        },
    )
    assert response.status_code == 403


def test_unknown_household_slug_pays_the_same_verification_cost_as_a_wrong_password(
    client: TestClient, manager: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """In multi-household mode, a valid slug with an unknown login or wrong
    password reaches authenticate()'s scrypt verification (real or against
    a dummy digest); an unknown slug must pay that same cost rather than
    returning immediately, or a caller can enumerate valid household slugs
    from response timing alone even though the error text never changes."""

    del manager
    monkeypatch.setenv("DOSEHEARTH_DEPLOYMENT_MODE", "multi_household")
    import dosehearth.routers.auth as auth_router

    verifications: list[str] = []
    real_verify_password = auth_router.verify_password

    def spy(password: str, encoded: str) -> bool:
        verifications.append(encoded)
        return real_verify_password(password, encoded)

    monkeypatch.setattr(auth_router, "verify_password", spy)

    response = client.post(
        "/api/v1/auth/login",
        json={
            "household_slug": "no-such-household",
            "login_name": "manager",
            "password": "irrelevant-password",
        },
    )
    assert response.status_code == 401
    assert verifications, "expected the unknown-slug path to run a password verification"


def test_unknown_household_slug_is_indistinguishable_from_a_wrong_password(
    client: TestClient, manager: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Equal timing is not enough. If the unknown-slug rejection differs from
    the wrong-password rejection in its body or its headers, a caller can
    enumerate every household slug on the installation by reading the
    response -- no timing measurement needed, which defeats the point of
    equalising the cost in the first place."""

    del manager
    monkeypatch.setenv("DOSEHEARTH_DEPLOYMENT_MODE", "multi_household")

    unknown_slug = client.post(
        "/api/v1/auth/login",
        json={
            "household_slug": "no-such-household",
            "login_name": "manager",
            "password": "irrelevant-password",
        },
    )
    known_slug_wrong_password = client.post(
        "/api/v1/auth/login",
        json={
            "household_slug": "test-household",
            "login_name": "manager",
            "password": "definitely-not-the-password",
        },
    )

    assert unknown_slug.status_code == known_slug_wrong_password.status_code == 401
    assert unknown_slug.json() == known_slug_wrong_password.json()
    assert unknown_slug.headers.get("WWW-Authenticate") == (
        known_slug_wrong_password.headers.get("WWW-Authenticate")
    )


def test_setup_is_disabled_in_multi_household_mode(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Before an operator provisions the first tenant, household_exists() is
    false, so without this check /setup is unauthenticated and open: any
    network caller could create a household and manager session themselves,
    bypassing the supervised `dosehearth-server tenant create` path."""

    monkeypatch.setenv("DOSEHEARTH_DEPLOYMENT_MODE", "multi_household")

    response = client.post(
        "/api/v1/setup",
        json={
            "household_name": "Squatter Household",
            "default_timezone": "UTC",
            "manager_login_name": "manager",
            "manager_display_name": "Manager",
            "manager_password": "correct-horse-battery",
        },
    )
    assert response.status_code == 403
