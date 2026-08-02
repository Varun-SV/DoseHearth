#!/usr/bin/env python3
"""Build the x64 TrueNAS custom-app release bundle."""

from __future__ import annotations

import argparse
import shutil
import tempfile
import zipfile
from pathlib import Path

from versioning import parse_version

REPO_ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    version = parse_version(args.version).value
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    output = output_dir / f"DoseHearth-Server-{version}-truenas-x64-UNSIGNED.zip"

    with tempfile.TemporaryDirectory(prefix="dosehearth-truenas-") as temporary:
        stage = Path(temporary) / f"DoseHearth-TrueNAS-{version}"
        stage.mkdir()
        compose = (REPO_ROOT / "packaging/truenas/compose.yaml").read_text(encoding="utf-8")
        (stage / "compose.yaml").write_text(
            compose.replace("@@VERSION@@", f"v{version}"), encoding="utf-8"
        )
        for source in (
            REPO_ROOT / "packaging/truenas/README.md",
            REPO_ROOT / "packaging/EARLY-RELEASE-NOTICE.md",
            REPO_ROOT / "packaging/branding/dosehearth-icon.png",
        ):
            shutil.copy2(source, stage)
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for path in sorted(stage.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(stage.parent).as_posix())
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
