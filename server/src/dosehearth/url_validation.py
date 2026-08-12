"""Shared validation for operator-controlled HTTP(S) endpoints."""

from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit


def normalize_http_url(
    value: str,
    *,
    field_name: str,
    allow_path: bool,
) -> str:
    """Validate and normalize an absolute HTTP(S) URL.

    Credentials, query strings and fragments are rejected everywhere because
    these URLs may later receive authentication headers. Callers choose whether
    a path component is valid for their specific endpoint contract.
    """

    raw = value.strip()
    if not raw:
        raise ValueError(f"{field_name} is required")

    parsed = urlsplit(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError(f"{field_name} must be an absolute http:// or https:// URL")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError(f"{field_name} must not contain credentials")
    if parsed.query or parsed.fragment:
        raise ValueError(f"{field_name} must not contain a query string or fragment")
    if not allow_path and parsed.path not in {"", "/"}:
        raise ValueError(f"{field_name} must point to the server root, not a sub-path")

    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"{field_name} contains an invalid port") from exc

    host = parsed.hostname
    assert host is not None
    netloc = f"[{host}]" if ":" in host and not host.startswith("[") else host
    if port is not None:
        netloc = f"{netloc}:{port}"

    path = parsed.path.rstrip("/") if allow_path else ""
    return urlunsplit((parsed.scheme, netloc, path, "", ""))
