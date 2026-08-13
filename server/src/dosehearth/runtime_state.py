"""Process-local runtime state shared by native entrypoints and API routers.

The packaged server executes ``dosehearth/native.py`` as ``__main__``. Keeping
runtime state here gives that entry module and package imports one canonical
module to share.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

_runtime_endpoint: tuple[str, int] | None = None
_runtime_tls_enabled: bool | None = None
_runtime_advertised_url: str | None = None


def current_runtime_endpoint() -> tuple[str, int] | None:
    """Return the socket target used by the active native uvicorn process."""

    return _runtime_endpoint


def current_runtime_tls_enabled() -> bool | None:
    """Return the TLS mode selected when the active native server started."""

    return _runtime_tls_enabled


def current_runtime_advertised_url() -> str | None:
    """Return the client URL selected when the active native server started."""

    return _runtime_advertised_url


@contextmanager
def active_runtime_network(
    endpoint: tuple[str, int],
    *,
    tls_enabled: bool,
    advertised_url: str | None,
) -> Iterator[None]:
    """Publish effective native network state for exactly one server lifetime."""

    global _runtime_endpoint, _runtime_tls_enabled, _runtime_advertised_url
    previous_endpoint = _runtime_endpoint
    previous_tls_enabled = _runtime_tls_enabled
    previous_advertised_url = _runtime_advertised_url
    _runtime_endpoint = endpoint
    _runtime_tls_enabled = tls_enabled
    _runtime_advertised_url = advertised_url
    try:
        yield
    finally:
        _runtime_endpoint = previous_endpoint
        _runtime_tls_enabled = previous_tls_enabled
        _runtime_advertised_url = previous_advertised_url
