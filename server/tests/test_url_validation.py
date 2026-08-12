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
