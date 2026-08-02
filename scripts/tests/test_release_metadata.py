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
        android_label = "" if signed else "-BOOTSTRAP-SIGNED"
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
            f"DoseHearth-Server-{version}-linux-x64-UNSIGNED.tar.gz",
            f"DoseHearth-Server-{version}-linux-arm64-UNSIGNED-arm64.deb",
            f"DoseHearth-Server-{version}-linux-arm64-UNSIGNED-aarch64.rpm",
            f"DoseHearth-Server-{version}-linux-arm64-UNSIGNED.tar.gz",
            f"DoseHearth-Server-{version}-synology-x64-UNSIGNED.spk",
            f"DoseHearth-Server-{version}-synology-arm64-UNSIGNED.spk",
            f"DoseHearth-Server-{version}-qnap-x64-UNSIGNED.qpkg",
            f"DoseHearth-Server-{version}-qnap-arm64-UNSIGNED.qpkg",
            f"DoseHearth-Server-{version}-truenas-x64-UNSIGNED.zip",
            f"DoseHearth-{version}-android{android_label}.apk",
            f"DoseHearth-{version}-android{android_label}.aab",
            "EARLY-RELEASE-NOTICE.md",
            "STORE-STATUS.md",
        ]
        names.append(
            f"DoseHearth-{version}-ios.ipa"
            if signed
            else f"DoseHearth-{version}-ios-NOT-AVAILABLE.txt"
        )
        for name in names:
            (directory / name).write_bytes(b"release-asset")

    def test_missing_matrix_asset_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / "unrelated.txt").write_text("not empty", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "release asset policy failed"):
                release_metadata.validate(directory, "1.2.3", ios_enabled=False)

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

    def test_bootstrap_and_fully_signed_matrices_are_complete(self) -> None:
        for signed in (False, True):
            with self.subTest(signed=signed), tempfile.TemporaryDirectory() as temporary:
                directory = Path(temporary)
                self._write_complete_matrix(directory, "1.2.3-beta.1", signed=signed)
                assets = release_metadata.validate(
                    directory, "1.2.3-beta.1", ios_enabled=signed
                )
                self.assertEqual(len(assets), 24)


if __name__ == "__main__":
    unittest.main()
