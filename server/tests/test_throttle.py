"""Sign-in throttling.

scrypt makes each guess expensive; it does not make an unlimited run of them
impossible. These cover the limits that do.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from dosehearth import db, throttle
from dosehearth.models import LoginAttempt


@pytest.fixture(autouse=True)
def small_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    """Three attempts rather than ten, so the suite is not spending its time
    computing scrypt digests it does not need."""

    monkeypatch.setenv("DOSEHEARTH_LOGIN_MAX_ATTEMPTS", "3")
    monkeypatch.setenv("DOSEHEARTH_LOGIN_MAX_ATTEMPTS_PER_IP", "5")
    monkeypatch.setenv("DOSEHEARTH_LOGIN_WINDOW_MINUTES", "15")


def _attempt(client: TestClient, password: str, login_name: str = "manager"):
    return client.post(
        "/api/v1/auth/login", json={"login_name": login_name, "password": password}
    )


def test_repeated_failures_are_eventually_refused(
    client: TestClient, manager: dict[str, str]
) -> None:
    for _ in range(3):
        assert _attempt(client, "wrong-password-here").status_code == 401

    blocked = _attempt(client, "wrong-password-here")
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers


def test_the_lockout_covers_the_correct_password_too(
    client: TestClient, manager: dict[str, str], manager_password: str
) -> None:
    """Otherwise an attacker who guesses right on the last try still wins."""

    for _ in range(3):
        _attempt(client, "wrong-password-here")

    assert _attempt(client, manager_password).status_code == 429


def test_a_successful_sign_in_clears_the_count(
    client: TestClient, manager: dict[str, str], manager_password: str
) -> None:
    """Someone who mistypes twice and then succeeds should not stay near the
    limit for the rest of the window."""

    _attempt(client, "wrong-password-here")
    _attempt(client, "wrong-password-here")
    assert _attempt(client, manager_password).status_code == 200

    # Back to a full budget.
    for _ in range(3):
        assert _attempt(client, "wrong-password-here").status_code == 401


def test_throttling_survives_a_restart(client: TestClient, manager: dict[str, str]) -> None:
    """Counting in process memory would let a crash loop reset the budget, so
    the attempts must be in the database."""

    for _ in range(3):
        _attempt(client, "wrong-password-here")

    with db.session_scope() as session:
        stored = list(session.scalars(select(LoginAttempt)))
    assert len([item for item in stored if not item.successful]) == 3


def test_an_unknown_login_name_is_throttled_too(
    client: TestClient, manager: dict[str, str]
) -> None:
    """Guessing at names must cost the same, or the throttle becomes a way to
    tell which names exist."""

    for _ in range(3):
        assert _attempt(client, "anything", login_name="nobody").status_code == 401
    assert _attempt(client, "anything", login_name="nobody").status_code == 429


def test_the_name_counter_is_case_sensitive(client: TestClient, manager: dict[str, str]) -> None:
    """Account lookup is case-sensitive ("Admin" and "admin" can be distinct
    accounts), so the throttle identity must match it exactly. Folding case
    here would merge two real accounts' failure histories, letting a
    successful sign-in to one reset the other's budget."""

    for _ in range(3):
        _attempt(client, "wrong-password-here", login_name="manager")
    assert _attempt(client, "wrong-password-here", login_name="manager").status_code == 429
    # A different case variant is a different identity with its own budget.
    assert _attempt(client, "wrong-password-here", login_name="MANAGER").status_code == 401


class TestWindow:
    def test_failures_outside_the_window_do_not_count(self, client: TestClient) -> None:
        now = datetime.now(UTC)
        with db.session_scope() as session:
            for _ in range(5):
                throttle.record(
                    session,
                    "manager",
                    "10.0.0.1",
                    successful=False,
                    now=now - timedelta(minutes=30),
                )

        with db.session_scope() as session:
            state = throttle.check(session, "manager", "10.0.0.1", now=now)
        assert state.blocked is False

    def test_retry_after_counts_down_to_the_oldest_failure(self, client: TestClient) -> None:
        now = datetime.now(UTC)
        with db.session_scope() as session:
            for offset in (14, 13, 12):
                throttle.record(
                    session,
                    "manager",
                    None,
                    successful=False,
                    now=now - timedelta(minutes=offset),
                )

        with db.session_scope() as session:
            state = throttle.check(session, "manager", None, now=now)
        assert state.blocked is True
        assert state.reason == "account"
        # The oldest failure was 14 minutes into a 15-minute window.
        assert timedelta(0) < state.retry_after <= timedelta(minutes=1)


