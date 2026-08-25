from __future__ import annotations

import pytest

from dosehearth.url_validation import normalize_http_url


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
