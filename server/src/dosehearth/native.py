"""Native server and desktop-controller entry point."""

from __future__ import annotations

import argparse
import json
import os
import platform
import sys
from pathlib import Path

from dosehearth import __version__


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


def doctor(data_dir: Path) -> dict[str, object]:
    initialize_layout(data_dir)
    probe = data_dir / ".write-test"
    probe.write_text("ok\n", encoding="utf-8")
    probe.unlink()
    return {
        "status": "ok",
        "version": __version__,
        "data_dir": str(data_dir),
        "platform": platform.system().lower(),
        "architecture": platform.machine().lower(),
    }


def serve(host: str, port: int, data_dir: Path) -> None:
    import uvicorn

    initialize_layout(data_dir)
    os.environ["DOSEHEARTH_DATA_DIR"] = str(data_dir)
    uvicorn.run(
        "dosehearth.api:app",
        host=host,
        port=port,
        log_level=os.getenv("DOSEHEARTH_LOG_LEVEL", "info").lower(),
        access_log=os.getenv("DOSEHEARTH_ACCESS_LOG", "false").lower() == "true",
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="dosehearth-server",
        description="DoseHearth self-hosted household server (administrative use only).",
    )
    parser.add_argument("--version", action="version", version=f"DoseHearth {__version__}")
    subparsers = parser.add_subparsers(dest="command")

    serve_parser = subparsers.add_parser("serve", help="run the household server")
    serve_parser.add_argument("--host", default=os.getenv("DOSEHEARTH_HOST", "127.0.0.1"))
    serve_parser.add_argument(
        "--port",
        type=int,
        default=int(os.getenv("DOSEHEARTH_PORT", "8765")),
    )
    serve_parser.add_argument("--data-dir", type=Path, default=default_data_dir())

    doctor_parser = subparsers.add_parser("doctor", help="verify the native runtime")
    doctor_parser.add_argument("--data-dir", type=Path, default=default_data_dir())

    tray_parser = subparsers.add_parser("tray", help="run the desktop tray controller")
    tray_parser.add_argument(
        "--url",
        default=os.getenv("DOSEHEARTH_ADMIN_URL", "http://127.0.0.1:8765"),
    )
    tray_parser.add_argument("--data-dir", type=Path, default=default_data_dir())
    arguments = list(sys.argv[1:] if argv is None else argv)
    return parser.parse_args(arguments or ["serve"])


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    command = args.command
    if command == "serve":
        if not 1 <= args.port <= 65535:
            raise SystemExit("port must be between 1 and 65535")
        serve(args.host, args.port, args.data_dir)
        return 0
    if command == "doctor":
        print(json.dumps(doctor(args.data_dir), sort_keys=True))
        return 0
    if command == "tray":
        from dosehearth.tray import run_tray

        run_tray(args.url, args.data_dir)
        return 0
    raise SystemExit(f"unknown command: {command}")


if __name__ == "__main__":
    raise SystemExit(main())
