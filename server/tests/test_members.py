"""Household membership, the password lifecycle, sessions, and the audit log."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from dosehearth import db
from dosehearth.models import Account, AuthSession, Membership

STRONG = "a-sufficiently-long-password"
ANOTHER = "another-sufficiently-long-one"


def _invite(
    client: TestClient,
    manager: dict[str, str],
    login_name: str = "amma",
    role: str = "member",
    **extra: object,
):
    body: dict[str, object] = {
        "login_name": login_name,
        "display_name": login_name.title(),
        "role": role,
        "initial_password": STRONG,
    }
    body.update(extra)
    return client.post("/api/v1/members", headers=manager, json=body)


def _sign_in(client: TestClient, login_name: str, password: str):
    return client.post(
        "/api/v1/auth/login", json={"login_name": login_name, "password": password}
    )


def _headers(response) -> dict[str, str]:
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


class TestInviting:
    def test_a_manager_can_add_a_member(self, client: TestClient, manager: dict[str, str]) -> None:
        response = _invite(client, manager)
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["role"] == "member"
        assert body["password_reset_required"] is True

    def test_the_new_member_can_sign_in(self, client: TestClient, manager: dict[str, str]) -> None:
        _invite(client, manager)
        assert _sign_in(client, "amma", STRONG).status_code == 200

    def test_the_login_response_itself_flags_a_handover_password(
        self, client: TestClient, manager: dict[str, str]
    ) -> None:
        """A client decides whether to show the dashboard or the forced
        change-password screen from this response alone, without a second
        round trip to /auth/me. If the flag is missing here, a handover
        password briefly reaches real endpoints before they 403."""

        _invite(client, manager)
        response = _sign_in(client, "amma", STRONG)
        assert response.status_code == 200
        assert response.json()["password_reset_required"] is True

    def test_setup_itself_reports_no_reset_is_required(
        self, client: TestClient
    ) -> None:
        response = client.post(
            "/api/v1/setup",
            json={
                "household_name": "Another House",
                "manager_login_name": "another-manager",
                "manager_display_name": "Manager",
                "manager_password": STRONG,
            },
        )
        assert response.status_code == 201
        assert response.json()["password_reset_required"] is False

    def test_a_duplicate_login_name_is_refused(
        self, client: TestClient, manager: dict[str, str]
    ) -> None:
        _invite(client, manager)
        assert _invite(client, manager).status_code == 409

    def test_a_non_manager_cannot_invite(self, client: TestClient, manager: dict[str, str]) -> None:
        _invite(client, manager)
        session = _sign_in(client, "amma", STRONG)
        member = _headers(session)
        client.post(
            "/api/v1/auth/password",
            headers=member,
            json={"current_password": STRONG, "new_password": ANOTHER},
        )
        member = _headers(_sign_in(client, "amma", ANOTHER))
        assert _invite(client, member, login_name="someone").status_code == 403

    def test_a_lapsed_expiry_is_refused(self, client: TestClient, manager: dict[str, str]) -> None:
        past = (datetime.now(UTC) - timedelta(days=1)).isoformat()
        assert _invite(client, manager, role="caregiver", expires_at=past).status_code == 422

    def test_a_naive_expiry_is_a_validation_error_not_a_crash(
        self, client: TestClient, manager: dict[str, str]
    ) -> None:
        """A timestamp with no offset would otherwise reach a comparison
        against an aware `now` and raise, turning bad input into a 500."""

        naive = (datetime.now(UTC) + timedelta(days=7)).replace(tzinfo=None).isoformat()
        response = _invite(client, manager, role="caregiver", expires_at=naive)
        assert response.status_code == 422

    def test_a_caregiver_grant_can_be_time_limited(
        self, client: TestClient, manager: dict[str, str]
    ) -> None:
        future = (datetime.now(UTC) + timedelta(days=7)).isoformat()
        response = _invite(client, manager, role="caregiver", expires_at=future)
        assert response.status_code == 201
        assert response.json()["expires_at"] is not None

    def test_members_are_listed(self, client: TestClient, manager: dict[str, str]) -> None:
        _invite(client, manager)
        listed = client.get("/api/v1/members", headers=manager).json()
        assert {item["login_name"] for item in listed} == {"manager", "amma"}


class TestHandoverPassword:
    """A password a manager chose is a handover secret, not a credential."""

    def test_it_cannot_reach_household_data(
        self, client: TestClient, manager: dict[str, str]
    ) -> None:
        _invite(client, manager)
        member = _headers(_sign_in(client, "amma", STRONG))

        blocked = client.get("/api/v1/profiles", headers=member)
        assert blocked.status_code == 403
        assert blocked.headers.get("X-DoseHearth-Password-Reset-Required") == "true"

    def test_the_holder_can_still_see_who_they_are(
        self, client: TestClient, manager: dict[str, str]
    ) -> None:
        _invite(client, manager)
        member = _headers(_sign_in(client, "amma", STRONG))
        me = client.get("/api/v1/auth/me", headers=member)
        assert me.status_code == 200
        assert me.json()["password_reset_required"] is True

    def test_replacing_it_restores_access(
        self, client: TestClient, manager: dict[str, str]
    ) -> None:
        _invite(client, manager)
        member = _headers(_sign_in(client, "amma", STRONG))

        changed = client.post(
            "/api/v1/auth/password",
            headers=member,
            json={"current_password": STRONG, "new_password": ANOTHER},
        )
        assert changed.status_code == 204
        assert client.get("/api/v1/profiles", headers=member).status_code == 200

    def test_the_old_password_stops_working(
        self, client: TestClient, manager: dict[str, str]
    ) -> None:
        _invite(client, manager)
        member = _headers(_sign_in(client, "amma", STRONG))
        client.post(
            "/api/v1/auth/password",
            headers=member,
            json={"current_password": STRONG, "new_password": ANOTHER},
        )
        assert _sign_in(client, "amma", STRONG).status_code == 401
        assert _sign_in(client, "amma", ANOTHER).status_code == 200


class TestPasswordChange:
    def test_the_current_password_must_be_correct(
        self, client: TestClient, manager: dict[str, str]
    ) -> None:
        response = client.post(
            "/api/v1/auth/password",
            headers=manager,
            json={"current_password": "not-it-at-all", "new_password": ANOTHER},
        )
        assert response.status_code == 403

    def test_the_new_password_must_differ(
        self, client: TestClient, manager: dict[str, str], manager_password: str
    ) -> None:
        response = client.post(
            "/api/v1/auth/password",
            headers=manager,
            json={"current_password": manager_password, "new_password": manager_password},
        )
        assert response.status_code == 422

    def test_a_short_password_is_refused(
        self, client: TestClient, manager: dict[str, str], manager_password: str
    ) -> None:
        response = client.post(
            "/api/v1/auth/password",
            headers=manager,
            json={"current_password": manager_password, "new_password": "short"},
        )
        assert response.status_code == 422

    def test_repeated_wrong_current_passwords_are_throttled(
        self, client: TestClient, manager: dict[str, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A stolen token would otherwise get unlimited scrypt-backed guesses
        at the real password, same threat model as sign-in."""

        monkeypatch.setenv("DOSEHEARTH_LOGIN_MAX_ATTEMPTS", "3")
        for _ in range(3):
            client.post(
                "/api/v1/auth/password",
                headers=manager,
                json={"current_password": "not-it-at-all", "new_password": ANOTHER},
            )
        response = client.post(
            "/api/v1/auth/password",
            headers=manager,
            json={"current_password": "not-it-at-all", "new_password": ANOTHER},
        )
        assert response.status_code == 429

    def test_changing_it_ends_other_sessions(
        self, client: TestClient, manager: dict[str, str], manager_password: str
    ) -> None:
        """A token taken earlier must not outlive the password it came from."""

        other = _headers(_sign_in(client, "manager", manager_password))
        assert client.get("/api/v1/auth/me", headers=other).status_code == 200

        client.post(
            "/api/v1/auth/password",
            headers=manager,
            json={"current_password": manager_password, "new_password": ANOTHER},
        )
        assert client.get("/api/v1/auth/me", headers=other).status_code == 401
        # The session that made the change keeps working.
        assert client.get("/api/v1/auth/me", headers=manager).status_code == 200


