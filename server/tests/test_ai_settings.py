from __future__ import annotations

from fastapi.testclient import TestClient

import dosehearth.routers.ai_settings as ai_router


def test_manager_sees_safe_defaults(
    client: TestClient, manager: dict[str, str], monkeypatch
) -> None:
    monkeypatch.setattr("dosehearth.document_extraction.shutil.which", lambda _: None)
    response = client.get("/api/v1/settings/ai", headers=manager)
    assert response.status_code == 200
    assert response.json() == {
        "provider_allowed": True,
        "local_ocr_media_types": ["text/plain"],
        "provider": "openai_compatible",
        "configured": False,
        "base_url": None,
        "api_key_configured": False,
        "ocr_model": None,
        "vision_model": None,
        "text_model": None,
        "request_timeout_seconds": 10,
        "fallback_policy": "local_ocr_then_queue_model_required",
        "updated_at": None,
    }


def test_settings_are_household_scoped_and_api_key_is_never_returned(
    client: TestClient, manager: dict[str, str]
) -> None:
    response = client.post(
        "/api/v1/settings/ai",
        headers=manager,
        json={
            "base_url": "http://127.0.0.1:11434/v1/",
            "api_key": "super-secret-token",
            "ocr_model": "ocr-model",
            "vision_model": "vision-model",
            "text_model": "text-model",
            "request_timeout_seconds": 23,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["base_url"] == "http://127.0.0.1:11434/v1"
    assert body["api_key_configured"] is True
    assert "api_key" not in body
    assert body["ocr_model"] == "ocr-model"
    assert body["request_timeout_seconds"] == 23

    reread = client.get("/api/v1/settings/ai", headers=manager)
    assert reread.status_code == 200
    assert reread.json() == body
    assert "super-secret-token" not in reread.text


def test_provider_base_url_normalizes_bracketed_ipv6(
    client: TestClient, manager: dict[str, str]
) -> None:
    response = client.post(
        "/api/v1/settings/ai",
        headers=manager,
        json={"base_url": "http://[::1]:11434/v1/"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["base_url"] == "http://[::1]:11434/v1"


def test_blank_endpoint_clears_models_and_secret(
    client: TestClient, manager: dict[str, str]
) -> None:
    first = client.post(
        "/api/v1/settings/ai",
        headers=manager,
        json={
            "base_url": "http://localhost:1234/v1",
            "api_key": "secret",
            "vision_model": "vlm",
        },
    )
    assert first.status_code == 200
    cleared = client.post(
        "/api/v1/settings/ai",
        headers=manager,
        json={"base_url": "", "api_key": "stale-replacement", "vision_model": "stale-vlm"},
    )
    assert cleared.status_code == 200
    body = cleared.json()
    assert body["configured"] is False
    assert body["api_key_configured"] is False
    assert body["vision_model"] is None


def test_changing_endpoint_clears_stored_api_key_before_future_probes(
    client: TestClient, manager: dict[str, str], monkeypatch
) -> None:
    first = client.post(
        "/api/v1/settings/ai",
        headers=manager,
        json={
            "base_url": "http://127.0.0.1:8001/v1",
            "api_key": "provider-a-secret",
        },
    )
    assert first.status_code == 200
    assert first.json()["api_key_configured"] is True

    changed = client.post(
        "/api/v1/settings/ai",
        headers=manager,
        json={"base_url": "http://192.168.1.50:8000/v1"},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["api_key_configured"] is False

    captured: dict[str, object] = {}

    def fake_discover(base_url: str, api_key: str | None, *, timeout_seconds: int) -> list[str]:
        captured.update(base_url=base_url, api_key=api_key, timeout_seconds=timeout_seconds)
        return []

    monkeypatch.setattr(ai_router, "discover_models", fake_discover)
    response = client.post("/api/v1/settings/ai/models", headers=manager)
    assert response.status_code == 200, response.text
    assert captured["base_url"] == "http://192.168.1.50:8000/v1"
    assert captured["api_key"] is None
    assert "provider-a-secret" not in response.text


def test_changing_endpoint_accepts_replacement_api_key_in_same_save(
    client: TestClient, manager: dict[str, str], monkeypatch
) -> None:
    first = client.post(
        "/api/v1/settings/ai",
        headers=manager,
        json={
            "base_url": "http://127.0.0.1:8001/v1",
            "api_key": "provider-a-secret",
        },
    )
    assert first.status_code == 200

    changed = client.post(
        "/api/v1/settings/ai",
        headers=manager,
        json={
            "base_url": "http://127.0.0.2:8001/v1",
            "api_key": "provider-b-secret",
        },
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["api_key_configured"] is True

    captured: dict[str, object] = {}

    def fake_discover(base_url: str, api_key: str | None, *, timeout_seconds: int) -> list[str]:
        captured.update(base_url=base_url, api_key=api_key, timeout_seconds=timeout_seconds)
        return []

    monkeypatch.setattr(ai_router, "discover_models", fake_discover)
    response = client.post("/api/v1/settings/ai/models", headers=manager)
    assert response.status_code == 200, response.text
    assert captured["base_url"] == "http://127.0.0.2:8001/v1"
    assert captured["api_key"] == "provider-b-secret"
    assert "provider-b-secret" not in response.text


def test_api_key_can_be_cleared_without_echoing_it(
    client: TestClient, manager: dict[str, str]
) -> None:
    client.post(
        "/api/v1/settings/ai",
        headers=manager,
        json={"base_url": "http://localhost:1234/v1", "api_key": "secret"},
    )
    response = client.post(
        "/api/v1/settings/ai",
        headers=manager,
        json={"clear_api_key": True},
    )
    assert response.status_code == 200
    assert response.json()["api_key_configured"] is False
    assert "secret" not in response.text


def test_invalid_provider_urls_fail_cleanly(client: TestClient, manager: dict[str, str]) -> None:
    for invalid in (
        "file:///tmp/provider",
        "http://user:pass@localhost:1234/v1",
        "https://example.test/v1?token=secret",
    ):
        response = client.post(
            "/api/v1/settings/ai",
            headers=manager,
            json={"base_url": invalid},
        )
        assert response.status_code == 422, (invalid, response.text)
        assert "Traceback" not in response.text


def test_multi_household_deployment_refuses_a_tenant_managed_ai_endpoint(
    client: TestClient, manager: dict[str, str], monkeypatch
) -> None:
    """A tenant's manager only controls their own AI provider setting, not
    the shared server's network. Accepting any loopback/private address for
    it in a multi-household deployment would let one tenant's document
    extraction requests reach another tenant's internal services, so the
    endpoint must be refused outright in that mode -- even one that would be
    perfectly safe on a single-household installation."""

    monkeypatch.setenv("DOSEHEARTH_DEPLOYMENT_MODE", "multi_household")

    response = client.post(
        "/api/v1/settings/ai",
        headers=manager,
        json={"base_url": "http://127.0.0.1:11434/v1"},
    )

    assert response.status_code == 422, response.text
    assert "multi-household" in response.json()["detail"]


def test_member_cannot_read_or_change_ai_settings(
    client: TestClient, manager: dict[str, str]
) -> None:
    created = client.post(
        "/api/v1/members",
        headers=manager,
        json={
            "login_name": "member-ai-test",
            "display_name": "Member",
            "role": "member",
            "initial_password": "initial-member-password",
        },
    )
    assert created.status_code == 201, created.text
    login = client.post(
        "/api/v1/auth/login",
        json={
            "login_name": "member-ai-test",
            "password": "initial-member-password",
            "client_label": "test",
        },
    )
    assert login.status_code == 200, login.text
    member_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    changed = client.post(
        "/api/v1/auth/password",
        headers=member_headers,
        json={
            "current_password": "initial-member-password",
            "new_password": "member-owned-password",
        },
    )
    assert changed.status_code == 204, changed.text
    assert client.get("/api/v1/settings/ai", headers=member_headers).status_code == 403
    assert (
        client.post(
            "/api/v1/settings/ai",
            headers=member_headers,
            json={"base_url": "http://localhost:11434/v1"},
        ).status_code
        == 403
    )


def test_model_discovery_uses_saved_secret_without_returning_it(
    client: TestClient, manager: dict[str, str], monkeypatch
) -> None:
    saved = client.post(
        "/api/v1/settings/ai",
        headers=manager,
        json={
            "base_url": "http://localhost:11434/v1",
            "api_key": "stored-secret",
            "request_timeout_seconds": 17,
        },
    )
    assert saved.status_code == 200
    captured: dict[str, object] = {}

    def fake_discover(base_url: str, api_key: str | None, *, timeout_seconds: int) -> list[str]:
        captured.update(
            base_url=base_url,
            api_key=api_key,
            timeout_seconds=timeout_seconds,
        )
        return ["z-model", "a-model"]

    monkeypatch.setattr(ai_router, "discover_models", fake_discover)
    response = client.post("/api/v1/settings/ai/models", headers=manager)
    assert response.status_code == 200, response.text
    assert response.json()["models"] == ["z-model", "a-model"]
    assert captured == {
        "base_url": "http://localhost:11434/v1",
        "api_key": "stored-secret",
        "timeout_seconds": 17,
    }
    assert "stored-secret" not in response.text


def test_test_connection_reports_status_without_secret(
    client: TestClient, manager: dict[str, str], monkeypatch
) -> None:
    client.post(
        "/api/v1/settings/ai",
        headers=manager,
        json={"base_url": "http://localhost:1234/v1", "api_key": "secret"},
    )
    monkeypatch.setattr(ai_router, "discover_models", lambda *args, **kwargs: ["m1", "m2"])
    response = client.post("/api/v1/settings/ai/test", headers=manager)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["model_count"] == 2
    assert body["latency_ms"] >= 0
    assert "secret" not in response.text
