from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "release" / "release_metadata.py"
SPEC = importlib.util.spec_from_file_location("dosehearth_release_metadata", MODULE_PATH)
assert SPEC and SPEC.loader
release_metadata = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = release_metadata
sys.path.insert(0, str(MODULE_PATH.parent))
SPEC.loader.exec_module(release_metadata)


class ReleaseMetadataTests(unittest.TestCase):
    @staticmethod
    def _write_complete_matrix(directory: Path, version: str, *, signed: bool) -> None:
        desktop_label = "" if signed else "-UNSIGNED"
        android_label = "PERMANENT-KEY" if signed else "DEVELOPMENT-SIGNED"
        names = [
            f"DoseHearth-Server-{version}-windows-x64{desktop_label}.msi",
            f"DoseHearth-Server-{version}-windows-x64{desktop_label}.zip",
            f"DoseHearth-Server-{version}-windows-arm64{desktop_label}.msi",
            f"DoseHearth-Server-{version}-windows-arm64{desktop_label}.zip",
            f"DoseHearth-Server-{version}-macos-x64{desktop_label}.pkg",
            f"DoseHearth-Server-{version}-macos-x64{desktop_label}.zip",
            f"DoseHearth-Server-{version}-macos-arm64{desktop_label}.pkg",
            f"DoseHearth-Server-{version}-macos-arm64{desktop_label}.zip",
            f"DoseHearth-Server-{version}-linux-x64-UNSIGNED-amd64.deb",
            f"DoseHearth-Server-{version}-linux-x64-UNSIGNED-x86_64.rpm",
            f"DoseHearth-Server-{version}-linux-x64-UNSIGNED-x86_64.pkg.tar.zst",
            f"DoseHearth-Server-{version}-linux-x64-PKGBUILD.tar",
            f"DoseHearth-Server-{version}-linux-x64-UNSIGNED.tar.gz",
            f"DoseHearth-Server-{version}-linux-arm64-UNSIGNED-arm64.deb",
            f"DoseHearth-Server-{version}-linux-arm64-UNSIGNED-aarch64.rpm",
            f"DoseHearth-Server-{version}-linux-arm64-UNSIGNED-aarch64.pkg.tar.zst",
            f"DoseHearth-Server-{version}-linux-arm64-PKGBUILD.tar",
            f"DoseHearth-Server-{version}-linux-arm64-UNSIGNED.tar.gz",
            f"dosehearth-setup-{version}-linux-x86_64.tar.gz",
            f"dosehearth-setup-{version}-linux-aarch64.tar.gz",
            f"dosehearth-setup-{version}-macos-x86_64.tar.gz",
            f"dosehearth-setup-{version}-macos-arm64.tar.gz",
            f"dosehearth-setup-{version}-windows-x86_64.zip",
            f"DoseHearth-Mobile-{version}-android-{android_label}.apk",
            f"DoseHearth-Mobile-{version}-android-{android_label}.aab",
            f"DoseHearth-Mobile-{version}-ios-UNSIGNED-QUALIFICATION.app.zip",
            "EARLY-RELEASE-NOTICE.md",
        ]
        for name in names:
            (directory / name).write_bytes(b"release-asset")

    def test_missing_matrix_asset_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / "unrelated.txt").write_text("not empty", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "release asset policy failed"):
                release_metadata.validate(directory, "1.2.3")

    def test_spdx_and_checksums_cover_supplied_assets(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            asset = directory / "asset.bin"
            asset.write_bytes(b"dosehearth")
            checksums, sbom, provenance = release_metadata.write_metadata(
                directory, "1.2.3", [asset]
            )
            self.assertIn("asset.bin", checksums.read_text(encoding="utf-8"))
            self.assertIn(sbom.name, checksums.read_text(encoding="utf-8"))
            self.assertIn(provenance.name, checksums.read_text(encoding="utf-8"))
            document = json.loads(sbom.read_text(encoding="utf-8"))
            self.assertEqual(document["spdxVersion"], "SPDX-2.3")
            self.assertEqual(document["files"][0]["fileName"], "./asset.bin")
            statement = json.loads(provenance.read_text(encoding="utf-8"))
            self.assertEqual(statement["predicateType"], "https://slsa.dev/provenance/v1")

    def test_unsigned_and_signed_matrices_are_complete(self) -> None:
        for signed in (False, True):
            with self.subTest(signed=signed), tempfile.TemporaryDirectory() as temporary:
                directory = Path(temporary)
                self._write_complete_matrix(directory, "1.2.3-beta.1", signed=signed)
                assets = release_metadata.validate(directory, "1.2.3-beta.1")
                self.assertEqual(len(assets), 27)


if __name__ == "__main__":
    unittest.main()