class TestManagerRecovery:
    def test_a_manager_can_reset_a_locked_out_member(
        self, client: TestClient, manager: dict[str, str]
    ) -> None:
        account_id = _invite(client, manager).json()["account_id"]
        member = _headers(_sign_in(client, "amma", STRONG))
        client.post(
            "/api/v1/auth/password",
            headers=member,
            json={"current_password": STRONG, "new_password": ANOTHER},
        )

        reset = client.post(
            f"/api/v1/members/{account_id}/reset-password",
            headers=manager,
            json={"new_password": "a-brand-new-temporary-one"},
        )
        assert reset.status_code == 200
        assert reset.json()["password_reset_required"] is True

        # The reset password signs in but reaches nothing until replaced.
        recovered = _headers(_sign_in(client, "amma", "a-brand-new-temporary-one"))
        assert client.get("/api/v1/profiles", headers=recovered).status_code == 403

    def test_a_reset_ends_the_member_existing_sessions(
        self, client: TestClient, manager: dict[str, str]
    ) -> None:
        account_id = _invite(client, manager).json()["account_id"]
        member = _headers(_sign_in(client, "amma", STRONG))
        client.post(
            f"/api/v1/members/{account_id}/reset-password",
            headers=manager,
            json={"new_password": "a-brand-new-temporary-one"},
        )
        assert client.get("/api/v1/auth/me", headers=member).status_code == 401

    def test_a_reset_unblocks_a_member_who_hit_the_sign_in_limit(
        self, client: TestClient, manager: dict[str, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Otherwise the recovery path a manager exists for is itself blocked
        by the same limit it's meant to route around."""

        monkeypatch.setenv("DOSEHEARTH_LOGIN_MAX_ATTEMPTS", "3")
        account_id = _invite(client, manager).json()["account_id"]
        for _ in range(4):
            _sign_in(client, "amma", "definitely-wrong")
        assert _sign_in(client, "amma", STRONG).status_code == 429

        reset = client.post(
            f"/api/v1/members/{account_id}/reset-password",
            headers=manager,
            json={"new_password": "a-brand-new-temporary-one"},
        )
        assert reset.status_code == 200

        assert _sign_in(client, "amma", "a-brand-new-temporary-one").status_code == 200


class TestDisabling:
    def test_disabling_ends_access_immediately(
        self, client: TestClient, manager: dict[str, str]
    ) -> None:
        account_id = _invite(client, manager).json()["account_id"]
        member = _headers(_sign_in(client, "amma", STRONG))

        assert client.post(
            f"/api/v1/members/{account_id}/disable", headers=manager
        ).status_code == 200
        assert client.get("/api/v1/auth/me", headers=member).status_code == 401
        assert _sign_in(client, "amma", STRONG).status_code == 401

    def test_a_disabled_member_can_be_restored(
        self, client: TestClient, manager: dict[str, str]
    ) -> None:
        account_id = _invite(client, manager).json()["account_id"]
        client.post(f"/api/v1/members/{account_id}/disable", headers=manager)
        assert client.post(
            f"/api/v1/members/{account_id}/enable", headers=manager
        ).status_code == 200
        assert _sign_in(client, "amma", STRONG).status_code == 200

    def test_the_only_manager_cannot_disable_themselves(
        self, client: TestClient, manager: dict[str, str]
    ) -> None:
        """Otherwise a household can be locked out of its own records for good."""

        with db.session_scope() as session:
            account_id = session.scalars(select(Account.id)).one()

        response = client.post(f"/api/v1/members/{account_id}/disable", headers=manager)
        assert response.status_code == 409
        assert "only active manager" in response.json()["detail"]

    def test_a_manager_can_step_down_once_another_exists(
        self, client: TestClient, manager: dict[str, str]
    ) -> None:
        _invite(client, manager, login_name="deputy", role="manager")
        with db.session_scope() as session:
            first = session.scalars(
                select(Account.id).where(Account.login_name == "manager")
            ).one()

        assert client.post(f"/api/v1/members/{first}/disable", headers=manager).status_code == 200

    def test_an_expired_manager_grant_does_not_count_as_a_second_manager(
        self, client: TestClient, manager: dict[str, str]
    ) -> None:
        """An expired manager cannot sign in, same as a disabled one — so the
        household must not be left believing it still has two."""

        deputy_id = UUID(
            _invite(client, manager, login_name="deputy", role="manager").json()["account_id"]
        )
        with db.session_scope() as session:
            session.execute(
                Membership.__table__.update()
                .where(Membership.account_id == deputy_id)
                .values(expires_at=datetime.now(UTC) - timedelta(days=1))
            )
            first = session.scalars(
                select(Account.id).where(Account.login_name == "manager")
            ).one()

        response = client.post(f"/api/v1/members/{first}/disable", headers=manager)
        assert response.status_code == 409
        assert "only active manager" in response.json()["detail"]

    def test_a_temporary_manager_grant_cannot_replace_the_permanent_one(
        self, client: TestClient, manager: dict[str, str]
    ) -> None:
        """A manager whose access lapses on its own is not a safety net: the
        permanent manager stepping down on the strength of it would leave the
        household with zero managers the moment that grant expires."""

        future = (datetime.now(UTC) + timedelta(days=7)).isoformat()
        _invite(client, manager, login_name="deputy", role="manager", expires_at=future)
        with db.session_scope() as session:
            first = session.scalars(
                select(Account.id).where(Account.login_name == "manager")
            ).one()

        response = client.post(f"/api/v1/members/{first}/disable", headers=manager)
        assert response.status_code == 409
        assert "permanent access" in response.json()["detail"]

    def test_a_temporary_manager_can_still_step_down_themselves(
        self, client: TestClient, manager: dict[str, str]
    ) -> None:
        """The guard only protects the household's one permanent manager; a
        temporary manager isn't the account the safety net exists for."""

        future = (datetime.now(UTC) + timedelta(days=7)).isoformat()
        deputy_id = _invite(
            client, manager, login_name="deputy", role="manager", expires_at=future
        ).json()["account_id"]

        response = client.post(f"/api/v1/members/{deputy_id}/disable", headers=manager)
        assert response.status_code == 200

    def test_an_already_expired_manager_can_be_disabled(
        self, client: TestClient, manager: dict[str, str]
    ) -> None:
        """The guard exists to protect reachable manager access. A manager
        whose own grant already lapsed isn't reachable either way, so
        disabling them — ordinary cleanup — must not be refused as though it
        were removing the household's last manager."""

        future = (datetime.now(UTC) + timedelta(days=7)).isoformat()
        deputy_id = UUID(
            _invite(
                client, manager, login_name="deputy", role="manager", expires_at=future
            ).json()["account_id"]
        )
        with db.session_scope() as session:
            session.execute(
                Membership.__table__.update()
                .where(Membership.account_id == deputy_id)
                .values(expires_at=datetime.now(UTC) - timedelta(days=1))
            )

        response = client.post(f"/api/v1/members/{deputy_id}/disable", headers=manager)
        assert response.status_code == 200


class TestSessions:
    def test_sessions_are_listed_with_the_current_one_marked(
        self, client: TestClient, manager: dict[str, str], manager_password: str
    ) -> None:
        client.post(
            "/api/v1/auth/login",
            json={
                "login_name": "manager",
                "password": manager_password,
                "client_label": "Kitchen tablet",
            },
        )
        listed = client.get("/api/v1/auth/sessions", headers=manager).json()
        assert len(listed) == 2
        assert sum(1 for item in listed if item["current"]) == 1
        assert "Kitchen tablet" in {item["client_label"] for item in listed}

    def test_revoking_others_leaves_only_this_one(
        self, client: TestClient, manager: dict[str, str], manager_password: str
    ) -> None:
        other = _headers(_sign_in(client, "manager", manager_password))
        result = client.post("/api/v1/auth/sessions/revoke-others", headers=manager)
        assert result.json()["revoked"] == 1
        assert client.get("/api/v1/auth/me", headers=other).status_code == 401
        assert client.get("/api/v1/auth/me", headers=manager).status_code == 200

    def test_revoking_others_does_not_count_already_expired_sessions(
        self, client: TestClient, manager: dict[str, str]
    ) -> None:
        """An expired session is not a signed-in device; it should not be
        counted, revoked, or reported alongside the ones that actually are."""

        with db.session_scope() as session:
            manager_account = session.scalars(
                select(Account.id).where(Account.login_name == "manager")
            ).one()
            session.add(
                AuthSession(
                    account_id=manager_account,
                    household_id=session.scalars(select(Membership.household_id)).one(),
                    token_hash="a" * 64,
                    expires_at=datetime.now(UTC) - timedelta(days=1),
                )
            )

        result = client.post("/api/v1/auth/sessions/revoke-others", headers=manager)
        assert result.json()["revoked"] == 0

    def test_a_specific_session_can_be_revoked(
        self, client: TestClient, manager: dict[str, str], manager_password: str
    ) -> None:
        other = _headers(_sign_in(client, "manager", manager_password))
        listed = client.get("/api/v1/auth/sessions", headers=manager).json()
        target = next(item["id"] for item in listed if not item["current"])

        assert client.delete(
            f"/api/v1/auth/sessions/{target}", headers=manager
        ).status_code == 204
        assert client.get("/api/v1/auth/me", headers=other).status_code == 401

    def test_one_member_cannot_revoke_another_session(
        self, client: TestClient, manager: dict[str, str]
    ) -> None:
        _invite(client, manager)
        member = _headers(_sign_in(client, "amma", STRONG))
        client.post(
            "/api/v1/auth/password",
            headers=member,
            json={"current_password": STRONG, "new_password": ANOTHER},
        )
        member = _headers(_sign_in(client, "amma", ANOTHER))

        with db.session_scope() as session:
            manager_account = session.scalars(
                select(Account.id).where(Account.login_name == "manager")
            ).one()
            manager_session = session.scalars(
                select(AuthSession.id).where(AuthSession.account_id == manager_account)
            ).first()

        assert client.delete(
            f"/api/v1/auth/sessions/{manager_session}", headers=member
        ).status_code == 404


class TestAuditLog:
    def test_security_events_are_readable_by_a_manager(
        self, client: TestClient, manager: dict[str, str]
    ) -> None:
        _invite(client, manager)
        events = client.get(
            "/api/v1/audit", headers=manager, params={"security_only": True}
        ).json()
        types = {item["event_type"] for item in events}
        assert "member.created" in types
        assert "household.created" in types
        assert all(item["security_mandatory"] for item in events)

    def test_a_non_manager_cannot_read_the_audit_log(
        self, client: TestClient, manager: dict[str, str]
    ) -> None:
        _invite(client, manager)
        member = _headers(_sign_in(client, "amma", STRONG))
        client.post(
            "/api/v1/auth/password",
            headers=member,
            json={"current_password": STRONG, "new_password": ANOTHER},
        )
        member = _headers(_sign_in(client, "amma", ANOTHER))
        assert client.get("/api/v1/audit", headers=member).status_code == 403

    def test_the_audit_log_paginates(self, client: TestClient, manager: dict[str, str]) -> None:
        first = client.get("/api/v1/audit", headers=manager, params={"limit": 1}).json()
        second = client.get(
            "/api/v1/audit", headers=manager, params={"limit": 1, "offset": 1}
        ).json()
        assert len(first) == 1
        if second:
            assert first[0]["id"] != second[0]["id"]


def test_a_lapsed_membership_is_reported_as_such(
    client: TestClient, manager: dict[str, str]
) -> None:
    """Set up creates the manager's membership; lapse it and access ends."""

    with db.session_scope() as session:
        membership = session.scalars(select(Membership)).one()
        membership.expires_at = datetime.now(UTC) - timedelta(seconds=1)

    assert client.get("/api/v1/auth/me", headers=manager).status_code == 403
