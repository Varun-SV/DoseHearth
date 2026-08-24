#!/usr/bin/env python3
"""Build checksummed, platform-labelled DoseHearth Docker setup bundles."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import re
import shutil
import subprocess
import tarfile
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = REPO_ROOT / "dist" / "setup"


@dataclass(frozen=True)
class Target:
    name: str
    family: str
    archive: str


TARGETS = {
    "linux-x86_64": Target("linux-x86_64", "posix", "tar.gz"),
    "linux-aarch64": Target("linux-aarch64", "posix", "tar.gz"),
    "macos-x86_64": Target("macos-x86_64", "posix", "tar.gz"),
    "macos-arm64": Target("macos-arm64", "posix", "tar.gz"),
    "windows-x86_64": Target("windows-x86_64", "windows", "zip"),
}

ROOT_PAYLOAD_FILES = {
    ".env.example",
    "compose.yaml",
    "LICENSE.md",
    "README.md",
}
PAYLOAD_PREFIXES = ("db/", "deploy/", "relay/", "server/", "web/")
FORBIDDEN_PARTS = {
    ".git",
    ".pytest_cache",
    ".ruff_cache",
    "__pycache__",
    "dist",
    "node_modules",
    "site",
}


def validate_version(version: str) -> str:
    pattern = re.compile(
        r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
        r"(?:-(?:[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
        r"(?:\+(?:[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
    )
    if len(version) > 64 or not pattern.fullmatch(version):
        raise ValueError("version must be a Semantic Version without a leading v")
    return version


def tracked_files() -> list[Path]:
    try:
        result = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
        )
        candidates = [
            REPO_ROOT / item.decode("utf-8")
            for item in result.stdout.split(b"\0")
            if item
        ]
    except (FileNotFoundError, subprocess.CalledProcessError):
        candidates = [path for path in REPO_ROOT.rglob("*") if path.is_file()]

    selected: list[Path] = []
    for path in candidates:
        relative = path.relative_to(REPO_ROOT)
        if any(part in FORBIDDEN_PARTS for part in relative.parts):
            continue
        relative_text = relative.as_posix()
        if relative_text in ROOT_PAYLOAD_FILES or relative_text.startswith(PAYLOAD_PREFIXES):
            selected.append(path)

    missing = [name for name in ROOT_PAYLOAD_FILES if not (REPO_ROOT / name).is_file()]
    if missing:
        raise FileNotFoundError(f"missing required payload files: {', '.join(sorted(missing))}")
    return sorted(selected, key=lambda item: item.relative_to(REPO_ROOT).as_posix())


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stage_bundle(target: Target, version: str, destination: Path) -> Path:
    root_name = f"dosehearth-setup-{version}-{target.name}"
    stage_root = destination / root_name
    stage_root.mkdir(parents=True)

    for source in tracked_files():
        relative = source.relative_to(REPO_ROOT)
        output = stage_root / relative
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, output)

    shutil.copy2(REPO_ROOT / "packaging" / "README-SETUP.md", stage_root / "README-SETUP.md")
    if target.family == "windows":
        shutil.copy2(
            REPO_ROOT / "packaging" / "windows" / "dosehearth.ps1",
            stage_root / "dosehearth.ps1",
        )
    else:
        command = stage_root / "dosehearth"
        shutil.copy2(REPO_ROOT / "packaging" / "posix" / "dosehearth", command)
        command.chmod(0o755)

    (stage_root / "VERSION").write_text(f"{version}\n", encoding="utf-8")
    manifest_entries: list[str] = []
    for path in sorted(stage_root.rglob("*")):
        if path.is_file() and path.name != "SHA256SUMS":
            manifest_entries.append(f"{sha256(path)}  {path.relative_to(stage_root).as_posix()}")
    (stage_root / "SHA256SUMS").write_text(
        "\n".join(manifest_entries) + "\n",
        encoding="utf-8",
    )
    return stage_root


def create_tar_gz(stage_root: Path, output: Path) -> None:
    with (
        output.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed,
        tarfile.open(fileobj=compressed, mode="w", format=tarfile.PAX_FORMAT) as archive,
    ):
        for path in [stage_root, *sorted(stage_root.rglob("*"))]:
            relative = path.relative_to(stage_root.parent)
            info = archive.gettarinfo(str(path), arcname=relative.as_posix())
            info.uid = 0
            info.gid = 0
            info.uname = "root"
            info.gname = "root"
            info.mtime = 0
            if path.is_file():
                with path.open("rb") as handle:
                    archive.addfile(info, handle)
            else:
                archive.addfile(info)


def create_zip(stage_root: Path, output: Path) -> None:
    timestamp = (1980, 1, 1, 0, 0, 0)
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(stage_root.rglob("*")):
            if not path.is_file():
                continue
            relative = path.relative_to(stage_root.parent).as_posix()
            info = zipfile.ZipInfo(relative, date_time=timestamp)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o755 if path.name == "dosehearth" else 0o644) << 16
            archive.writestr(info, path.read_bytes())


def build(target_name: str, version: str, output_dir: Path = DEFAULT_OUTPUT) -> Path:
    target = TARGETS[target_name]
    version = validate_version(version)
    output_dir.mkdir(parents=True, exist_ok=True)
    suffix = ".zip" if target.archive == "zip" else ".tar.gz"
    output = output_dir / f"dosehearth-setup-{version}-{target.name}{suffix}"

    with tempfile.TemporaryDirectory(prefix="dosehearth-setup-") as temporary:
        stage_root = stage_bundle(target, version, Path(temporary))
        if target.archive == "zip":
            create_zip(stage_root, output)
        else:
            create_tar_gz(stage_root, output)

    checksum = output.with_name(f"{output.name}.sha256")
    checksum.write_text(f"{sha256(output)}  {output.name}\n", encoding="utf-8")
    return output


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--target", choices=sorted(TARGETS))
    selection.add_argument("--all", action="store_true", help="build every supported target")
    parser.add_argument("--version", required=True)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    selected = sorted(TARGETS) if args.all else [args.target]
    for target in selected:
        output = build(target, args.version, args.output_dir.resolve())
        print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
