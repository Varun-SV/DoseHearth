from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "release" / "build_downloads_page.py"
SPEC = importlib.util.spec_from_file_location("dosehearth_downloads_page", MODULE_PATH)
assert SPEC and SPEC.loader
downloads = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = downloads
SPEC.loader.exec_module(downloads)


def asset(name: str, size: int = 1024) -> dict[str, object]:
    return {
        "name": name,
        "size": size,
        "browser_download_url": f"https://example.invalid/{name}",
    }


RELEASE = {
    "tag_name": "v0.1.0-alpha.1",
    "name": "DoseHearth 0.1.0-alpha.1",
    "published_at": "2026-08-05T10:00:00Z",
    "html_url": "https://github.com/Varun-SV/DoseHearth/releases/tag/v0.1.0-alpha.1",
    "prerelease": True,
    "assets": [
        asset("DoseHearth-Server-0.1.0-alpha.1-windows-x64-UNSIGNED.msi", 40 * 1024 * 1024),
        asset("DoseHearth-Server-0.1.0-alpha.1-macos-arm64-UNSIGNED.pkg"),
        asset("DoseHearth-Server-0.1.0-alpha.1-linux-x64-UNSIGNED-amd64.deb"),
        asset("dosehearth-setup-0.1.0-alpha.1-linux-x86_64.tar.gz"),
        asset("SHA256SUMS"),
        asset("dosehearth-0.1.0-alpha.1.spdx.json"),
        asset("EARLY-RELEASE-NOTICE.md"),
    ],
}


class ClassifyTests(unittest.TestCase):
    def test_installers_are_grouped_by_platform(self) -> None:
        self.assertEqual(
            downloads.classify("DoseHearth-Server-1.0.0-windows-x64.msi"), "windows"
        )
        self.assertEqual(downloads.classify("DoseHearth-Server-1.0.0-macos-arm64.pkg"), "macos")
        self.assertEqual(
            downloads.classify("DoseHearth-Server-1.0.0-linux-x64-UNSIGNED-amd64.deb"), "linux"
        )

    def test_docker_bundle_wins_over_its_os_name(self) -> None:
        """The bundle archives contain an OS name, so ordering matters: a
        Linux Compose bundle must not be listed as a Linux installer."""

        self.assertEqual(
            downloads.classify("dosehearth-setup-1.0.0-linux-x86_64.tar.gz"), "docker"
        )
        self.assertEqual(
            downloads.classify("dosehearth-setup-1.0.0-windows-x86_64.zip"), "docker"
        )

    def test_metadata_is_not_offered_as_an_installer(self) -> None:
        for name in ("SHA256SUMS", "dosehearth-1.0.0.spdx.json", "EARLY-RELEASE-NOTICE.md"):
            self.assertIsNone(downloads.classify(name), name)


class RenderTests(unittest.TestCase):
    def test_every_platform_section_is_present(self) -> None:
        page = downloads.render(RELEASE, "Varun-SV/DoseHearth", is_private=False)
        for heading in ("## Windows", "## macOS", "## Linux", "## Docker Compose bundle"):
            self.assertIn(heading, page)

    def test_native_installers_are_listed_before_the_docker_fallback(self) -> None:
        page = downloads.render(RELEASE, "Varun-SV/DoseHearth", is_private=False)
        order = [
            page.index(heading)
            for heading in ("## Windows", "## macOS", "## Linux", "## Docker Compose bundle")
        ]
        self.assertEqual(order, sorted(order))

    def test_assets_link_to_their_download_url(self) -> None:
        page = downloads.render(RELEASE, "Varun-SV/DoseHearth", is_private=False)
        self.assertIn(
            "https://example.invalid/DoseHearth-Server-0.1.0-alpha.1-windows-x64-UNSIGNED.msi",
            page,
        )

    def test_prerelease_carries_a_safety_warning(self) -> None:
        page = downloads.render(RELEASE, "Varun-SV/DoseHearth", is_private=False)
        self.assertIn("Pre-release", page)
        self.assertIn("synthetic data only", page)

    def test_private_repository_says_sign_in_is_required(self) -> None:
        page = downloads.render(RELEASE, "Varun-SV/DoseHearth", is_private=True)
        self.assertIn("Sign-in required", page)

    def test_public_repository_omits_the_sign_in_note(self) -> None:
        page = downloads.render(RELEASE, "Varun-SV/DoseHearth", is_private=False)
        self.assertNotIn("Sign-in required", page)

    def test_checksum_instructions_appear_when_sums_are_attached(self) -> None:
        page = downloads.render(RELEASE, "Varun-SV/DoseHearth", is_private=False)
        self.assertIn("Verify your download", page)
        self.assertIn("sha256sum --check", page)

    def test_release_without_installers_says_so(self) -> None:
        empty = {**RELEASE, "assets": [asset("SHA256SUMS")]}
        page = downloads.render(empty, "Varun-SV/DoseHearth", is_private=False)
        self.assertIn("does not have downloadable installers", page)

    def test_internal_links_stay_relative_for_a_strict_docs_build(self) -> None:
        page = downloads.render(RELEASE, "Varun-SV/DoseHearth", is_private=False)
        self.assertIn("(installation.md)", page)


class LatestReleaseTests(unittest.TestCase):
    def test_newest_published_release_wins(self) -> None:
        releases = [
            {"tag_name": "old", "published_at": "2026-01-01T00:00:00Z", "draft": False},
            {"tag_name": "new", "published_at": "2026-08-01T00:00:00Z", "draft": False},
        ]
        downloads._request = lambda url, token: releases  # type: ignore[assignment]
        self.assertEqual(
            downloads.fetch_latest_release("owner/repo", None)["tag_name"], "new"
        )

    def test_drafts_are_ignored(self) -> None:
        releases = [{"tag_name": "draft", "published_at": "2026-08-01T00:00:00Z", "draft": True}]
        downloads._request = lambda url, token: releases  # type: ignore[assignment]
        self.assertIsNone(downloads.fetch_latest_release("owner/repo", None))

    def test_unreachable_api_falls_back_to_the_placeholder(self) -> None:
        """A network failure must not break the documentation build."""

        def explode(url: str, token: str | None) -> object:
            raise OSError("network unavailable")

        downloads._request = explode  # type: ignore[assignment]
        self.assertIsNone(downloads.fetch_latest_release("owner/repo", None))
        self.assertEqual(downloads.build_page("owner/repo", None), downloads.PLACEHOLDER)


class HumanSizeTests(unittest.TestCase):
    def test_sizes_are_readable(self) -> None:
        self.assertEqual(downloads.human_size(512), "512 B")
        self.assertEqual(downloads.human_size(2048), "2.0 KB")
        self.assertEqual(downloads.human_size(5 * 1024 * 1024), "5.0 MB")


class OutputTests(unittest.TestCase):
    def test_placeholder_is_written_when_there_is_no_release(self) -> None:
        def explode(url: str, token: str | None) -> object:
            raise OSError("network unavailable")

        downloads._request = explode  # type: ignore[assignment]
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "downloads.md"
            output.write_text(downloads.build_page("owner/repo", None), encoding="utf-8")
            self.assertIn("No DoseHearth release has been published yet", output.read_text())


if __name__ == "__main__":
    unittest.main()
