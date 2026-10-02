#!/usr/bin/env python3
"""Build the self-contained DoseHearth server executable."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _data_argument(source: Path, destination: str) -> str:
    separator = ";" if os.name == "nt" else ":"
    return f"{source}{separator}{destination}"


def pyinstaller_command(
    *,
    name: str,
    entrypoint: Path,
    output_dir: Path,
    work_dir: Path,
    web_dist: Path | None = None,
    icon: Path | None = None,
) -> list[str]:
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--name",
        name,
        "--distpath",
        str(output_dir),
        "--workpath",
        str(work_dir / name),
        "--specpath",
        str(work_dir),
        "--paths",
        str(REPO_ROOT / "server" / "src"),
    ]
    if web_dist is not None:
        migrations = REPO_ROOT / "server" / "src" / "dosehearth" / "migrations"
        command.extend(
            [
                "--collect-all",
                "uvicorn",
                # Windows has no system IANA database. ZoneInfo loads these
                # files dynamically, including during legacy schedule migration.
                "--collect-all",
                "tzdata",
                "--hidden-import",
                "dosehearth.api",
                "--add-data",
                _data_argument(web_dist, "dosehearth_web"),
                # Migration scripts are loaded from disk by Alembic rather than
                # imported, so PyInstaller cannot discover them and the packaged
                # server would start with no way to create its schema.
                "--add-data",
                _data_argument(migrations, "dosehearth/migrations"),
            ]
        )
    if icon is not None and icon.is_file():
        command.extend(["--icon", str(icon)])
    command.append(str(entrypoint))
    return command


def build(output_dir: Path, web_dist: Path, icon: Path | None) -> None:
    if not (web_dist / "index.html").is_file():
        raise FileNotFoundError(f"web build is missing {web_dist / 'index.html'}")

    output_dir = output_dir.resolve()
    work_dir = output_dir.parent / "pyinstaller-work"
    shutil.rmtree(output_dir, ignore_errors=True)
    shutil.rmtree(work_dir, ignore_errors=True)
    output_dir.mkdir(parents=True)
    work_dir.mkdir(parents=True)

    subprocess.run(
        pyinstaller_command(
            name="dosehearth-server",
            entrypoint=REPO_ROOT / "server" / "src" / "dosehearth" / "native.py",
            output_dir=output_dir,
            work_dir=work_dir,
            web_dist=web_dist,
            icon=icon,
        ),
        cwd=REPO_ROOT,
        check=True,
    )

    suffix = ".exe" if os.name == "nt" else ""
    expected = [output_dir / f"dosehearth-server{suffix}"]
    missing = [str(path) for path in expected if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"PyInstaller did not create: {', '.join(missing)}")
    for path in expected:
        path.chmod(0o755)
    shutil.rmtree(work_dir, ignore_errors=True)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--web-dist", type=Path, default=REPO_ROOT / "web" / "dist")
    parser.add_argument("--icon", type=Path)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    build(args.output_dir, args.web_dist.resolve(), args.icon.resolve() if args.icon else None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
