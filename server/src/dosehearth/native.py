"""Native server entry point for the Docker-free single-household runtime."""

from __future__ import annotations

import argparse
import json
import os
import platform
import sys
from pathlib import Path

from pydantic import ValidationError

from dosehearth import __version__, runtime_state
from dosehearth.network import (
    NetworkConfig,
    NetworkConfigurationError,
    detected_addresses,
    ensure_network_config,
    load_network_config,
    network_config_path,
    publish_admin_url,
    runtime_browser_url,
    save_network_config,
)


def default_data_dir() -> Path:
    override = os.getenv("DOSEHEARTH_DATA_DIR")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        return Path(os.getenv("PROGRAMDATA", "C:/ProgramData")) / "DoseHearth"
    if platform.system() == "Darwin":
        return Path("/Library/Application Support/DoseHearth")
    return Path("/var/lib/dosehearth")


def initialize_layout(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    for child in ("backups", "documents", "logs", "models"):
        (data_dir / child).mkdir(exist_ok=True)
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
        raise SystemExit(f"unknown command: {command}")
    except NetworkConfigurationError as exc:
        raise SystemExit(f"DoseHearth network error: {exc}") from None


if __name__ == "__main__":
    raise SystemExit(main())
