"""Authenticated opaque relay API used by hosted and self-hosted deployments."""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, Protocol
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field, model_validator

from dosehearth_relay import __version__
from dosehearth_relay.fcm import FcmSender, ProviderTokenInvalid
from dosehearth_relay.store import RelayRateLimited, RelayStore


class PushSender(Protocol):
    def send(self, platform: str, provider_token: str, wake_event_id: str) -> None: ...

    def close(self) -> None: ...


def _decode_key(value: str) -> bytes:
    try:
        padded = value.strip() + "=" * (-len(value.strip()) % 4)
        key = base64.urlsafe_b64decode(padded)
    except Exception as exc:
        raise RuntimeError("DOSEHEARTH_RELAY_MASTER_KEY must be URL-safe base64") from exc
    if len(key) != 32:
        raise RuntimeError("DOSEHEARTH_RELAY_MASTER_KEY must encode exactly 32 bytes")
    return key


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class RelaySettings:
    database_path: Path
    master_key: bytes
    client_token_hashes: frozenset[str]
    service_account_file: Path
    requests_per_minute: int = 120
    subscription_retention_days: int = 180

    @classmethod
    def from_environment(cls) -> RelaySettings:
        raw_tokens = os.getenv("DOSEHEARTH_RELAY_CLIENT_TOKENS", "")
        tokens = [item.strip() for item in raw_tokens.split(",") if item.strip()]
        if not tokens or any(len(item) < 24 for item in tokens):
            raise RuntimeError(
                "DOSEHEARTH_RELAY_CLIENT_TOKENS must contain strong comma-separated tokens"
            )
        account = os.getenv("DOSEHEARTH_RELAY_FIREBASE_SERVICE_ACCOUNT_FILE", "").strip()
        if not account or not Path(account).is_file():
            raise RuntimeError("Firebase service-account file is required")
        requests_per_minute = int(os.getenv("DOSEHEARTH_RELAY_REQUESTS_PER_MINUTE", "120"))
        retention_days = int(os.getenv("DOSEHEARTH_RELAY_SUBSCRIPTION_RETENTION_DAYS", "180"))
        if not 1 <= retention_days <= 3650:
            raise RuntimeError("relay subscription retention must be 1 to 3650 days")
        return cls(
            database_path=Path(
                os.getenv(
                    "DOSEHEARTH_RELAY_DATABASE",
                    "/var/lib/dosehearth-relay/relay.sqlite3",
                )
            ),
            master_key=_decode_key(os.getenv("DOSEHEARTH_RELAY_MASTER_KEY", "")),
            client_token_hashes=frozenset(_token_hash(item) for item in tokens),
            service_account_file=Path(account),
            requests_per_minute=requests_per_minute,
            subscription_retention_days=retention_days,
        )


class RelayRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation: Literal["register", "wake", "unregister"]
    platform: Literal["android", "ios"] | None = None
    provider_token: str | None = Field(default=None, min_length=16, max_length=8192)
    subscription_handle: str | None = Field(
        default=None,
        min_length=16,
        max_length=512,
        pattern=r"^[A-Za-z0-9_-]+$",
    )
    wake_event_id: UUID | None = None

    @model_validator(mode="after")
    def _operation_fields(self) -> RelayRequest:
        if self.operation == "register" and not (self.platform and self.provider_token):
            raise ValueError("register requires platform and provider_token")
        if self.operation == "register" and (self.subscription_handle or self.wake_event_id):
            raise ValueError("register accepts only platform and provider_token")
        if self.operation == "wake" and not (self.subscription_handle and self.wake_event_id):
            raise ValueError("wake requires subscription_handle and wake_event_id")
        if self.operation == "wake" and (self.platform or self.provider_token):
            raise ValueError("wake accepts only opaque identifiers")
        if self.operation == "unregister" and not self.subscription_handle:
            raise ValueError("unregister requires subscription_handle")
        if self.operation == "unregister" and (
            self.platform or self.provider_token or self.wake_event_id
        ):
            raise ValueError("unregister accepts only subscription_handle")
        return self


def create_app(
    *,
    settings: RelaySettings | None = None,
    sender: PushSender | None = None,
    store: RelayStore | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        resolved = settings or RelaySettings.from_environment()
        application.state.settings = resolved
        application.state.store = store or RelayStore(
            resolved.database_path,
            resolved.master_key,
            requests_per_minute=resolved.requests_per_minute,
        )
        application.state.sender = sender or FcmSender(resolved.service_account_file)
        application.state.store.prune(
            older_than=datetime.now(UTC) - timedelta(days=resolved.subscription_retention_days)
        )
        try:
            yield
        finally:
            application.state.sender.close()

    application = FastAPI(
        title="DoseHearth Opaque Push Relay",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    @application.middleware("http")
    async def harden_response(request, call_next: Callable):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    def client_id(authorization: str | None) -> str:
        scheme, _, token = (authorization or "").partition(" ")
        candidate = token.strip()
        digest = _token_hash(candidate) if candidate else ""
        allowed: frozenset[str] = application.state.settings.client_token_hashes
        if scheme.lower() != "bearer" or not any(
            secrets.compare_digest(digest, expected) for expected in allowed
        ):
            raise HTTPException(status_code=401, detail="authentication required")
        return digest

    @application.get("/healthz")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @application.post("/v1/relay")
    def relay(
        payload: RelayRequest,
        response: Response,
        authorization: str | None = Header(default=None),
    ):
        owner = client_id(authorization)
        relay_store: RelayStore = application.state.store
        # Retention is enforced here, not just once at process startup: a
        # long-running relay never otherwise revisits it, which would leave
        # encrypted provider tokens for unused subscriptions stored past
        # subscription_retention_days until the container happens to
        # restart. prune() is a single indexed DELETE, no costlier than the
        # per-request cleanup check_rate_limit already does below.
        relay_store.prune(
            older_than=datetime.now(UTC)
            - timedelta(days=application.state.settings.subscription_retention_days)
        )
        try:
            relay_store.check_rate_limit(owner)
        except RelayRateLimited as exc:
            raise HTTPException(
                status_code=429,
                detail="relay request rate exceeded",
                headers={"Retry-After": "60"},
            ) from exc

        if payload.operation == "register":
            assert payload.platform is not None and payload.provider_token is not None
            handle = relay_store.register(owner, payload.platform, payload.provider_token)
            return {"subscription_handle": handle}

        assert payload.subscription_handle is not None
        if payload.operation == "unregister":
            relay_store.unregister(owner, payload.subscription_handle)
            response.status_code = status.HTTP_204_NO_CONTENT
            return response

        found = relay_store.provider(owner, payload.subscription_handle)
        if found is None:
            raise HTTPException(status_code=404, detail="subscription not found")
        platform, provider_token = found
        assert payload.wake_event_id is not None
        try:
            application.state.sender.send(
                platform,
                provider_token,
                str(payload.wake_event_id),
            )
        except ProviderTokenInvalid as exc:
            relay_store.unregister(owner, payload.subscription_handle)
            raise HTTPException(status_code=410, detail="subscription expired") from exc
        response.status_code = status.HTTP_204_NO_CONTENT
        return response

    return application


app = create_app()
