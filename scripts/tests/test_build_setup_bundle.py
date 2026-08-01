from __future__ import annotations

import hashlib
import importlib.util
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "build_setup_bundle.py"
SPEC = importlib.util.spec_from_file_location("build_setup_bundle", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


class SetupBundleTests(unittest.TestCase):
    def test_rejects_unsafe_versions(self) -> None:
        for version in ("", "../bad", "v1/escape", "-starts-wrong"):
            with self.subTest(version=version), self.assertRaises(ValueError):
                MODULE.validate_version(version)

    def test_every_target_contains_only_expected_payload(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output_dir = Path(temporary)
            for target in MODULE.TARGETS:
                with self.subTest(target=target):
                    archive = MODULE.build(target, "0.1.0-test", output_dir)
                    self.assertTrue(archive.is_file())
                    self.assertTrue(archive.with_name(f"{archive.name}.sha256").is_file())
                    names, content = self._read_archive(archive)
                    prefix = f"dosehearth-setup-0.1.0-test-{target}/"
                    self.assertIn(f"{prefix}compose.yaml", names)
                    self.assertIn(f"{prefix}.env.example", names)
                    self.assertIn(f"{prefix}SHA256SUMS", names)
                    self.assertIn(f"{prefix}VERSION", names)
                    command = "dosehearth.ps1" if target.startswith("windows") else "dosehearth"
                    self.assertIn(f"{prefix}{command}", names)
                    self.assertFalse(any("node_modules" in name for name in names))
                    self.assertFalse(any("/.git/" in name for name in names))
                    self.assertNotIn(f"{prefix}.env", names)
                    self._verify_internal_manifest(prefix, content)

    @staticmethod
    def _read_archive(archive: Path) -> tuple[set[str], dict[str, bytes]]:
        if archive.suffix == ".zip":
            with zipfile.ZipFile(archive) as handle:
                names = set(handle.namelist())
                return names, {name: handle.read(name) for name in names}
        with tarfile.open(archive, "r:gz") as handle:
            members = [member for member in handle.getmembers() if member.isfile()]
            content = {
                member.name: handle.extractfile(member).read()  # type: ignore[union-attr]
                for member in members
            }
            return set(content), content

    def _verify_internal_manifest(self, prefix: str, content: dict[str, bytes]) -> None:
        manifest = content[f"{prefix}SHA256SUMS"].decode("utf-8")
        for line in manifest.splitlines():
            expected, relative = line.split("  ", 1)
            actual = hashlib.sha256(content[f"{prefix}{relative}"]).hexdigest()
            self.assertEqual(expected, actual, relative)


if __name__ == "__main__":
    unittest.main()
