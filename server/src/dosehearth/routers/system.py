"""Manager-only, read-only server and household administration status.

Everything here reports state the server can already observe about itself. No
endpoint in this module changes host configuration, and none of them returns a
secret.

Host networking (listen policy, TLS material, advertised URL) is deliberately
*read-only* over HTTP. That configuration is written by an administrator on the
host — ``dosehearth network set`` under sudo, or the Windows controller behind a
UAC prompt — because moving the listening socket off loopback, or pointing TLS
at new key material, is a host security decision rather than a household one. A
browser session authenticated as a manager is not the same trust level as a
host administrator, so exposing a write path here would widen that boundary.
The web UI therefore shows the effective policy and explains where to change it.
"""

from __future__ import annotations

import os
import platform
import sys
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from dosehearth import __version__
from dosehearth.auth import RequireManager, session_lifetime
from dosehearth.db import get_db
from dosehearth.models import Household, Medication, Profile, Regimen
from dosehearth.network import (
    NetworkConfigurationError,
    detected_addresses,
    load_network_config,
    runtime_browser_url,
)
from dosehearth.throttle import (
    max_attempts_per_account,
    max_attempts_per_address,
    window,
)

router = APIRouter(prefix="/api/v1/system", tags=["system"])


class NetworkStatus(BaseModel):
    """Effective host networking, or why it could not be determined.

    ``available`` is false under deployments where the API process does not own
    the host network policy (Compose behind nginx, for example). The UI must
    say so rather than presenting defaults as though they were live values.
    """

    available: bool
    unavailable_reason: str | None = None
    managed_by: str = "host_administrator"
    listen_mode: str | None = None
    listen_address: str | None = None
    effective_host: str | None = None
    port: int | None = None
    advertised_url: str | None = None
    browser_url: str | None = None
    tls_enabled: bool | None = None
    # Only whether TLS material is configured, never the paths themselves: the
    # browser has no use for the host's filesystem layout.
    tls_certificate_configured: bool | None = None
    tls_private_key_configured: bool | None = None
    detected_addresses: list[str] = []


class RuntimeStatus(BaseModel):
    version: str
    platform: str
    architecture: str
    python_version: str
    deployment_mode: str
    packaged_runtime: bool
    serves_web_ui: bool
    database_backend: str
    auto_migrate: bool
    allowed_origins: list[str]


class SecurityPolicy(BaseModel):
    """Live authentication policy, as the server is actually enforcing it."""

    session_lifetime_hours: float
    login_max_attempts_per_account: int
    login_max_attempts_per_address: int
    login_window_minutes: float
    password_hash_algorithm: str
    transport_encrypted: bool


class HouseholdSummary(BaseModel):
    name: str
    default_timezone: str
    default_locale: str
    created_at: datetime
    profile_count: int
    active_profile_count: int
    medication_count: int
    active_regimen_count: int
    push_relay_enabled: bool


class ServerStatus(BaseModel):
    runtime: RuntimeStatus
    network: NetworkStatus
    security: SecurityPolicy
    household: HouseholdSummary


def _data_dir() -> Path | None:
    """The installed data directory, when this process was told about one.

    ``native.serve()`` exports DOSEHEARTH_DATA_DIR before starting uvicorn, so
    the packaged single-household runtime can answer network questions about
    itself. Other deployments do not set it and must degrade honestly.
    """

    configured = os.getenv("DOSEHEARTH_DATA_DIR")
    if not configured:
        return None
    path = Path(configured).expanduser()
    return path if path.is_dir() else None


