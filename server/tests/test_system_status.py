"""Read-only server administration status for the settings control centre."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

STRONG = "a-sufficiently-long-password"
OWN = "another-sufficiently-long-one"


def _invite(client: TestClient, manager: dict[str, str], name: str, role: str) -> dict:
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


def test_status_requires_authentication(client: TestClient) -> None:
    assert client.get("/api/v1/system/server-status").status_code == 401


@pytest.mark.parametrize("role", ["member", "caregiver", "guest"])
def test_status_is_manager_only(client: TestClient, manager: dict[str, str], role: str) -> None:
    _invite(client, manager, f"{role}-user", role)
    headers = _activate(client, f"{role}-user")
    assert client.get("/api/v1/system/server-status", headers=headers).status_code == 403


def test_status_reports_live_runtime_and_household(
    client: TestClient, manager: dict[str, str]
) -> None:
    response = client.get("/api/v1/system/server-status", headers=manager)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["runtime"]["database_backend"] == "sqlite"
    assert body["runtime"]["version"]
    assert body["household"]["name"] == "Test Household"
    assert body["household"]["default_timezone"] == "Asia/Kolkata"

    # Security policy is reported from the same helpers that enforce it, so the
    # page cannot drift from the limits actually applied at sign-in.
    assert body["security"]["session_lifetime_hours"] == 12
    assert body["security"]["login_max_attempts_per_account"] == 10
    assert body["security"]["login_max_attempts_per_address"] == 50
    assert body["security"]["password_hash_algorithm"] == "scrypt"


def test_household_counts_track_records(client: TestClient, manager: dict[str, str]) -> None:
    before = client.get("/api/v1/system/server-status", headers=manager).json()["household"]

    created = client.post(
        "/api/v1/profiles",
        headers=manager,
        json={"display_name": "Amma", "profile_type": "adult", "timezone": "Asia/Kolkata"},
    )
    assert created.status_code == 201, created.text
    client.post(
        "/api/v1/medications",
        headers=manager,
        json={"exact_wording": "Test medicine", "canonical_unit": "tablet"},
    )

    after = client.get("/api/v1/system/server-status", headers=manager).json()["household"]
    assert after["active_profile_count"] == before["active_profile_count"] + 1
    assert after["medication_count"] == before["medication_count"] + 1

    # Archiving retains history, so the active count falls while the total does not.
    assert (
        client.delete(f"/api/v1/profiles/{created.json()['id']}", headers=manager).status_code
        == 204
    )
    archived = client.get("/api/v1/system/server-status", headers=manager).json()["household"]
    assert archived["active_profile_count"] == before["active_profile_count"]
    assert archived["profile_count"] == after["profile_count"]


def test_network_degrades_honestly_without_a_data_directory(
    client: TestClient, manager: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A deployment that does not own host networking must say so.

    Reporting stored defaults here would present a loopback policy as though it
    were live, which is exactly the false status the UI must never show.
    """

    monkeypatch.delenv("DOSEHEARTH_DATA_DIR", raising=False)
    network = client.get("/api/v1/system/server-status", headers=manager).json()["network"]

    assert network["available"] is False
    assert network["listen_mode"] is None
    assert network["browser_url"] is None
    assert network["unavailable_reason"]


def test_network_reports_host_policy_when_available(
    client: TestClient,
    manager: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    (tmp_path / "network.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "listen_mode": "all",
                "port": 9100,
                "advertised_url": "https://home.example",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("DOSEHEARTH_DATA_DIR", str(tmp_path))

    network = client.get("/api/v1/system/server-status", headers=manager).json()["network"]

    assert network["available"] is True
    assert network["listen_mode"] == "all"
    assert network["effective_host"] == "0.0.0.0"
    assert network["port"] == 9100
    # An advertised URL stays authoritative: it may name DNS or a reverse proxy
    # that intentionally differs from the bind socket.
    assert network["browser_url"] == "https://home.example"


def test_invalid_network_configuration_is_reported_not_raised(
    client: TestClient,
    manager: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    (tmp_path / "network.json").write_text("{ not json", encoding="utf-8")
    monkeypatch.setenv("DOSEHEARTH_DATA_DIR", str(tmp_path))

    response = client.get("/api/v1/system/server-status", headers=manager)

    assert response.status_code == 200, response.text
    network = response.json()["network"]
    assert network["available"] is False
    assert "invalid network configuration" in network["unavailable_reason"]


def test_status_never_exposes_tls_paths_or_secrets(
    client: TestClient,
    manager: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """TLS state is a boolean; the host's filesystem layout is not the browser's business."""

    certificate = tmp_path / "fullchain.pem"
    private_key = tmp_path / "privkey.pem"
    certificate.write_text("certificate", encoding="utf-8")
    private_key.write_text("key", encoding="utf-8")
    (tmp_path / "network.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "listen_mode": "all",
                "port": 8765,
                "tls_certificate": str(certificate),
                "tls_private_key": str(private_key),
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("DOSEHEARTH_DATA_DIR", str(tmp_path))

    response = client.get("/api/v1/system/server-status", headers=manager)
    network = response.json()["network"]

    assert network["tls_enabled"] is True
    assert network["tls_certificate_configured"] is True
    assert network["tls_private_key_configured"] is True
    assert str(certificate) not in response.text
    assert str(private_key) not in response.text
    assert "privkey" not in response.text


def test_status_never_exposes_the_ai_provider_key(
    client: TestClient, manager: dict[str, str]
) -> None:
    saved = client.post(
        "/api/v1/settings/ai",
        headers=manager,
        json={"base_url": "https://provider.example/v1", "api_key": "sk-super-secret-value"},
    )
    assert saved.status_code == 200, saved.text

    response = client.get("/api/v1/system/server-status", headers=manager)
    assert "sk-super-secret-value" not in response.text


def test_status_has_no_write_surface(client: TestClient, manager: dict[str, str]) -> None:
    """Host network policy stays an administrator decision, not a browser one.

    A manager session is not the same trust level as host root/UAC, so this
    router deliberately exposes no mutation path.
    """

    for method in (client.post, client.put, client.patch, client.delete):
        assert method("/api/v1/system/server-status", headers=manager).status_code == 405