class TestAddressLimit:
    def test_spraying_many_names_from_one_address_is_refused(self, client: TestClient) -> None:
        """The per-name limit alone would let someone try one password against
        an unlimited number of names."""

        now = datetime.now(UTC)
        with db.session_scope() as session:
            for index in range(5):
                throttle.record(session, f"guess{index}", "10.0.0.9", successful=False, now=now)

        with db.session_scope() as session:
            state = throttle.check(session, "someone-else", "10.0.0.9", now=now)
        assert state.blocked is True
        assert state.reason == "address"

    def test_a_different_address_is_unaffected(self, client: TestClient) -> None:
        now = datetime.now(UTC)
        with db.session_scope() as session:
            for index in range(5):
                throttle.record(session, f"guess{index}", "10.0.0.9", successful=False, now=now)

        with db.session_scope() as session:
            state = throttle.check(session, "someone-else", "10.0.0.10", now=now)
        assert state.blocked is False

    def test_success_on_one_account_does_not_clear_the_address_record(
        self, client: TestClient
    ) -> None:
        """Otherwise compromising one account resets an attacker's budget for
        every other."""

        now = datetime.now(UTC)
        with db.session_scope() as session:
            for index in range(5):
                throttle.record(session, f"guess{index}", "10.0.0.9", successful=False, now=now)
            # The attacker succeeds against one of the names they guessed.
            throttle.record(session, "guess0", "10.0.0.9", successful=True, now=now)

        with db.session_scope() as session:
            state = throttle.check(session, "another-name", "10.0.0.9", now=now)
        assert state.blocked is True


def test_forwarded_header_identifies_the_client(
    client: TestClient, manager: dict[str, str]
) -> None:
    client.post(
        "/api/v1/auth/login",
        json={"login_name": "manager", "password": "wrong-password-here"},
        headers={"X-Forwarded-For": "203.0.113.5, 10.0.0.1"},
    )
    with db.session_scope() as session:
        recorded = session.scalars(select(LoginAttempt)).all()
    assert len(recorded) == 1
    assert recorded[0].client_ip != "203.0.113.5"
    assert recorded[0].client_ip is not None
    assert len(recorded[0].client_ip) == 64


def test_a_failed_login_prunes_old_attempts_too(
    client: TestClient, manager: dict[str, str]
) -> None:
    """Pruning only ran after a success, so a server that never receives one
    (an attacker rotating names/addresses to stay under each limit) would
    accumulate attempt rows past the advertised retention indefinitely."""

    now = datetime.now(UTC)
    with db.session_scope() as session:
        throttle.record(session, "long-gone", None, successful=False, now=now - timedelta(days=60))

    _attempt(client, "wrong-password-here")

    with db.session_scope() as session:
        remaining = {item.login_name for item in session.scalars(select(LoginAttempt))}
    assert "long-gone" not in remaining


def test_old_attempts_are_pruned(client: TestClient) -> None:
    now = datetime.now(UTC)
    with db.session_scope() as session:
        throttle.record(session, "old", None, successful=False, now=now - timedelta(days=60))
        throttle.record(session, "recent", None, successful=False, now=now)

    with db.session_scope() as session:
        throttle.prune(session, now=now)

    with db.session_scope() as session:
        remaining = list(session.scalars(select(LoginAttempt)))
    assert len(remaining) == 1
    assert remaining[0].occurred_at == now
    assert remaining[0].login_name != "recent"


def test_invalid_configuration_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOSEHEARTH_LOGIN_MAX_ATTEMPTS", "0")
    with pytest.raises(ValueError):
        throttle.max_attempts_per_account()

    monkeypatch.setenv("DOSEHEARTH_LOGIN_MAX_ATTEMPTS", "not-a-number")
    with pytest.raises(ValueError):
        throttle.max_attempts_per_account()
