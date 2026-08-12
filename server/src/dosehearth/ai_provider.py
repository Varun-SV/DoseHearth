"""OpenAI-compatible provider configuration and discovery helpers.

This module performs no medication interpretation. It only validates the
operator-controlled endpoint and can query its model catalogue. Document
intelligence remains a separate, human-reviewed pipeline.
"""

from __future__ import annotations

import httpx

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

    url = f"{normalize_base_url(base_url)}/models"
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
