"""Shared validation for operator-controlled HTTP(S) endpoints."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit, urlunsplit

_LOCALHOST_NAMES = {"localhost"}


def unsafe_tenant_host_reason(host: str) -> str | None:
    """Reason a tenant-configured destination host is unsafe, or ``None`` if not.

    Blocks the direct, no-DNS-required paths a household manager could use
    to point an outbound delivery at the server's own private network or a
    cloud metadata endpoint -- a literal loopback, private, link-local,
    multicast, reserved, or unspecified address, or the bare hostname
    "localhost". This is a partial defense on its own: a domain name that
    itself *resolves* to one of those addresses (including one that starts
    safe and is later repointed, i.e. DNS rebinding) is not caught here,
    since resolving untrusted hostnames synchronously during a settings
    update is its own reliability and testability problem. Closing that
    gap needs delivery-time resolution against the same check --
    ``resolve_pinned_address`` below does that for the address a caller
    then actually connects to.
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


def resolve_pinned_address(hostname: str, port: int) -> str:
    """Resolve ``hostname`` once and reject it if the result is unsafe.

    Returns the literal IP address a caller must then connect to directly,
    instead of the hostname again: a second, independent resolution at
    connect time could return a different -- and unsafe -- address even
    though this one just passed validation (DNS rebinding), reopening
    exactly the gap this closes. The returned address is meant to be used
    only for the transport-level connection; TLS server-name/hostname
    verification should still be pinned to ``hostname`` itself (e.g. via
    httpx's ``sni_hostname`` request extension, or smtplib's ``_host``),
    or a certificate presented by the real host would fail to validate.
    """

    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f"could not resolve host {hostname!r}") from exc
    if not infos:
        raise ValueError(f"host {hostname!r} did not resolve to an address")
    ip = infos[0][4][0]
    reason = unsafe_tenant_host_reason(ip)
    if reason is not None:
        raise ValueError(f"host {hostname!r} resolves to an address that {reason}")
    return ip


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
        reason = unsafe_tenant_host_reason(parsed.hostname)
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
