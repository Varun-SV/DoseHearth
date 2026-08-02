#!/usr/bin/env python3
"""Build native Synology SPK and QNAP QPKG release assets."""

from __future__ import annotations

import argparse
import io
import shutil
import tarfile
import tempfile
from pathlib import Path

from versioning import parse_version

REPO_ROOT = Path(__file__).resolve().parents[2]
NOTICE = REPO_ROOT / "packaging" / "EARLY-RELEASE-NOTICE.md"


def _tar_tree(source: Path, destination: Path, *, gzip: bool) -> None:
    mode = "w:gz" if gzip else "w"
    with tarfile.open(destination, mode, format=tarfile.PAX_FORMAT) as archive:
        for path in sorted(source.rglob("*")):
            relative = path.relative_to(source)
            info = archive.gettarinfo(str(path), arcname=relative.as_posix())
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            info.mtime = 0
            if path.is_file():
                with path.open("rb") as handle:
                    archive.addfile(info, handle)
            else:
                archive.addfile(info)


def build_synology(version: str, architecture: str, runtime: Path, output: Path) -> Path:
    synology_arch = {"x64": "x86_64", "arm64": "armv8"}[architecture]
    asset = output / f"DoseHearth-Server-{version}-synology-{architecture}-UNSIGNED.spk"
    with tempfile.TemporaryDirectory(prefix="dosehearth-spk-") as temporary:
        stage = Path(temporary)
        package = stage / "package"
        scripts = stage / "scripts"
        conf = stage / "conf"
        (package / "runtime").mkdir(parents=True)
        scripts.mkdir()
        conf.mkdir()
        shutil.copy2(runtime / "dosehearth-server", package / "runtime")
        shutil.copy2(REPO_ROOT / "packaging/README-NATIVE.md", package)
        shutil.copy2(NOTICE, package)
        shutil.copy2(REPO_ROOT / "packaging/synology/start-stop-status", scripts)
        for name in ("privilege", "resource", "port-config"):
            shutil.copy2(REPO_ROOT / "packaging/synology" / name, conf)
        (scripts / "start-stop-status").chmod(0o755)
        (package / "runtime/dosehearth-server").chmod(0o755)
        (stage / "INFO").write_text(
            "\n".join(
                (
                    'package="DoseHearth"',
                    f'version="{version}-1"',
                    f'arch="{synology_arch}"',
                    'os_min_ver="7.0-40000"',
                    'displayname="DoseHearth Server"',
                    'description="Private household medication administration server"',
                    'maintainer="Varun S V"',
                    'maintainer_url="https://varun-sv.github.io/DoseHearth/"',
                    'support_url="https://github.com/Varun-SV/DoseHearth/issues"',
                    'startable="yes"',
                    'adminprotocol="http"',
                    'adminport="8765"',
                    'adminurl="/"',
                )
            )
            + "\n",
            encoding="utf-8",
        )
        _tar_tree(package, stage / "package.tgz", gzip=True)
        shutil.rmtree(package)
        _tar_tree(stage, asset, gzip=False)
    return asset


def _qnap_header(version: str, architecture: str) -> bytes:
    qnap_arch = {"x64": "x86_64", "arm64": "arm_64"}[architecture]
    script = f"""#!/bin/sh
QPKG_NAME=\"DoseHearth\"
QPKG_VER=\"{version}\"
QPKG_AUTHOR=\"Varun S V\"
QPKG_ARCH=\"{qnap_arch}\"
QPKG_SUMMARY=\"Private household medication administration server\"
set -eu
archive_line=$(awk '/^__DOSEHEARTH_ARCHIVE__$/ {{ print NR + 1; exit; }}' \"$0\")
install_root=$(getcfg DoseHearth Install_Path -f /etc/config/qpkg.conf 2>/dev/null || true)
if [ -z \"$install_root\" ]; then
  volume=$(getcfg SHARE_DEF defVolMP -f /etc/config/def_share.info 2>/dev/null || printf /share/CACHEDEV1_DATA)
  install_root=\"$volume/.qpkg/DoseHearth\"
fi
mkdir -p \"$install_root\"
tail -n +\"$archive_line\" \"$0\" | tar -xzf - -C \"$install_root\"
chmod 0755 \"$install_root/DoseHearth.sh\" \"$install_root/runtime/dosehearth-server\"
setcfg DoseHearth Install_Path \"$install_root\" -f /etc/config/qpkg.conf
setcfg DoseHearth Enable TRUE -f /etc/config/qpkg.conf
setcfg DoseHearth Shell \"$install_root/DoseHearth.sh\" -f /etc/config/qpkg.conf
\"$install_root/DoseHearth.sh\" restart
exit 0
__DOSEHEARTH_ARCHIVE__
"""
    return script.encode("utf-8")


def build_qnap(version: str, architecture: str, runtime: Path, output: Path) -> Path:
    asset = output / f"DoseHearth-Server-{version}-qnap-{architecture}-UNSIGNED.qpkg"
    with tempfile.TemporaryDirectory(prefix="dosehearth-qpkg-") as temporary:
        stage = Path(temporary)
        (stage / "runtime").mkdir()
        shutil.copy2(runtime / "dosehearth-server", stage / "runtime")
        shutil.copy2(REPO_ROOT / "packaging/qnap/DoseHearth.sh", stage)
        shutil.copy2(REPO_ROOT / "packaging/README-NATIVE.md", stage)
        shutil.copy2(NOTICE, stage)
        (stage / "runtime/dosehearth-server").chmod(0o755)
        (stage / "DoseHearth.sh").chmod(0o755)
        payload = io.BytesIO()
        with tarfile.open(fileobj=payload, mode="w:gz", format=tarfile.PAX_FORMAT) as archive:
            for path in sorted(stage.rglob("*")):
                relative = path.relative_to(stage)
                info = archive.gettarinfo(str(path), arcname=relative.as_posix())
                info.uid = info.gid = info.mtime = 0
                info.uname = info.gname = "root"
                if path.is_file():
                    with path.open("rb") as handle:
                        archive.addfile(info, handle)
                else:
                    archive.addfile(info)
        asset.write_bytes(_qnap_header(version, architecture) + payload.getvalue())
        asset.chmod(0o755)
    return asset


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=("synology", "qnap"), required=True)
    parser.add_argument("--architecture", choices=("x64", "arm64"), required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--runtime-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    version = parse_version(args.version).value
    runtime = args.runtime_dir.resolve()
    if not (runtime / "dosehearth-server").is_file():
        raise FileNotFoundError("NAS packages require a Linux dosehearth-server runtime")
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    builder = build_synology if args.platform == "synology" else build_qnap
    print(builder(version, args.architecture, runtime, output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
