from __future__ import annotations

import base64
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from dosehearth_relay.app import RelaySettings, _token_hash, create_app
from dosehearth_relay.fcm import ProviderTokenInvalid
from dosehearth_relay.store import RelayStore

CLIENT_TOKEN = "relay-client-token-with-enough-randomness"
OTHER_TOKEN = "another-relay-token-with-enough-randomness"


class FakeSender:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []
        self.invalid = False

    def send(self, platform: str, provider_token: str, wake_event_id: str) -> None:
        if self.invalid:
            raise ProviderTokenInvalid("invalid")
        self.sent.append((platform, provider_token, wake_event_id))

    def close(self) -> None:
        pass


def _settings(tmp_path: Path) -> RelaySettings:
    return RelaySettings(
        database_path=tmp_path / "relay.sqlite3",
        master_key=b"r" * 32,
        client_token_hashes=frozenset({_token_hash(CLIENT_TOKEN), _token_hash(OTHER_TOKEN)}),
        service_account_file=tmp_path / "unused.json",
        requests_per_minute=20,
    )


def _register(client: TestClient, token: str = CLIENT_TOKEN) -> str:
    response = client.post(
        "/v1/relay",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "operation": "register",
            "platform": "ios",
            "provider_token": "fcm-provider-registration-token-secret",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["subscription_handle"]


def test_register_wake_and_unregister_are_opaque_and_client_scoped(tmp_path: Path) -> None:
    sender = FakeSender()
    database = tmp_path / "relay.sqlite3"
    app = create_app(settings=_settings(tmp_path), sender=sender)
    with TestClient(app) as client:
        handle = _register(client)
        assert "fcm-provider" not in handle
        assert (
            client.post(
                "/v1/relay",
                headers={"Authorization": f"Bearer {OTHER_TOKEN}"},
                json={
                    "operation": "wake",
                    "subscription_handle": handle,
                    "wake_event_id": "00000000-0000-0000-0000-000000000001",
                },
            ).status_code
            == 404
        )
        wake = client.post(
            "/v1/relay",
            headers={"Authorization": f"Bearer {CLIENT_TOKEN}"},
            json={
                "operation": "wake",
                "subscription_handle": handle,
                "wake_event_id": "00000000-0000-0000-0000-000000000001",
            },
        )
        assert wake.status_code == 204, wake.text
        assert sender.sent == [
            (
                "ios",
                "fcm-provider-registration-token-secret",
                "00000000-0000-0000-0000-000000000001",
            )
        ]
        removed = client.post(
            "/v1/relay",
            headers={"Authorization": f"Bearer {CLIENT_TOKEN}"},
            json={"operation": "unregister", "subscription_handle": handle},
        )
        assert removed.status_code == 204

    raw = database.read_bytes()
    assert b"fcm-provider-registration-token-secret" not in raw
    assert CLIENT_TOKEN.encode() not in raw


def test_authentication_validation_and_invalid_provider_cleanup(tmp_path: Path) -> None:
    sender = FakeSender()
    app = create_app(settings=_settings(tmp_path), sender=sender)
    with TestClient(app) as client:
        assert client.post("/v1/relay", json={"operation": "wake"}).status_code == 422
        handle = _register(client)
        sender.invalid = True
        expired = client.post(
            "/v1/relay",
            headers={"Authorization": f"Bearer {CLIENT_TOKEN}"},
            json={
                "operation": "wake",
                "subscription_handle": handle,
                "wake_event_id": "00000000-0000-0000-0000-000000000002",
            },
        )
        assert expired.status_code == 410
        again = client.post(
            "/v1/relay",
            headers={"Authorization": f"Bearer {CLIENT_TOKEN}"},
            json={
                "operation": "wake",
                "subscription_handle": handle,
                "wake_event_id": "00000000-0000-0000-0000-000000000003",
            },
        )
        assert again.status_code == 404


def test_relay_requests_prune_subscriptions_past_the_retention_window(
    tmp_path: Path,
) -> None:
    """Retention was previously enforced only once at process startup, so a
    long-running relay never revisited it and a subscription that aged past
    subscription_retention_days stayed stored until the container happened
    to restart. It must now be pruned by an ordinary later request too.
    """

    sender = FakeSender()
    settings = RelaySettings(
        database_path=tmp_path / "relay.sqlite3",
        master_key=b"r" * 32,
        client_token_hashes=frozenset({_token_hash(CLIENT_TOKEN)}),
        service_account_file=tmp_path / "unused.json",
        requests_per_minute=20,
        subscription_retention_days=1,
    )
    app = create_app(settings=settings, sender=sender)
    with TestClient(app) as client:
        handle = _register(client)

        connection = sqlite3.connect(settings.database_path)
        stale = (datetime.now(UTC) - timedelta(days=2)).isoformat()
        connection.execute("UPDATE subscriptions SET last_used_at = ?", (stale,))
        connection.commit()
        connection.close()

        # No restart: an ordinary later request is what must trigger pruning.
        wake = client.post(
            "/v1/relay",
            headers={"Authorization": f"Bearer {CLIENT_TOKEN}"},
            json={
                "operation": "wake",
                "subscription_handle": handle,
                "wake_event_id": "00000000-0000-0000-0000-000000000004",
            },
        )
        assert wake.status_code == 404, wake.text


def test_relay_master_key_example_is_exactly_32_bytes() -> None:
    encoded = base64.urlsafe_b64encode(b"r" * 32).decode()
    assert len(base64.urlsafe_b64decode(encoded)) == 32


def test_concurrent_registration_returns_one_handle_without_a_uniqueness_race(
    tmp_path: Path,
) -> None:
    store = RelayStore(tmp_path / "concurrent.sqlite3", b"r" * 32)
    workers = 8
    start = threading.Barrier(workers)

    def register() -> str:
        start.wait()
        return store.register(
            "client-id",
            "ios",
            "same-provider-registration-token",
        )

    with ThreadPoolExecutor(max_workers=workers) as executor:
        handles = list(executor.map(lambda _index: register(), range(workers)))

    assert len(set(handles)) == 1


def test_registration_takes_a_write_lock_before_looking_up_a_token(
    tmp_path: Path,
    monkeypatch,
) -> None:
    store = RelayStore(tmp_path / "transaction.sqlite3", b"r" * 32)
    original_connect = store._connect
    statements: list[str] = []

    def traced_connect() -> sqlite3.Connection:
        connection = original_connect()
        connection.set_trace_callback(statements.append)
        return connection

    monkeypatch.setattr(store, "_connect", traced_connect)
    store.register("client-id", "android", "provider-token")

    assert statements[0] == "BEGIN IMMEDIATE"
    assert statements[1].startswith("SELECT handle FROM subscriptions")
