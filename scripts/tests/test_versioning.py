from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "release" / "versioning.py"
SPEC = importlib.util.spec_from_file_location("dosehearth_versioning", MODULE_PATH)
assert SPEC and SPEC.loader
versioning = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = versioning
SPEC.loader.exec_module(versioning)


class VersioningTests(unittest.TestCase):
    def test_release_classification(self) -> None:
        self.assertTrue(versioning.parse_version("1.2.3").release_enabled)
        self.assertTrue(versioning.parse_version("1.2.3-alpha.1").release_enabled)
        self.assertFalse(versioning.parse_version("1.2.3-dev.0").release_enabled)

    def test_msi_version_drops_semver_suffix(self) -> None:
        info = versioning.parse_version("2.4.6-beta.3")
        self.assertEqual(info.msi_version, "2.4.6")
        self.assertEqual(info.msi_version_for_build(172), "2.4.172")

    def test_rejects_invalid_or_ambiguous_versions(self) -> None:
        for value in (
            "v1.2.3",
            "1.2",
            "1.2.3-01",
            "01.2.3",
            "1.2.3 beta",
            "1.2.3+build.7",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                versioning.parse_version(value)

    def test_read_version_trims_single_newline(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "VERSION"
            path.write_text("0.9.0-alpha.2\n", encoding="utf-8")
            self.assertEqual(versioning.read_version(path).value, "0.9.0-alpha.2")


if __name__ == "__main__":
    unittest.main()
