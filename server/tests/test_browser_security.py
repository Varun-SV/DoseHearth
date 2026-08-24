from __future__ import annotations

from fastapi.testclient import TestClient

from dosehearth.auth import BROWSER_CSRF_COOKIE, BROWSER_SESSION_COOKIE


def test_web_session_uses_httponly_cookie_and_requires_csrf(
    client: TestClient,
    manager: dict[str, str],
    manager_password: str,
) -> None:
    del manager
    login = client.post(
        "/api/v1/auth/login",
        json={
            "login_name": "manager",
            "password": manager_password,
            "client_kind": "web",
            "client_label": "Browser test",
        },
    )
    assert login.status_code == 200, login.text
    assert login.json()["access_token"] == ""
    assert login.json()["browser_session"] is True
    cookies = login.headers.get_list("set-cookie")
    session_cookie = next(item for item in cookies if item.startswith(BROWSER_SESSION_COOKIE))
    csrf_cookie = next(item for item in cookies if item.startswith(BROWSER_CSRF_COOKIE))
    assert "HttpOnly" in session_cookie
    assert "SameSite=strict" in session_cookie
    assert "HttpOnly" not in csrf_cookie
    assert "SameSite=strict" in csrf_cookie

    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200, me.text
    assert me.json()["login_name"] == "manager"

    missing = client.post(
        "/api/v1/profiles",
        json={"display_name": "Blocked", "profile_type": "adult"},
    )
    assert missing.status_code == 403
    assert "browser request token" in missing.json()["detail"]

    csrf = client.cookies.get(BROWSER_CSRF_COOKIE)
    assert csrf
    created = client.post(
        "/api/v1/profiles",
        headers={"X-CSRF-Token": csrf},
        json={"display_name": "Allowed", "profile_type": "adult"},
    )
    assert created.status_code == 201, created.text

    logged_out = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})
    assert logged_out.status_code == 204, logged_out.text
    assert client.get("/api/v1/auth/me").status_code == 401


def test_forwarded_https_marks_browser_cookies_secure(
    client: TestClient,
    manager: dict[str, str],
    manager_password: str,
) -> None:
    del manager
    response = client.post(
        "/api/v1/auth/login",
        headers={"X-Forwarded-Proto": "https"},
        json={
            "login_name": "manager",
            "password": manager_password,
            "client_kind": "web",
        },
    )
    assert response.status_code == 200, response.text
    for cookie in response.headers.get_list("set-cookie"):
        assert "Secure" in cookie
    assert response.headers["Strict-Transport-Security"] == "max-age=31536000"


def test_application_security_headers_cover_native_serving(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
    assert "camera=()" in response.headers["Permissions-Policy"]
