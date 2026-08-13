from __future__ import annotations

import hashlib
import importlib.util
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "release" / "build_arch_pkgbuild_bundle.py"
SPEC = importlib.util.spec_from_file_location("dosehearth_arch_pkgbuild", MODULE_PATH)
assert SPEC and SPEC.loader
arch_bundle = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = arch_bundle
SPEC.loader.exec_module(arch_bundle)


class ArchPkgbuildBundleTests(unittest.TestCase):
    def test_pkgver_makes_semver_prerelease_arch_safe(self) -> None:
        self.assertEqual(arch_bundle.pkgver("1.2.3-alpha.4"), "1.2.3_alpha.4")
        self.assertEqual(arch_bundle.pkgver("1.2.3"), "1.2.3")

    def test_install_script_reuses_nfpm_hook_sources(self) -> None:
        rendered = arch_bundle.render_install_script().decode("utf-8")
        for function_name, path in arch_bundle.HOOK_SCRIPTS.items():
            self.assertIn(f"function {function_name}()", rendered)
            self.assertIn(path.read_text(encoding="utf-8").strip(), rendered)
        self.assertEqual(rendered.count("DoseHearth Server is installed; Docker is not required."), 1)
        self.assertEqual(rendered.count("DoseHearth Server was upgraded."), 1)

    def test_bundle_is_arch_specific_and_pins_portable_checksum(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            portable = root / "DoseHearth-Server-1.2.3-linux-x64-UNSIGNED.tar.gz"
            portable.write_bytes(b"portable-dosehearth")
            output = arch_bundle.build_bundle("1.2.3", "x64", portable, root / "out")
            self.assertEqual(
                output.name,
                "DoseHearth-Server-1.2.3-linux-x64-PKGBUILD.tar",
            )
            with tarfile.open(output, "r") as archive:
                names = sorted(member.name for member in archive.getmembers())
                pkgbuild_member = next(member for member in archive.getmembers() if member.name.endswith("/PKGBUILD"))
                install_member = next(
                    member for member in archive.getmembers() if member.name.endswith("/dosehearth.install")
                )
                pkgbuild_file = archive.extractfile(pkgbuild_member)
                install_file = archive.extractfile(install_member)
                assert pkgbuild_file is not None
                assert install_file is not None
                pkgbuild = pkgbuild_file.read().decode("utf-8")
                install_script = install_file.read()
            self.assertEqual(len(names), 6)
            self.assertIn("arch=('x86_64')", pkgbuild)
            self.assertIn(portable.name, pkgbuild)
            self.assertIn(hashlib.sha256(portable.read_bytes()).hexdigest(), pkgbuild)
            self.assertIn(hashlib.sha256(install_script).hexdigest(), pkgbuild)
            self.assertNotIn("_release_version", pkgbuild)
            self.assertNotRegex(pkgbuild, r"@[A-Z][A-Z0-9_]*@")

    def test_missing_portable_archive_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaisesRegex(ValueError, "missing or empty"):
                arch_bundle.build_bundle(
                    "1.2.3",
                    "arm64",
                    root / "missing.tar.gz",
                    root / "out",
                )


if __name__ == "__main__":
    unittest.main()
