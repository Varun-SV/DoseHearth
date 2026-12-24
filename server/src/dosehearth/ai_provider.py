"""OpenAI-compatible provider configuration and discovery helpers.

This module performs no medication interpretation. It only validates the
operator-controlled endpoint and can query its model catalogue. Document
intelligence remains a separate, human-reviewed pipeline.
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit, urlunsplit

import httpx

from dosehearth.tenancy import deployment_mode
from dosehearth.url_validation import normalize_http_url

MAX_MODELS = 2000


class AIProviderError(RuntimeError):
    """A provider endpoint could not be reached or did not speak the expected API."""


def is_cloud_model(model_id: str) -> bool:
    """Exclude Ollama's explicitly cloud-routed model tags, even on loopback."""
    return model_id.strip().lower().endswith((":cloud", "-cloud"))


def normalize_base_url(value: str) -> str:
    normalized = normalize_http_url(
        value,
        field_name="base URL",
        allow_path=True,
    )
    # A bare Ollama origin exposes the OpenAI-compatible API under /v1.
    # Preserve explicit paths and custom API roots on other ports.
    parsed = urlsplit(normalized)
    if parsed.port == 11434 and not parsed.path:
        return f"{normalized}/v1"
    return normalized


def _local_endpoint(value: str) -> tuple[str, str]:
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
        raise ValueError("AI provider endpoints are not available in a multi-household deployment")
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
    return normalized, str(sorted(addresses, key=str)[0])


def ensure_local_base_url(value: str) -> str:
    return _local_endpoint(value)[0]


def local_request(client: httpx.Client, method: str, url: str, **kwargs) -> httpx.Response:
    normalized, address = _local_endpoint(url)
    parsed = urlsplit(normalized)
    default_port = 443 if parsed.scheme == "https" else 80
    port = parsed.port or default_port
    literal = f"[{address}]" if ":" in address else address
    pinned = urlunsplit((parsed.scheme, f"{literal}:{port}", parsed.path, parsed.query, ""))
    headers = httpx.Headers(kwargs.pop("headers", None))
    host = parsed.hostname or ""
    host_header = f"[{host}]" if ":" in host else host
    headers["Host"] = host_header if port == default_port else f"{host_header}:{port}"
    extensions = dict(kwargs.pop("extensions", None) or {})
    if parsed.scheme == "https":
        extensions["sni_hostname"] = host
    return client.request(method, pinned, headers=headers, extensions=extensions, **kwargs)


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

    headers: dict[str, str] = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        url = f"{normalize_base_url(base_url)}/models"
        with httpx.Client(
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            response = local_request(client, "GET", url, headers=headers)
    except (httpx.HTTPError, ValueError) as exc:
        raise AIProviderError(
            f"Could not reach the local AI endpoint ({type(exc).__name__}). "
            "Check the server address and port. In Docker, localhost is the container."
        ) from exc

    if response.is_redirect:
        raise AIProviderError(
            "the configured AI endpoint redirects /models; configure its canonical base URL"
        )
    if response.status_code < 200 or response.status_code >= 300:
        raise AIProviderError(
            f"The AI endpoint returned HTTP {response.status_code} for /models. "
            "Check the API root (usually ending in /v1) and the saved key."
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
        if (
            model_id
            and len(model_id) <= 512
            and model_id not in seen
            and not is_cloud_model(model_id)
        ):
            seen.add(model_id)
            model_ids.append(model_id)
    return sorted(model_ids, key=str.casefold)
