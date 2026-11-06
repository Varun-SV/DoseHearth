"""Native server entry point for the Docker-free single-household runtime."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import platform
import sys
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy.orm import Session

from dosehearth import __version__, runtime_state
from dosehearth.network import (
    NetworkConfig,
    NetworkConfigurationError,
    apply_phone_access_default,
    detected_addresses,
    ensure_network_config,
    load_network_config,
    network_config_path,
    publish_admin_url,
    runtime_browser_url,
    save_network_config,
)
from dosehearth.secrets import ensure_master_key_file, native_pre_upgrade_passphrase


def default_data_dir() -> Path:
    override = os.getenv("DOSEHEARTH_DATA_DIR")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        return Path(os.getenv("PROGRAMDATA", "C:/ProgramData")) / "DoseHearth"
    if platform.system() == "Darwin":
        return Path("/Library/Application Support/DoseHearth")
    return Path("/var/lib/dosehearth")


def _phone_access_by_default() -> bool:
    """Whether this runtime should open itself to household phones by default.

    The Windows MSI ships firewall rules limited to Private networks and
    Tailscale, so listening on all interfaces there is what makes phones work
    out of the box. Other platforms keep the loopback default unless an
    operator opts in with DOSEHEARTH_PHONE_ACCESS_DEFAULT=true.
    """

    configured = os.getenv("DOSEHEARTH_PHONE_ACCESS_DEFAULT")
    if configured is not None:
        return configured.strip().lower() in {"1", "true", "yes", "on"}
    return os.name == "nt"


def initialize_layout(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    for child in ("backups", "documents", "logs", "models"):
        (data_dir / child).mkdir(exist_ok=True)
    key_path = ensure_master_key_file(data_dir)
    os.environ.setdefault("DOSEHEARTH_MASTER_KEY_FILE", str(key_path))
    if _phone_access_by_default():
        apply_phone_access_default(data_dir)
    ensure_network_config(data_dir)
    marker = data_dir / "runtime.json"
    if not marker.exists():
        marker.write_text(
            json.dumps(
                {
                    "product": "DoseHearth",
                    "version": __version__,
                    "medical_capability": "administrative_only",
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )


def _effective_network(
    data_dir: Path,
    *,
    host_override: str | None = None,
    port_override: int | None = None,
) -> tuple[NetworkConfig, str, int, str | None, str | None]:
    config = load_network_config(data_dir)
    host = host_override or os.getenv("DOSEHEARTH_HOST") or config.bind_host
    env_port = os.getenv("DOSEHEARTH_PORT")
    if port_override is not None:
        port = port_override
    elif env_port:
        try:
            port = int(env_port)
        except ValueError:
            raise SystemExit("DOSEHEARTH_PORT must be an integer") from None
    else:
        port = config.port

    cert = os.getenv("DOSEHEARTH_TLS_CERTIFICATE") or config.tls_certificate
    key = os.getenv("DOSEHEARTH_TLS_PRIVATE_KEY") or config.tls_private_key
    if bool(cert) != bool(key):
        raise SystemExit("TLS certificate and private key must be configured together")
    if cert and not Path(cert).expanduser().is_file():
        raise SystemExit(f"TLS certificate does not exist: {cert}")
    if key and not Path(key).expanduser().is_file():
        raise SystemExit(f"TLS private key does not exist: {key}")
    return config, host, port, cert, key


def doctor(data_dir: Path) -> dict[str, object]:
    initialize_layout(data_dir)
    probe = data_dir / ".write-test"
    probe.write_text("ok\n", encoding="utf-8")
    probe.unlink()
    config, host, port, cert, _ = _effective_network(data_dir)
    browser_url = runtime_browser_url(
        config,
        host=host,
        port=port,
        tls_enabled=bool(cert),
    )
    return {
        "status": "ok",
        "version": __version__,
        "data_dir": str(data_dir),
        "platform": platform.system().lower(),
        "architecture": platform.machine().lower(),
        "network": {
            "listen_mode": config.listen_mode,
            "listen_address": config.listen_address,
            "effective_host": host,
            "port": port,
            "advertised_url": config.advertised_url,
            "browser_url": browser_url,
            "tls_enabled": bool(cert),
            "detected_addresses": detected_addresses(),
        },
    }


def serve(
    data_dir: Path,
    *,
    host_override: str | None = None,
    port_override: int | None = None,
) -> None:
    import uvicorn

    initialize_layout(data_dir)
    # Marks this process as a Docker-free native runtime. Automatic schema
    # upgrades may use the host-owned master key to encrypt a local rollback
    # snapshot when no portable backup passphrase has been configured yet.
    os.environ["DOSEHEARTH_NATIVE_RUNTIME"] = "true"
    os.environ["DOSEHEARTH_DATA_DIR"] = str(data_dir)
    # dosehearth.db resolves the embedded SQLite path from DOSEHEARTH_STATE_DIR.
    # Without this the database would land in the invoking user's home
    # directory instead of the installed data directory.
    os.environ.setdefault("DOSEHEARTH_STATE_DIR", str(data_dir))
    config, host, port, cert, key = _effective_network(
        data_dir,
        host_override=host_override,
        port_override=port_override,
    )
    if not 1 <= port <= 65535:
        raise SystemExit("port must be between 1 and 65535")

    # Keep the resolved endpoint visible only while this native server is
    # running. The state lives in a dedicated package module so PyInstaller's
    # ``__main__`` entrypoint and ``dosehearth.routers.system`` share it.
    with runtime_state.active_runtime_network(
        (host, port),
        tls_enabled=bool(cert),
        advertised_url=config.advertised_url,
    ):
        publish_admin_url(
            data_dir,
            config,
            host=host,
            port=port,
            tls_enabled=bool(cert),
        )
        uvicorn.run(
            "dosehearth.api:app",
            host=host,
            port=port,
            log_level=os.getenv("DOSEHEARTH_LOG_LEVEL", "info").lower(),
            access_log=os.getenv("DOSEHEARTH_ACCESS_LOG", "false").lower() == "true",
            ssl_certfile=str(Path(cert).expanduser()) if cert else None,
            ssl_keyfile=str(Path(key).expanduser()) if key else None,
        )


def _network_set(args: argparse.Namespace) -> dict[str, object]:
    initialize_layout(args.data_dir)
    current = load_network_config(args.data_dir)

    if args.clear_tls and (
        args.tls_certificate is not None or args.tls_private_key is not None
    ):
        raise SystemExit("--clear-tls cannot be combined with TLS certificate/key options")

    if args.listen_mode == "address":
        listen_address = args.listen_address
        if listen_address is None and current.listen_mode == "address":
            listen_address = current.listen_address
    else:
        if args.listen_address is not None:
            raise SystemExit("--listen-address can only be used with --listen-mode address")
        # A loopback/all-interface policy has no specific address. Clearing this
        # prevents a stale stored address from making the resulting model invalid.
        listen_address = None

    advertised_url = (
        None
        if args.clear_advertised_url
        else current.advertised_url
        if args.advertised_url is None
        else args.advertised_url
    )

    tls_option_supplied = (
        args.tls_certificate is not None or args.tls_private_key is not None
    )
    if args.clear_tls:
        tls_certificate = None
        tls_private_key = None
    elif tls_option_supplied:
        if not args.tls_certificate or not args.tls_private_key:
            raise SystemExit(
                "TLS certificate and private key must be supplied together; "
                "use --clear-tls to remove both"
            )
        tls_certificate = args.tls_certificate
        tls_private_key = args.tls_private_key
    else:
        tls_certificate = current.tls_certificate
        tls_private_key = current.tls_private_key

    try:
        config = NetworkConfig(
            listen_mode=args.listen_mode,
            listen_address=listen_address,
            port=current.port if args.port is None else args.port,
            advertised_url=advertised_url,
            tls_certificate=tls_certificate,
            tls_private_key=tls_private_key,
        )
    except ValidationError as exc:
        details = "; ".join(str(error["msg"]) for error in exc.errors())
        raise SystemExit(f"invalid network configuration: {details}") from None
    path = save_network_config(args.data_dir, config)
    return {
        "status": "saved",
        "path": str(path),
        "restart_required": True,
        "config": config.model_dump(mode="json"),
        "browser_url": config.browser_url,
        "detected_addresses": detected_addresses(),
    }


def _network_show(data_dir: Path) -> dict[str, object]:
    config = load_network_config(data_dir)
    return {
        "path": str(network_config_path(data_dir)),
        "config": config.model_dump(mode="json"),
        "browser_url": config.browser_url,
        "detected_addresses": detected_addresses(),
    }


def _prepare_data_environment(data_dir: Path) -> None:
    initialize_layout(data_dir)
    os.environ["DOSEHEARTH_DATA_DIR"] = str(data_dir)
    os.environ["DOSEHEARTH_STATE_DIR"] = str(data_dir)
    os.environ["DOSEHEARTH_MASTER_KEY_FILE"] = str(data_dir / "master.key")


def _backup_passphrase(path: Path | None) -> str:
    if path is not None:
        if os.name != "nt" and path.stat().st_mode & 0o077:
            raise SystemExit("backup passphrase file must not be accessible by other users")
        value = path.read_text(encoding="utf-8").rstrip("\r\n")
    else:
        value = os.getenv("DOSEHEARTH_BACKUP_PASSPHRASE", "")
        if not value and sys.stdin.isatty():
            value = getpass.getpass("Backup recovery passphrase: ")
    if len(value) < 16:
        raise SystemExit(
            "provide a backup passphrase of at least 16 characters through "
            "--passphrase-file or DOSEHEARTH_BACKUP_PASSPHRASE"
        )
    return value


def _backup_create(args: argparse.Namespace) -> dict[str, object]:
    _prepare_data_environment(args.data_dir)
    from dosehearth.backup import backup_filename, create_verified_backup
    from dosehearth.db import get_engine
    from dosehearth.migrate import verify_current

    engine = get_engine()
    verify_current(engine)
    output = args.output or (args.data_dir / "backups" / backup_filename())
    artifact = create_verified_backup(
        engine, output, _backup_passphrase(args.passphrase_file)
    )
    return {
        "status": "verified",
        "path": str(artifact.path),
        "sha256": artifact.sha256,
        "size_bytes": artifact.size_bytes,
        "schema_revision": artifact.schema_revision,
        "restore_verified_at": artifact.restore_verified_at.isoformat(),
    }


def _backup_verify(args: argparse.Namespace) -> dict[str, object]:
    _prepare_data_environment(args.data_dir)
    from dosehearth.backup import verify_backup
    from dosehearth.db import get_engine

    verified_at = verify_backup(
        args.backup_file,
        _backup_passphrase(args.passphrase_file),
        get_engine(),
    )
    return {
        "status": "verified",
        "path": str(args.backup_file),
        "verified_at": verified_at.isoformat(),
    }


def _restore(args: argparse.Namespace) -> dict[str, object]:
    if args.confirm_replace != "RESTORE":
        raise SystemExit("restore requires --confirm-replace RESTORE")
    _prepare_data_environment(args.data_dir)
    from dosehearth.backup import restore_sqlite_backup

    passphrase = (
        native_pre_upgrade_passphrase()
        if args.use_native_pre_upgrade_key
        else _backup_passphrase(args.passphrase_file)
    )
    recovery = restore_sqlite_backup(
        args.backup_file,
        passphrase,
        target_database=args.data_dir / "dosehearth.sqlite3",
        target_documents=args.data_dir / "documents",
        target_master_key=args.data_dir / "master.key",
    )
    return {
        "status": "restored",
        "path": str(args.backup_file),
        "previous_database": str(recovery),
        "restart_required": True,
    }


def _tenant_initial_password(path: Path | None) -> str:
    if path is not None:
        if os.name != "nt" and path.stat().st_mode & 0o077:
            raise SystemExit("tenant password file must not be accessible by other users")
        value = path.read_text(encoding="utf-8").rstrip("\r\n")
    elif sys.stdin.isatty():
        value = getpass.getpass("Initial manager password: ")
        confirmation = getpass.getpass("Confirm initial manager password: ")
        if value != confirmation:
            raise SystemExit("initial manager passwords did not match")
    else:
        raise SystemExit("non-interactive tenant provisioning requires --password-file")
    if len(value) < 12 or len(value) > 256:
        raise SystemExit("initial manager password must contain 12 to 256 characters")
    return value


def _tenant_create(args: argparse.Namespace) -> dict[str, object]:
    from dosehearth.db import get_migration_engine
    from dosehearth.migrate import verify_current
    from dosehearth.provisioning import ProvisioningError, provision_household
    from dosehearth.schemas import SetupRequest
    from dosehearth.tenancy import deployment_mode

    if deployment_mode() != "multi_household":
        raise SystemExit("tenant provisioning requires DOSEHEARTH_DEPLOYMENT_MODE=multi_household")
    if not os.getenv("DOSEHEARTH_MIGRATION_DATABASE_URL", "").strip():
        raise SystemExit("tenant provisioning requires DOSEHEARTH_MIGRATION_DATABASE_URL")
    engine = get_migration_engine()
    if engine.dialect.name != "postgresql":
        raise SystemExit("multi-household tenant provisioning requires PostgreSQL")
    verify_current(engine)
    try:
        validated = SetupRequest(
            household_name=args.name,
            household_slug=args.slug,
            default_timezone=args.timezone,
            manager_login_name=args.manager_login,
            manager_display_name=args.manager_name,
            manager_password=_tenant_initial_password(args.password_file),
        )
    except ValidationError as exc:
        details = "; ".join(str(error["msg"]) for error in exc.errors())
        raise SystemExit(f"invalid tenant configuration: {details}") from None

    try:
        with Session(engine, expire_on_commit=False) as session, session.begin():
            created = provision_household(
                session,
                household_name=validated.household_name,
                slug=validated.household_slug,
                default_timezone=validated.default_timezone,
                manager_login_name=validated.manager_login_name,
                manager_display_name=validated.manager_display_name,
                manager_password=validated.manager_password,
                require_password_change=True,
            )
    except ProvisioningError as exc:
        raise SystemExit(f"tenant provisioning failed: {exc}") from None
    return {
        "status": "created",
        "household_id": str(created.household_id),
        "household_slug": created.household_slug,
        "manager_account_id": str(created.manager_account_id),
        "manager_login_name": validated.manager_login_name,
        "password_change_required": True,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="dosehearth-server",
        description="DoseHearth self-hosted household server (administrative use only).",
    )
    parser.add_argument("--version", action="version", version=f"DoseHearth {__version__}")
    subparsers = parser.add_subparsers(dest="command")

    serve_parser = subparsers.add_parser("serve", help="run the household server")
    serve_parser.add_argument(
        "--host",
        default=None,
        help="override the stored bind target for this process",
    )
    serve_parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="override the stored port for this process",
    )
    serve_parser.add_argument("--data-dir", type=Path, default=default_data_dir())

    doctor_parser = subparsers.add_parser("doctor", help="verify the native runtime")
    doctor_parser.add_argument("--data-dir", type=Path, default=default_data_dir())

    network_parser = subparsers.add_parser(
        "network",
        help="inspect or change host-level network configuration",
    )
    network_subparsers = network_parser.add_subparsers(dest="network_command")

    show_parser = network_subparsers.add_parser("show", help="show stored network configuration")
    show_parser.add_argument("--data-dir", type=Path, default=default_data_dir())

    url_parser = network_subparsers.add_parser("url", help="print the preferred browser/client URL")
    url_parser.add_argument("--data-dir", type=Path, default=default_data_dir())

    set_parser = network_subparsers.add_parser(
        "set",
        help="update stored network configuration; omitted values are preserved",
    )
    set_parser.add_argument("--data-dir", type=Path, default=default_data_dir())
    set_parser.add_argument(
        "--listen-mode",
        choices=["local", "all", "address"],
        required=True,
        help="local=loopback only, all=all interfaces, address=specific IP or hostname",
    )
    set_parser.add_argument(
        "--listen-address",
        help="specific bind target for address mode; preserves the current address when possible",
    )
    set_parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="listen port; preserves the current port when omitted",
    )
    advertised_group = set_parser.add_mutually_exclusive_group()
    advertised_group.add_argument(
        "--advertised-url",
        help="set the client-facing root URL; preserves the current URL when omitted",
    )
    advertised_group.add_argument(
        "--clear-advertised-url",
        action="store_true",
        help="remove the stored advertised URL",
    )
    set_parser.add_argument(
        "--tls-certificate",
        help="replace the TLS certificate path; must be supplied with --tls-private-key",
    )
    set_parser.add_argument(
        "--tls-private-key",
        help="replace the TLS private-key path; must be supplied with --tls-certificate",
    )
    set_parser.add_argument(
        "--clear-tls",
        action="store_true",
        help="remove the stored TLS certificate/private-key pair",
    )

    backup_parser = subparsers.add_parser(
        "backup", help="create or verify an encrypted, restorable backup"
    )
    backup_subparsers = backup_parser.add_subparsers(dest="backup_command")
    backup_create = backup_subparsers.add_parser(
        "create", help="create and test an encrypted backup"
    )
    backup_create.add_argument("--data-dir", type=Path, default=default_data_dir())
    backup_create.add_argument("--output", type=Path)
    backup_create.add_argument("--passphrase-file", type=Path)
    backup_verify = backup_subparsers.add_parser(
        "verify", help="test a backup by restoring it into a disposable database"
    )
    backup_verify.add_argument("backup_file", type=Path)
    backup_verify.add_argument("--data-dir", type=Path, default=default_data_dir())
    backup_verify.add_argument("--passphrase-file", type=Path)

    restore_parser = subparsers.add_parser(
        "restore", help="replace an offline native SQLite installation from a verified backup"
    )
    restore_parser.add_argument("backup_file", type=Path)
    restore_parser.add_argument("--data-dir", type=Path, default=default_data_dir())
    restore_recovery = restore_parser.add_mutually_exclusive_group()
    restore_recovery.add_argument("--passphrase-file", type=Path)
    restore_recovery.add_argument(
        "--use-native-pre-upgrade-key",
        action="store_true",
        help=(
            "derive the same local-only key used by automatic native pre-upgrade snapshots; "
            "valid only on the installation that created the snapshot"
        ),
    )
    restore_parser.add_argument("--confirm-replace", required=True)

    tenant_parser = subparsers.add_parser(
        "tenant", help="provision a household in supervised multi-household mode"
    )
    tenant_subparsers = tenant_parser.add_subparsers(dest="tenant_command")
    tenant_create = tenant_subparsers.add_parser(
        "create", help="create an isolated tenant and initial manager"
    )
    tenant_create.add_argument("--name", required=True)
    tenant_create.add_argument("--slug")
    tenant_create.add_argument("--timezone", default="UTC")
    tenant_create.add_argument("--manager-login", required=True)
    tenant_create.add_argument("--manager-name", required=True)
    tenant_create.add_argument("--password-file", type=Path)

    arguments = list(sys.argv[1:] if argv is None else argv)
    return parser.parse_args(arguments or ["serve"])


def main(argv: list[str] | None = None) -> int:
    try:
        args = parse_args(argv)
        command = args.command
        if command == "serve":
            serve(args.data_dir, host_override=args.host, port_override=args.port)
            return 0
        if command == "doctor":
            print(json.dumps(doctor(args.data_dir), sort_keys=True))
            return 0
        if command == "network":
            if args.network_command == "show":
                print(json.dumps(_network_show(args.data_dir), sort_keys=True))
                return 0
            if args.network_command == "url":
                print(load_network_config(args.data_dir).browser_url)
                return 0
            if args.network_command == "set":
                print(json.dumps(_network_set(args), sort_keys=True))
                return 0
            raise SystemExit("network requires show, url, or set")
        if command == "backup":
            if args.backup_command == "create":
                print(json.dumps(_backup_create(args), sort_keys=True))
                return 0
            if args.backup_command == "verify":
                print(json.dumps(_backup_verify(args), sort_keys=True))
                return 0
            raise SystemExit("backup requires create or verify")
        if command == "restore":
            print(json.dumps(_restore(args), sort_keys=True))
            return 0
        if command == "tenant":
            if args.tenant_command == "create":
                print(json.dumps(_tenant_create(args), sort_keys=True))
                return 0
            raise SystemExit("tenant requires create")
        raise SystemExit(f"unknown command: {command}")
    except NetworkConfigurationError as exc:
        raise SystemExit(f"DoseHearth network error: {exc}") from None


if __name__ == "__main__":
    raise SystemExit(main())