def _network_status() -> NetworkStatus:
    data_dir = _data_dir()
    if data_dir is None:
        return NetworkStatus(
            available=False,
            unavailable_reason=(
                "This server process does not manage host networking. The listening "
                "address, TLS termination, and public URL are controlled by the "
                "surrounding deployment (for example nginx or a reverse proxy under "
                "Docker Compose)."
            ),
            managed_by="deployment",
            detected_addresses=detected_addresses(),
        )

    try:
        config = load_network_config(data_dir)
    except NetworkConfigurationError as exc:
        return NetworkStatus(
            available=False,
            unavailable_reason=str(exc),
            detected_addresses=detected_addresses(),
        )

    # Report what this process is really doing, not only what is stored: the
    # host operator may have started it with --host/--port or the documented
    # environment overrides.
    host = os.getenv("DOSEHEARTH_HOST") or config.bind_host
    env_port = os.getenv("DOSEHEARTH_PORT")
    port = config.port
    if env_port:
        try:
            port = int(env_port)
        except ValueError:
            port = config.port

    certificate = os.getenv("DOSEHEARTH_TLS_CERTIFICATE") or config.tls_certificate
    private_key = os.getenv("DOSEHEARTH_TLS_PRIVATE_KEY") or config.tls_private_key
    tls_enabled = bool(certificate and private_key)

    return NetworkStatus(
        available=True,
        listen_mode=config.listen_mode,
        listen_address=config.listen_address,
        effective_host=host,
        port=port,
        advertised_url=config.advertised_url,
        browser_url=runtime_browser_url(
            config,
            host=host,
            port=port,
            tls_enabled=tls_enabled,
        ),
        tls_enabled=tls_enabled,
        tls_certificate_configured=bool(certificate),
        tls_private_key_configured=bool(private_key),
        detected_addresses=detected_addresses(),
    )


def _runtime_status(session: Session) -> RuntimeStatus:
    backend = session.get_bind().dialect.name
    raw_origins = os.getenv("DOSEHEARTH_ALLOWED_ORIGINS", "https://localhost")
    return RuntimeStatus(
        version=__version__,
        platform=platform.system().lower(),
        architecture=platform.machine().lower(),
        python_version=platform.python_version(),
        deployment_mode=os.getenv("DOSEHEARTH_DEPLOYMENT_MODE", "single_household"),
        packaged_runtime=hasattr(sys, "_MEIPASS"),
        serves_web_ui=bool(os.getenv("DOSEHEARTH_WEB_ROOT")) or hasattr(sys, "_MEIPASS"),
        database_backend=backend,
        auto_migrate=os.getenv("DOSEHEARTH_AUTO_MIGRATE", "true").lower() != "false",
        allowed_origins=[origin.strip() for origin in raw_origins.split(",") if origin.strip()],
    )


def _security_policy(network: NetworkStatus) -> SecurityPolicy:
    return SecurityPolicy(
        session_lifetime_hours=session_lifetime().total_seconds() / 3600,
        login_max_attempts_per_account=max_attempts_per_account(),
        login_max_attempts_per_address=max_attempts_per_address(),
        login_window_minutes=window().total_seconds() / 60,
        password_hash_algorithm="scrypt",
        transport_encrypted=bool(network.tls_enabled),
    )


def _household_summary(session: Session, household_id) -> HouseholdSummary:
    household = session.get(Household, household_id)
    assert household is not None

    def count(statement) -> int:
        return session.scalar(statement) or 0

    return HouseholdSummary(
        name=household.name,
        default_timezone=household.default_timezone,
        default_locale=household.default_locale,
        created_at=household.created_at,
        profile_count=count(
            select(func.count(Profile.id)).where(Profile.household_id == household_id)
        ),
        active_profile_count=count(
            select(func.count(Profile.id)).where(
                Profile.household_id == household_id,
                Profile.archived_at.is_(None),
            )
        ),
        medication_count=count(
            select(func.count(Medication.id)).where(Medication.household_id == household_id)
        ),
        active_regimen_count=count(
            select(func.count(Regimen.id)).where(
                Regimen.household_id == household_id,
                Regimen.status == "active",
            )
        ),
        push_relay_enabled=household.push_relay_enabled,
    )


@router.get("/server-status", response_model=ServerStatus)
def server_status(
    principal: RequireManager,
    session: Session = Depends(get_db),
) -> ServerStatus:
    """Read-only administration status for the settings control centre."""

    network = _network_status()
    return ServerStatus(
        runtime=_runtime_status(session),
        network=network,
        security=_security_policy(network),
        household=_household_summary(session, principal.household_id),
    )
