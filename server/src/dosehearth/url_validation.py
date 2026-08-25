"""Shared validation for operator-controlled HTTP(S) endpoints."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit, urlunsplit

_LOCALHOST_NAMES = {"localhost"}


def _rejects_unsafe_tenant_destination(host: str) -> str | None:
    """Reason a tenant-configured destination is unsafe, or ``None`` if not.

    Blocks the direct, no-DNS-required paths a household manager could use
    to point an outbound delivery (currently: webhooks) at the server's own
    private network or a cloud metadata endpoint -- a literal loopback,
    private, link-local, multicast, reserved, or unspecified address, or
    the bare hostname "localhost". This is a partial defense: a domain
    name that itself *resolves* to one of those addresses (including one
    that starts safe and is later repointed, i.e. DNS rebinding) is not
    caught here, since resolving untrusted hostnames synchronously during
    a settings update is its own reliability and testability problem.
    Closing that gap needs either an operator-controlled destination
    allowlist or IP-pinned delivery-time validation, neither of which this
    covers.
    """

    lowered = host.lower().strip("[]")
    if lowered in _LOCALHOST_NAMES or lowered.endswith(".localhost"):
        return "must not target localhost"
    try:
        address = ipaddress.ip_address(lowered)
    except ValueError:
        return None
    if (
        address.is_loopback
        or address.is_private
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    ):
        return "must not target a loopback, private, or link-local address"
    return None


def normalize_http_url(
    value: str,
    *,
    field_name: str,
    allow_path: bool,
    block_internal_destinations: bool = False,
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
    if block_internal_destinations:
        reason = _rejects_unsafe_tenant_destination(parsed.hostname)
        if reason is not None:
            raise ValueError(f"{field_name} {reason}")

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
