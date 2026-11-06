#!/usr/bin/env python3
"""Validate and synchronize DoseHearth's shared product version.

The root VERSION file is the release source of truth. Repository manifests keep
the development version in source control; release jobs apply the selected
version in their temporary checkout before building platform artifacts.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SEMVER = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)


@dataclass(frozen=True)
class VersionInfo:
    value: str
    prerelease: str | None
    build_metadata: str | None

    @property
    def is_development(self) -> bool:
        if self.prerelease is None:
            return False
        identifiers = self.prerelease.lower().split(".")
        return any(item in {"dev", "development", "snapshot"} for item in identifiers)

    @property
    def is_prerelease(self) -> bool:
        return self.prerelease is not None

    @property
    def release_enabled(self) -> bool:
        return not self.is_development

    @property
    def msi_version(self) -> str:
        match = SEMVER.fullmatch(self.value)
        assert match is not None
        return ".".join(match.group(index) for index in range(1, 4))

    @property
    def apple_version(self) -> str:
        return self.msi_version

    def msi_version_for_build(self, build_number: int) -> str:
        match = SEMVER.fullmatch(self.value)
        assert match is not None
        major, minor = (int(match.group(index)) for index in (1, 2))
        if major > 255 or minor > 255 or build_number > 65535:
            raise ValueError("MSI major/minor must be <=255 and build number must be <=65535")
        return f"{major}.{minor}.{build_number}"


def parse_version(value: str) -> VersionInfo:
    value = value.strip()
    if len(value) > 64:
        raise ValueError("version is longer than 64 characters")
    match = SEMVER.fullmatch(value)
    if match is None:
        raise ValueError("version must be Semantic Versioning 2.0 without a leading v")
    if match.group(5) is not None:
        raise ValueError(
            "Semantic Version build metadata is not supported; platform build numbers are separate"
        )
    prerelease = match.group(4)
    if prerelease:
        for identifier in prerelease.split("."):
            if identifier.isdigit() and len(identifier) > 1 and identifier.startswith("0"):
                raise ValueError("numeric prerelease identifiers must not contain leading zeroes")
    return VersionInfo(value, prerelease, match.group(5))


def read_version(path: Path | None = None) -> VersionInfo:
    source = path or REPO_ROOT / "VERSION"
    return parse_version(source.read_text(encoding="utf-8"))


def _replace_once(path: Path, pattern: str, replacement: str) -> None:
    original = path.read_text(encoding="utf-8")
    updated, count = re.subn(pattern, replacement, original, count=1, flags=re.MULTILINE)
    if count != 1:
        raise ValueError(f"could not locate exactly one version field in {path}")
    path.write_text(updated, encoding="utf-8")


def manifest_versions(root: Path = REPO_ROOT) -> dict[str, str]:
    web = json.loads((root / "web/package.json").read_text(encoding="utf-8"))
    lock = json.loads((root / "web/package-lock.json").read_text(encoding="utf-8"))
    pyproject = (root / "server/pyproject.toml").read_text(encoding="utf-8")
    package = (root / "server/src/dosehearth/__init__.py").read_text(encoding="utf-8")
    relay_project = (root / "relay/pyproject.toml").read_text(encoding="utf-8")
    relay_package = (
        root / "relay/src/dosehearth_relay/__init__.py"
    ).read_text(encoding="utf-8")
    mobile = (root / "mobile/pubspec.yaml").read_text(encoding="utf-8")

    patterns = {
        "server/pyproject.toml": (pyproject, r'^version = "([^"]+)"$'),
        "server package": (package, r'^__version__ = "([^"]+)"$'),
        "relay/pyproject.toml": (relay_project, r'^version = "([^"]+)"$'),
        "relay package": (relay_package, r'^__version__ = "([^"]+)"$'),
        "mobile/pubspec.yaml": (mobile, r"^version: ([^+\s]+)(?:\+\d+)?$"),
    }
    versions: dict[str, str] = {
        "web/package.json": str(web["version"]),
        "web/package-lock.json": str(lock["version"]),
        "web package lock root": str(lock["packages"][""]["version"]),
    }
    for label, (content, pattern) in patterns.items():
        match = re.search(pattern, content, flags=re.MULTILINE)
        if match is None:
            raise ValueError(f"could not read version from {label}")
        versions[label] = match.group(1)
    return versions


def check(root: Path = REPO_ROOT) -> VersionInfo:
    expected = read_version(root / "VERSION")
    mismatches = {
        label: value
        for label, value in manifest_versions(root).items()
        if value != expected.value
    }
    if mismatches:
        detail = ", ".join(f"{label}={value}" for label, value in sorted(mismatches.items()))
        raise ValueError(f"manifests do not match VERSION={expected.value}: {detail}")
    return expected


def apply(version: VersionInfo, build_number: int, root: Path = REPO_ROOT) -> None:
    if build_number < 1:
        raise ValueError("build number must be a positive integer")

    (root / "VERSION").write_text(f"{version.value}\n", encoding="utf-8")
    _replace_once(root / "server/pyproject.toml", r'^version = "[^"]+"$', f'version = "{version.value}"')
    _replace_once(
        root / "server/src/dosehearth/__init__.py",
        r'^__version__ = "[^"]+"$',
        f'__version__ = "{version.value}"',
    )
    _replace_once(
        root / "relay/pyproject.toml",
        r'^version = "[^"]+"$',
        f'version = "{version.value}"',
    )
    _replace_once(
        root / "relay/src/dosehearth_relay/__init__.py",
        r'^__version__ = "[^"]+"$',
        f'__version__ = "{version.value}"',
    )

    for relative in ("web/package.json", "web/package-lock.json"):
        path = root / relative
        data = json.loads(path.read_text(encoding="utf-8"))
        data["version"] = version.value
        if relative.endswith("package-lock.json"):
            data["packages"][""]["version"] = version.value
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    _replace_once(
        root / "mobile/pubspec.yaml",
        r"^version: .+$",
        f"version: {version.value}+{build_number}",
    )


# Every build workflow (release and family) derives its build number from the
# same rule so Windows MSI ProductVersion and Android versionCode always rise
# across workflows. The base sits above every historical per-workflow run
# number, so builds made with this rule upgrade earlier releases in place.
BUILD_NUMBER_BASE = 1000


def shared_build_number(commit_count: int) -> int:
    if commit_count < 1:
        raise ValueError("commit count must be positive")
    number = BUILD_NUMBER_BASE + commit_count
    if number > 65535:
        raise ValueError("build number exceeds the MSI and Apple limit of 65535")
    return number


def git_build_number(root: Path = REPO_ROOT) -> int:
    """Return the shared build number for the checked-out commit.

    Requires full history (actions/checkout with fetch-depth: 0); a shallow
    clone would count only the fetched commits and break monotonicity.
    """

    shallow = subprocess.run(
        ["git", "rev-parse", "--is-shallow-repository"],
        cwd=root, check=True, capture_output=True, text=True,
    ).stdout.strip()
    if shallow == "true":
        raise RuntimeError("build numbers need full git history; use fetch-depth: 0")
    count = subprocess.run(
        ["git", "rev-list", "--count", "HEAD"],
        cwd=root, check=True, capture_output=True, text=True,
    ).stdout.strip()
    return shared_build_number(int(count))


def emit_github_output(info: VersionInfo, build_number: int) -> None:
    payload = {
        "version": info.value,
        "tag": f"v{info.value}",
        "prerelease": str(info.is_prerelease).lower(),
        "development": str(info.is_development).lower(),
        "release_enabled": str(info.release_enabled).lower(),
        "msi_version": info.msi_version_for_build(build_number),
        "apple_version": info.apple_version,
        "build_number": str(build_number),
    }
    for key, value in payload.items():
        print(f"{key}={value}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("check", help="verify that tracked manifests match VERSION")
    subparsers.add_parser(
        "build-number",
        help="print the shared monotonic build number for the checked-out commit",
    )

    apply_parser = subparsers.add_parser("apply", help="apply a version to build manifests")
    apply_parser.add_argument("--version", help="version override; defaults to VERSION")
    apply_parser.add_argument("--build-number", type=int, required=True)

    emit_parser = subparsers.add_parser("emit", help="emit key=value release metadata")
    emit_parser.add_argument("--version", help="version override; defaults to VERSION")
    emit_parser.add_argument("--build-number", type=int, required=True)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.command == "check":
        info = check()
        print(info.value)
        return 0
    if args.command == "build-number":
        print(git_build_number())
        return 0

    info = parse_version(args.version) if args.version else read_version()
    if args.command == "apply":
        apply(info, args.build_number)
    else:
        emit_github_output(info, args.build_number)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
