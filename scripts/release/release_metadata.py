#!/usr/bin/env python3
"""Validate the atomic release set and generate checksums plus an SPDX manifest."""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path

import tomllib
from versioning import parse_version

REPO_ROOT = Path(__file__).resolve().parents[2]
POLICY_PATH = REPO_ROOT / "packaging/release/asset-policy.json"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def required_patterns(version: str, ios_enabled: bool) -> list[str]:
    policy = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    patterns = list(policy["required"])
    patterns.extend(policy["iosEnabled"] if ios_enabled else policy["iosDisabled"])
    return [pattern.format(version=version) for pattern in patterns]


def validate(directory: Path, version: str, ios_enabled: bool) -> list[Path]:
    parse_version(version)
    assets = sorted(path for path in directory.iterdir() if path.is_file())
    if not assets:
        raise ValueError("release asset directory is empty")
    names = [path.name for path in assets]
    failures: list[str] = []
    for pattern in required_patterns(version, ios_enabled):
        matches = [name for name in names if fnmatch.fnmatchcase(name, pattern)]
        if len(matches) != 1:
            failures.append(f"{pattern!r} matched {len(matches)} assets: {matches}")
    empty = [path.name for path in assets if path.stat().st_size == 0]
    if empty:
        failures.append(f"empty assets: {empty}")
    if failures:
        raise ValueError("release asset policy failed:\n- " + "\n- ".join(failures))
    return assets


def dependency_packages() -> list[dict[str, str]]:
    server = tomllib.loads((REPO_ROOT / "server/pyproject.toml").read_text(encoding="utf-8"))
    dependencies: dict[str, str] = {}
    for requirement in server["project"]["dependencies"]:
        match = re.match(r"([A-Za-z0-9_.-]+)(?:\[[^]]+\])?==(.+)", requirement)
        if match:
            dependencies[f"pypi:{match.group(1).lower()}"] = match.group(2)

    lock = json.loads((REPO_ROOT / "web/package-lock.json").read_text(encoding="utf-8"))
    for path, metadata in lock.get("packages", {}).items():
        if not path.startswith("node_modules/") or not metadata.get("version"):
            continue
        name = path.removeprefix("node_modules/")
        dependencies[f"npm:{name}"] = str(metadata["version"])

    pubspec = (REPO_ROOT / "mobile/pubspec.yaml").read_text(encoding="utf-8")
    in_dependencies = False
    for line in pubspec.splitlines():
        if line == "dependencies:":
            in_dependencies = True
            continue
        if in_dependencies and line and not line.startswith(" "):
            break
        match = re.match(r"^  ([A-Za-z0-9_-]+):\s*([^\s]+)?$", line)
        if in_dependencies and match and match.group(2):
            dependencies[f"pub:{match.group(1)}"] = match.group(2)

    return [
        {"name": name, "version": version}
        for name, version in sorted(dependencies.items())
    ]


def write_metadata(directory: Path, version: str, assets: list[Path]) -> tuple[Path, Path, Path]:
    created = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    namespace_id = uuid.uuid5(uuid.NAMESPACE_URL, f"DoseHearth:{version}")
    document: dict[str, object] = {
        "spdxVersion": "SPDX-2.3",
        "dataLicense": "CC0-1.0",
        "SPDXID": "SPDXRef-DOCUMENT",
        "name": f"DoseHearth-{version}-release",
        "documentNamespace": (
            f"https://github.com/Varun-SV/DoseHearth/releases/download/v{version}/spdx/{namespace_id}"
        ),
        "creationInfo": {
            "created": created,
            "creators": ["Tool: DoseHearth release_metadata.py"],
        },
        "packages": [],
        "files": [],
        "relationships": [],
    }
    packages = document["packages"]
    files = document["files"]
    relationships = document["relationships"]
    assert isinstance(packages, list) and isinstance(files, list) and isinstance(relationships, list)

    root_id = "SPDXRef-Package-DoseHearth"
    packages.append(
        {
            "name": "DoseHearth",
            "SPDXID": root_id,
            "versionInfo": version,
            "downloadLocation": "NOASSERTION",
            "filesAnalyzed": False,
            "licenseConcluded": "NOASSERTION",
            "licenseDeclared": "NOASSERTION",
            "copyrightText": "Copyright 2026 Varun S V",
        }
    )
    relationships.append(
        {
            "spdxElementId": "SPDXRef-DOCUMENT",
            "relationshipType": "DESCRIBES",
            "relatedSpdxElement": root_id,
        }
    )
    for index, dependency in enumerate(dependency_packages(), start=1):
        dependency_id = f"SPDXRef-Dependency-{index}"
        packages.append(
            {
                "name": dependency["name"],
                "SPDXID": dependency_id,
                "versionInfo": dependency["version"],
                "downloadLocation": "NOASSERTION",
                "filesAnalyzed": False,
                "licenseConcluded": "NOASSERTION",
                "licenseDeclared": "NOASSERTION",
                "copyrightText": "NOASSERTION",
            }
        )
        relationships.append(
            {
                "spdxElementId": root_id,
                "relationshipType": "DEPENDS_ON",
                "relatedSpdxElement": dependency_id,
            }
        )
    for index, path in enumerate(assets, start=1):
        file_id = f"SPDXRef-ReleaseAsset-{index}"
        files.append(
            {
                "fileName": f"./{path.name}",
                "SPDXID": file_id,
                "checksums": [{"algorithm": "SHA256", "checksumValue": sha256(path)}],
                "licenseConcluded": "NOASSERTION",
                "copyrightText": "NOASSERTION",
            }
        )
        relationships.append(
            {
                "spdxElementId": root_id,
                "relationshipType": "CONTAINS",
                "relatedSpdxElement": file_id,
            }
        )

    sbom = directory / f"DoseHearth-{version}.spdx.json"
    sbom.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")

    provenance = directory / f"DoseHearth-{version}.intoto.jsonl"
    statement = {
        "_type": "https://in-toto.io/Statement/v1",
        "subject": [
            {"name": path.name, "digest": {"sha256": sha256(path)}}
            for path in [*assets, sbom]
        ],
        "predicateType": "https://slsa.dev/provenance/v1",
        "predicate": {
            "buildDefinition": {
                "buildType": "https://github.com/Varun-SV/DoseHearth/.github/workflows/release.yml@v1",
                "externalParameters": {"version": version},
                "internalParameters": {},
                "resolvedDependencies": [],
            },
            "runDetails": {
                "builder": {
                    "id": "https://github.com/Varun-SV/DoseHearth/.github/workflows/release.yml"
                },
                "metadata": {"invocationId": "github-actions"},
            },
        },
    }
    provenance.write_text(json.dumps(statement, separators=(",", ":")) + "\n", encoding="utf-8")

    checksums = directory / "SHA256SUMS"
    checksum_targets = sorted([*assets, sbom, provenance])
    checksums.write_text(
        "".join(f"{sha256(path)}  {path.name}\n" for path in checksum_targets),
        encoding="utf-8",
    )
    return checksums, sbom, provenance


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("validate", "generate"))
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--ios-enabled", choices=("true", "false"), required=True)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    directory = args.directory.resolve()
    assets = validate(directory, args.version, args.ios_enabled == "true")
    if args.command == "generate":
        outputs = write_metadata(directory, args.version, assets)
        for output in outputs:
            print(output)
    else:
        print(f"validated {len(assets)} release assets")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
