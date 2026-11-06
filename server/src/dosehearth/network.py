"""Host-level network configuration for native DoseHearth deployments."""

from __future__ import annotations

import json
import os
import re
import socket
from contextlib import suppress
from ipaddress import ip_address
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from dosehearth.url_validation import normalize_http_url

_HOST_LABEL = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


class NetworkConfigurationError(RuntimeError):
    """Stored network configuration is invalid or unreadable."""


class NetworkConfig(BaseModel):
    """Persisted host networking policy.

    ``listen_mode`` decides where the server socket is opened. ``advertised_url``
    is deliberately separate: DNS, VPN DNS, reverse proxies, and TLS termination
    are discovery concerns and should not be inferred from a bind address.
    """

    model_config = ConfigDict(extra="forbid")

    schema_version: int = 1
    listen_mode: str = "local"
    listen_address: str | None = None
    port: int = Field(default=8765, ge=1, le=65535)
    advertised_url: str | None = None
    tls_certificate: str | None = None
    tls_private_key: str | None = None

    @field_validator("listen_mode")
    @classmethod
    def validate_listen_mode(cls, value: str) -> str:
        if value not in {"local", "all", "address"}:
            raise ValueError("listen_mode must be local, all, or address")
        return value

    @field_validator("listen_address", "tls_certificate", "tls_private_key")
    @classmethod
    def strip_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @field_validator("advertised_url")
    @classmethod
    def validate_advertised_url(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return normalize_http_url(
            value,
            field_name="advertised_url",
            allow_path=False,
        )

    @model_validator(mode="after")
    def validate_combination(self) -> NetworkConfig:
        if self.schema_version != 1:
            raise ValueError("unsupported network configuration schema_version")
        if self.listen_mode == "address":
            if not self.listen_address:
                raise ValueError("listen_address is required when listen_mode is address")
            _validate_bind_target(self.listen_address)
        elif self.listen_address is not None:
            raise ValueError("listen_address is only valid when listen_mode is address")
        if bool(self.tls_certificate) != bool(self.tls_private_key):
            raise ValueError("tls_certificate and tls_private_key must be configured together")
        return self

    @property
    def bind_host(self) -> str:
        if self.listen_mode == "local":
            return "127.0.0.1"
        if self.listen_mode == "all":
            return "0.0.0.0"
        assert self.listen_address is not None
        return self.listen_address

    @property
    def tls_enabled(self) -> bool:
        return bool(self.tls_certificate and self.tls_private_key)

    @property
    def browser_url(self) -> str:
        return runtime_browser_url(
            self,
            host=self.bind_host,
            port=self.port,
            tls_enabled=self.tls_enabled,
        )


def runtime_browser_url(
    config: NetworkConfig,
    *,
    host: str,
    port: int,
    tls_enabled: bool,
) -> str:
    """Return the client URL for the effective runtime endpoint.

    An explicitly advertised URL remains authoritative because it may point at
    DNS or a reverse proxy that intentionally differs from the bind socket. If
    no advertised URL is configured, process-level host, port, and TLS
    overrides must be reflected so launchers do not publish a stale endpoint.
    """

    if config.advertised_url:
        return config.advertised_url

    scheme = "https" if tls_enabled else "http"
    target = host
    if target == "0.0.0.0":
        target = "127.0.0.1"
    elif target == "::":
        target = "::1"
    if ":" in target and not target.startswith("["):
        target = f"[{target}]"
    return f"{scheme}://{target}:{port}"


def _validate_bind_target(value: str) -> None:
    """Accept an IP literal or a DNS hostname without requiring it to be online now."""

    try:
        ip_address(value)
    except ValueError:
        is_ip_address = False
    else:
        is_ip_address = True
    if is_ip_address:
        return

    candidate = value[:-1] if value.endswith(".") else value
    if not candidate or len(candidate) > 253:
        raise ValueError("listen_address is not a valid IP address or hostname")
    labels = candidate.split(".")
    if any(not _HOST_LABEL.fullmatch(label) for label in labels):
        raise ValueError("listen_address is not a valid IP address or hostname")


def network_config_path(data_dir: Path) -> Path:
    override = os.getenv("DOSEHEARTH_NETWORK_CONFIG")
    return Path(override).expanduser() if override else data_dir / "network.json"


def admin_url_file_path(data_dir: Path) -> Path:
    override = os.getenv("DOSEHEARTH_ADMIN_URL_FILE")
    return Path(override).expanduser() if override else data_dir / "admin-url.txt"


def publish_admin_url(
    data_dir: Path,
    config: NetworkConfig,
    *,
    host: str | None = None,
    port: int | None = None,
    tls_enabled: bool | None = None,
) -> Path:
    """Publish only the non-sensitive client URL for unprivileged launchers."""

    browser_url = runtime_browser_url(
        config,
        host=config.bind_host if host is None else host,
        port=config.port if port is None else port,
        tls_enabled=config.tls_enabled if tls_enabled is None else tls_enabled,
    )
    path = admin_url_file_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_text(browser_url + "\n", encoding="utf-8")
        os.replace(temporary, path)
        if os.name != "nt":
            path.chmod(0o644)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def load_network_config(data_dir: Path) -> NetworkConfig:
    path = network_config_path(data_dir)
    try:
        if not path.exists():
            return NetworkConfig()
        payload = json.loads(path.read_text(encoding="utf-8"))
        return NetworkConfig.model_validate(payload)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        raise NetworkConfigurationError(f"invalid network configuration at {path}: {exc}") from exc


def save_network_config(data_dir: Path, config: NetworkConfig) -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    path = network_config_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    owner = None
    if os.name != "nt":
        owner_source = path if path.exists() else data_dir
        stat = owner_source.stat()
        owner = (stat.st_uid, stat.st_gid)

    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    payload = config.model_dump(mode="json")
    try:
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(temporary, path)
        if owner is not None:
            current = path.stat()
            if (current.st_uid, current.st_gid) != owner:
                os.chown(path, *owner)
            path.chmod(0o640)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def ensure_network_config(data_dir: Path) -> NetworkConfig:
    config = load_network_config(data_dir)
    path = network_config_path(data_dir)
    if not path.exists():
        save_network_config(data_dir, config)
    return config


PHONE_ACCESS_DEFAULT_MARKER = "network-phone-access-default.v1"


def apply_phone_access_default(data_dir: Path) -> bool:
    """Open a fresh or untouched install to household phones, exactly once.

    Desktop installers exist so phones can reach the household server, yet the
    historical default only listened on loopback, which left every Android
    client unable to connect until someone found the network settings. This
    one-shot step switches a missing configuration, or one still byte-for-byte
    at the old loopback default, to listen on all interfaces. A marker records
    that the step ran, so a household that later chooses loopback-only again
    keeps that choice across restarts and upgrades. Returns True when the
    stored configuration changed.
    """

    marker = data_dir / PHONE_ACCESS_DEFAULT_MARKER
    if marker.exists():
        return False

    path = network_config_path(data_dir)
    changed = False
    if not path.exists():
        save_network_config(data_dir, NetworkConfig(listen_mode="all"))
        changed = True
    else:
        config = load_network_config(data_dir)
        if config == NetworkConfig():
            save_network_config(data_dir, config.model_copy(update={"listen_mode": "all"}))
            changed = True

    data_dir.mkdir(parents=True, exist_ok=True)
    marker.write_text("applied\n", encoding="utf-8")
    return changed


def detected_addresses() -> list[str]:
    """Best-effort address discovery without assuming a VPN vendor.

    The desktop controller has richer OS-native adapter discovery. This helper
    gives CLI/status output useful cross-platform without adding a native
    dependency such as psutil.
    """

    found: set[str] = set()
    with suppress(OSError):
        for family, _, _, _, sockaddr in socket.getaddrinfo(socket.gethostname(), None):
            if family in {socket.AF_INET, socket.AF_INET6}:
                address = sockaddr[0].split("%", 1)[0]
                if address not in {"127.0.0.1", "::1"}:
                    found.add(address)

    # Route probes do not send traffic; connect() on a UDP socket asks the OS
    # which source address it would use for that route.
    for family, destination in (
        (socket.AF_INET, ("192.0.2.1", 9)),
        (socket.AF_INET6, ("2001:db8::1", 9, 0, 0)),
    ):
        with suppress(OSError), socket.socket(family, socket.SOCK_DGRAM) as probe:
            probe.connect(destination)
            address = probe.getsockname()[0].split("%", 1)[0]
            if address not in {"127.0.0.1", "::1"}:
                found.add(address)
    return sorted(found)
