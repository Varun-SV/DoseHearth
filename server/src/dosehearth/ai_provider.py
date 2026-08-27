"""OpenAI-compatible provider configuration and discovery helpers.

This module performs no medication interpretation. It only validates the
operator-controlled endpoint and can query its model catalogue. Document
intelligence remains a separate, human-reviewed pipeline.
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit

import httpx

from dosehearth.tenancy import deployment_mode
from dosehearth.url_validation import normalize_http_url

MAX_MODELS = 2000


class AIProviderError(RuntimeError):
    """A provider endpoint could not be reached or did not speak the expected API."""


def normalize_base_url(value: str) -> str:
    return normalize_http_url(
        value,
        field_name="base URL",
        allow_path=True,
    )


def ensure_local_base_url(value: str) -> str:
    """Require every resolved address to stay on the household-controlled network.

    That guarantee only holds for a single-household installation, where the
    household's own network and the server's network are the same thing. In
    a multi-household deployment they are not: a tenant's manager controls
    only their own AI provider configuration, not the server's shared
    infrastructure, so accepting any loopback or private address here would
    let one tenant's endpoint (and document extraction's requests to it)
    reach other tenants' internal services. Tenant-managed AI endpoints are
    therefore refused entirely in that mode.
    """

    if deployment_mode() == "multi_household":
        raise ValueError(
            "AI provider endpoints are not available in a multi-household deployment"
        )
    normalized = normalize_base_url(value)
    hostname = urlsplit(normalized).hostname
    if not hostname:
        raise ValueError("base URL must include a host")
    try:
        addresses = {ipaddress.ip_address(hostname)}
    except ValueError:
        try:
            addresses = {
                ipaddress.ip_address(item[4][0])
                for item in socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
            }
        except OSError as exc:
            raise ValueError("base URL host could not be resolved") from exc
    if not addresses:
        raise ValueError("base URL host did not resolve to an address")
    unsafe = [
        address
        for address in addresses
        if not (address.is_loopback or address.is_private)
        or address.is_link_local
        or address.is_multicast
        or address.is_unspecified
    ]
    if unsafe:
        raise ValueError(
            "AI endpoints must resolve only to loopback or private-network addresses; "
            "hosted AI services are outside DoseHearth's data boundary"
        )
    return normalized


def discover_models(
    base_url: str,
    api_key: str | None,
    *,
    timeout_seconds: int,
) -> list[str]:
    """Return model ids from the conventional OpenAI-compatible `/models` route.

    Redirects are deliberately disabled. Following a redirect while carrying
    an Authorization header could send the configured secret to a different
    origin. A provider that redirects this endpoint must instead be configured
    with its canonical base URL.
    """

    url = f"{ensure_local_base_url(base_url)}/models"
    headers: dict[str, str] = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        with httpx.Client(
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=False,
        ) as client:
            response = client.get(url, headers=headers)
    except httpx.HTTPError as exc:
        raise AIProviderError(
            f"could not reach the configured AI endpoint ({exc.__class__.__name__})"
        ) from exc

    if response.is_redirect:
        raise AIProviderError(
            "the configured AI endpoint redirects /models; configure its canonical base URL"
        )
    if response.status_code < 200 or response.status_code >= 300:
        raise AIProviderError(
            f"the configured AI endpoint returned HTTP {response.status_code} for /models"
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise AIProviderError(
            "the configured AI endpoint returned invalid JSON for /models"
        ) from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise AIProviderError("the configured AI endpoint returned an unexpected /models response")

    model_ids: list[str] = []
    seen: set[str] = set()
    for item in payload["data"][:MAX_MODELS]:
        if not isinstance(item, dict):
            continue
        model_id = item.get("id")
        if not isinstance(model_id, str):
            continue
        model_id = model_id.strip()
        if model_id and model_id not in seen:
            seen.add(model_id)
            model_ids.append(model_id)
    return sorted(model_ids, key=str.casefold)
