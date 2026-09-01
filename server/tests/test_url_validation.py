from __future__ import annotations

import socket

import pytest

from dosehearth.url_validation import normalize_http_url, resolve_pinned_address


def test_shared_http_url_normalizer_handles_ipv6_and_paths() -> None:
    assert (
        normalize_http_url(
            "https://[fd00::10]:9443/",
            field_name="endpoint",
            allow_path=False,
        )
        == "https://[fd00::10]:9443"
    )
    assert (
        normalize_http_url(
            "http://[::1]:11434/v1/",
            field_name="base URL",
            allow_path=True,
        )
        == "http://[::1]:11434/v1"
    )


def test_shared_http_url_normalizer_keeps_path_policy_caller_specific() -> None:
    with pytest.raises(ValueError, match="server root"):
        normalize_http_url(
            "https://dosehearth.example/admin",
            field_name="advertised_url",
            allow_path=False,
        )
    assert (
        normalize_http_url(
            "https://provider.example/v1",
            field_name="base URL",
            allow_path=True,
        )
        == "https://provider.example/v1"
    )


@pytest.mark.parametrize(
    "value",
    [
        "ftp://provider.example/v1",
        "https://user:secret@provider.example/v1",
        "https://provider.example/v1?token=secret",
        "https://provider.example/v1#fragment",
        "https://provider.example:invalid/v1",
    ],
)
def test_shared_http_url_normalizer_rejects_unsafe_or_invalid_urls(value: str) -> None:
    with pytest.raises(ValueError):
        normalize_http_url(value, field_name="base URL", allow_path=True)


@pytest.mark.parametrize(
    "value",
    [
        "http://127.0.0.1/hook",
        "https://localhost/hook",
        "https://LOCALHOST:8443/hook",
        "https://sub.localhost/hook",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/hook",
        "https://[fd00::10]/hook",
        "http://10.0.0.5/hook",
        "http://172.16.0.5/hook",
        "http://192.168.1.5/hook",
        "http://0.0.0.0/hook",
    ],
)
def test_block_internal_destinations_rejects_loopback_private_and_link_local(
    value: str,
) -> None:
    """A tenant-configured destination (currently: webhook_url) must not be
    able to target the server's own private network or a cloud metadata
    address, which the notification worker would then reach on the
    tenant's behalf."""

    with pytest.raises(ValueError):
        normalize_http_url(
            value,
            field_name="webhook_url",
            allow_path=True,
            block_internal_destinations=True,
        )


@pytest.mark.parametrize(
    "value",
    [
        "https://hooks.example.test/dosehearth",
        "https://hooks.slack.com/services/T000/B000/XXX",
        "https://8.8.8.8/hook",
    ],
)
def test_block_internal_destinations_accepts_ordinary_external_hosts(value: str) -> None:
    assert (
        normalize_http_url(
            value,
            field_name="webhook_url",
            allow_path=True,
            block_internal_destinations=True,
        )
        == value
    )


def test_block_internal_destinations_is_opt_in() -> None:
    # Without the flag, existing operator-controlled endpoints (e.g. a
    # self-hosted push relay legitimately living on the household's own
    # LAN) keep working exactly as before.
    assert (
        normalize_http_url(
            "http://192.168.1.50:8090/v1/device",
            field_name="relay_url",
            allow_path=True,
        )
        == "http://192.168.1.50:8090/v1/device"
    )


def test_resolve_pinned_address_returns_a_safe_resolved_address(monkeypatch) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(None, None, None, "", ("93.184.216.34", 443))],
    )
    assert resolve_pinned_address("hooks.example.test", 443) == "93.184.216.34"


@pytest.mark.parametrize(
    "resolved",
    ["127.0.0.1", "169.254.169.254", "10.0.0.5", "::1", "0.0.0.0"],
)
def test_resolve_pinned_address_rejects_an_unsafe_resolved_address(
    monkeypatch, resolved: str
) -> None:
    """The destination host might look ordinary and pass settings-time
    validation, yet still resolve somewhere unsafe -- either because it
    always did (validation there never resolves DNS at all) or because it
    was repointed afterward (DNS rebinding). Either way, whatever a caller
    is about to connect to must be checked at the moment it is resolved for
    that connection, not trusted from an earlier, separate check."""

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(None, None, None, "", (resolved, 443))],
    )
    with pytest.raises(ValueError, match="resolves to"):
        resolve_pinned_address("hooks.example.test", 443)


def test_resolve_pinned_address_rejects_an_unresolvable_host(monkeypatch) -> None:
    def raise_gaierror(*args, **kwargs):
        raise OSError("nodename nor servname provided, or not known")

    monkeypatch.setattr(socket, "getaddrinfo", raise_gaierror)
    with pytest.raises(ValueError, match="could not resolve"):
        resolve_pinned_address("does-not-resolve.example.test", 443)
