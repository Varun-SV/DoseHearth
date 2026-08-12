#!/usr/bin/env python3
"""Build a versioned, architecture-specific PKGBUILD source bundle."""

from __future__ import annotations

import argparse
import hashlib
import io
import re
import tarfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ARCH = {
    "x64": "x86_64",
    "arm64": "aarch64",
}
SUPPORT_FILES = {
    "dosehearth.service": REPO_ROOT / "packaging/linux/dosehearth.service",
    "dosehearth.sysusers": REPO_ROOT / "packaging/arch/dosehearth.sysusers",
    "dosehearth.tmpfiles": REPO_ROOT / "packaging/arch/dosehearth.tmpfiles",
}
HOOK_SCRIPTS = {
    "post_install": REPO_ROOT / "packaging/arch/postinstall.sh",
    "post_remove": REPO_ROOT / "packaging/arch/postremove.sh",
    "post_upgrade": REPO_ROOT / "packaging/arch/postupgrade.sh",
    "pre_remove": REPO_ROOT / "packaging/arch/preremove.sh",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def pkgver(version: str) -> str:
    # Arch pkgver cannot contain a hyphen. VERSION already enforces SemVer,
    # so replacing the prerelease separator is sufficient and deterministic.
    return version.replace("-", "_")


def render_install_script() -> bytes:
    """Render PKGBUILD's .install file from the same hooks nFPM packages use."""

    chunks: list[str] = []
    for function_name, path in HOOK_SCRIPTS.items():
        body = path.read_text(encoding="utf-8").rstrip("\n")
        chunks.append(f"function {function_name}() {{\n{body}\n}}\n")
    return "\n".join(chunks).encode("utf-8")


def render_pkgbuild(version: str, architecture: str, portable_archive: Path) -> str:
    if architecture not in ARCH:
        raise ValueError(f"unsupported architecture: {architecture}")
    if not portable_archive.is_file() or portable_archive.stat().st_size == 0:
        raise ValueError(f"portable archive is missing or empty: {portable_archive}")

    install_script = render_install_script()
    values = {
        "@PKGVER@": pkgver(version),
        "@CARCH@": ARCH[architecture],
        "@RELEASE_VERSION@": version,
        "@PRODUCT_ARCH@": architecture,
        "@PORTABLE_FILENAME@": portable_archive.name,
        "@PORTABLE_SHA256@": sha256(portable_archive),
        "@SERVICE_SHA256@": sha256(SUPPORT_FILES["dosehearth.service"]),
        "@INSTALL_SHA256@": sha256_bytes(install_script),
        "@SYSUSERS_SHA256@": sha256(SUPPORT_FILES["dosehearth.sysusers"]),
        "@TMPFILES_SHA256@": sha256(SUPPORT_FILES["dosehearth.tmpfiles"]),
    }
    template = (REPO_ROOT / "packaging/arch/PKGBUILD.in").read_text(encoding="utf-8")
    for marker, value in values.items():
        template = template.replace(marker, value)
    unresolved = sorted(set(re.findall(r"@[A-Z][A-Z0-9_]*@", template)))
    if unresolved:
        raise ValueError(f"unresolved PKGBUILD template marker(s): {unresolved}")
    return template


def build_bundle(
    version: str,
    architecture: str,
    portable_archive: Path,
    output_dir: Path,
) -> Path:
    carch = ARCH.get(architecture)
    if carch is None:
        raise ValueError(f"unsupported architecture: {architecture}")
    output_dir.mkdir(parents=True, exist_ok=True)
    root_name = f"DoseHearth-Server-{version}-linux-{architecture}-PKGBUILD"
    output = output_dir / f"{root_name}.tar"

    readme = f"""# DoseHearth Arch PKGBUILD ({architecture} / {carch})

This bundle rebuilds the pacman package from the matching DoseHearth portable Linux archive.

1. Download `{portable_archive.name}` from the same DoseHearth release and place it beside the extracted `PKGBUILD`.
2. Review `PKGBUILD`, `dosehearth.install`, the systemd unit, sysusers, and tmpfiles definitions.
3. Run `makepkg -si` on the matching architecture.

The x86_64 recipe targets Arch Linux. The aarch64 recipe targets Arch Linux ARM / compatible pacman-based aarch64 systems. DoseHearth does not claim that upstream Arch Linux publishes an official aarch64 distribution.

The package installs `dosehearth.service` but intentionally does not enable it automatically. Enable/start it explicitly when ready. Household data lives in `/var/lib/dosehearth` and is not package-owned, so package removal does not intentionally delete it.
"""
    members: dict[str, bytes] = {
        "PKGBUILD": render_pkgbuild(version, architecture, portable_archive).encode(),
        "README.md": readme.encode(),
        "dosehearth.install": render_install_script(),
    }
    for name, path in SUPPORT_FILES.items():
        members[name] = path.read_bytes()

    with tarfile.open(output, "w", format=tarfile.PAX_FORMAT) as archive:
        for name in sorted(members):
            data = members[name]
            info = tarfile.TarInfo(f"{root_name}/{name}")
            info.size = len(data)
            info.mode = 0o644
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            info.mtime = 0
            archive.addfile(info, io.BytesIO(data))
    if output.stat().st_size == 0:
        raise RuntimeError(f"generated empty PKGBUILD bundle: {output}")
    return output


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--architecture", required=True, choices=sorted(ARCH))
    parser.add_argument("--portable-archive", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    output = build_bundle(
        args.version,
        args.architecture,
        args.portable_archive.resolve(),
        args.output_dir.resolve(),
    )
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
