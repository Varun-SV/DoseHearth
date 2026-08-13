#!/usr/bin/env python3
"""Generate the documentation site's Downloads page from the latest release.

The page is regenerated whenever the documentation is built, so publishing a
release is enough to update the website. A committed placeholder keeps local
`mkdocs build --strict` working before any release exists, and any failure to
reach the GitHub API falls back to that placeholder rather than breaking the
documentation build.
"""

from __future__ import annotations

import argparse
import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = REPO_ROOT / "docs" / "downloads.md"
DEFAULT_REPOSITORY = "Varun-SV/DoseHearth"
API_ROOT = "https://api.github.com"
TIMEOUT_SECONDS = 20

# Ordered: the first matching rule wins, so the Docker bundle rule must come
# before the per-OS rules. Its archives carry an OS name too.
PLATFORM_RULES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "docker",
        "Docker Compose bundle",
        ("dosehearth-setup-",),
    ),
    ("windows", "Windows", ("-windows-",)),
    ("macos", "macOS", ("-macos-",)),
    ("linux", "Linux", ("-linux-",)),
)

# Matching precedence above is not the order a visitor should read. Native
# installers are the headline; the Docker bundle is the fallback for people who
# already run Compose.
DISPLAY_ORDER = ("windows", "macos", "linux", "docker")

VERIFICATION_ASSETS = ("SHA256SUMS", ".spdx.json", ".provenance.json", ".intoto.jsonl")
NOTICE_ASSETS = ("EARLY-RELEASE-NOTICE.md",)

PLACEHOLDER = """# Downloads

No DoseHearth release has been published yet.

This page is generated from the latest published GitHub Release. It will list
the installers for every supported platform as soon as a version is released.

Until then, follow [Getting started](getting-started.md) to run DoseHearth from
a source checkout with Docker Compose.
"""


def human_size(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    value = float(num_bytes)
    for unit in ("KB", "MB", "GB"):
        value /= 1024
        if value < 1024:
            return f"{value:.1f} {unit}"
    return f"{value:.1f} TB"


def classify(asset_name: str) -> str | None:
    """Return the platform group for an installer asset, or None if the asset
    is metadata rather than something a person downloads to install."""

    if asset_name in NOTICE_ASSETS:
        return None
    if any(marker in asset_name for marker in VERIFICATION_ASSETS):
        return None
    for key, _label, markers in PLATFORM_RULES:
        if any(marker in asset_name for marker in markers):
            return key
    return None


def _request(url: str, token: str | None) -> Any:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "dosehearth-downloads-page",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_latest_release(repository: str, token: str | None) -> dict[str, Any] | None:
    """Return the newest published release, or None when there is not one.

    `releases/latest` excludes prereleases, and every DoseHearth release will be
    a prerelease for some time, so the full list is filtered instead.
    """

    try:
        releases = _request(f"{API_ROOT}/repos/{repository}/releases?per_page=20", token)
    except (urllib.error.URLError, urllib.error.HTTPError, ValueError, OSError):
        return None
    if not isinstance(releases, list):
        return None
    published = [
        release
        for release in releases
        if isinstance(release, dict) and not release.get("draft") and release.get("published_at")
    ]
    if not published:
        return None
    return max(published, key=lambda release: str(release.get("published_at")))


def fetch_is_private(repository: str, token: str | None) -> bool:
    """Private repositories serve release assets only to authenticated users,
    which changes what the page should promise a visitor."""

    try:
        data = _request(f"{API_ROOT}/repos/{repository}", token)
    except (urllib.error.URLError, urllib.error.HTTPError, ValueError, OSError):
        return True
    return bool(data.get("private", True))


def _asset_rows(assets: list[dict[str, Any]], key: str) -> list[str]:
    rows = []
    for asset in sorted(assets, key=lambda item: str(item.get("name", ""))):
        name = str(asset.get("name", ""))
        if classify(name) != key:
            continue
        url = asset.get("browser_download_url", "")
        size = human_size(int(asset.get("size", 0) or 0))
        rows.append(f"| [`{name}`]({url}) | {size} |")
    return rows


def render(release: dict[str, Any], repository: str, *, is_private: bool) -> str:
    tag = str(release.get("tag_name", ""))
    name = str(release.get("name") or tag)
    published = str(release.get("published_at", ""))[:10]
    release_url = str(release.get("html_url", f"https://github.com/{repository}/releases"))
    assets: list[dict[str, Any]] = [
        asset for asset in release.get("assets", []) if isinstance(asset, dict)
    ]

    lines = [
        "# Downloads",
        "",
        f"**{name}** — released {published} — "
        f"[release notes and full asset list]({release_url})",
        "",
    ]

    if release.get("prerelease"):
        lines += [
            '!!! warning "Pre-release"',
            "    This is a pre-release build. DoseHearth has not been through a security",
            "    assessment and has no backup or upgrade path. Use synthetic data only, and",
            "    do not rely on it for medication decisions.",
            "",
        ]

    if is_private:
        lines += [
            '!!! note "Sign-in required"',
            "    The DoseHearth repository is private, so these links serve a download only",
            "    to a signed-in GitHub account that has access to it. They will become",
            "    public downloads when the repository does.",
            "",
        ]

    labels = {key: label for key, label, _markers in PLATFORM_RULES}
    any_assets = False
    for key in DISPLAY_ORDER:
        rows = _asset_rows(assets, key)
        if not rows:
            continue
        any_assets = True
        lines += [f"## {labels[key]}", "", "| File | Size |", "| --- | --- |", *rows, ""]

    if not any_assets:
        lines += [
            "This release does not have downloadable installers attached.",
            "",
        ]

    checksums = next(
        (asset for asset in assets if str(asset.get("name", "")) == "SHA256SUMS"),
        None,
    )
    if checksums:
        lines += [
            "## Verify your download",
            "",
            f"Every asset is covered by [`SHA256SUMS`]({checksums.get('browser_download_url')}).",
            "Download it alongside the installer and check the file before running it:",
            "",
            "```bash",
            "sha256sum --check --ignore-missing SHA256SUMS",
            "```",
            "",
            "On macOS use `shasum -a 256 --check --ignore-missing SHA256SUMS`, and on",
            "Windows use `Get-FileHash` and compare the hash by eye.",
            "",
        ]

    lines += [
        "## Which one do I want?",
        "",
        "| You are | Take |",
        "| --- | --- |",
        "| Installing on a Windows machine | The Windows `.msi` |",
        "| Installing on a Mac | The macOS `.pkg` |",
        "| Installing on Debian/Ubuntu or RPM Linux | The matching `.deb` or `.rpm` |",
        "| Installing on Arch Linux / Arch Linux ARM | The matching `.pkg.tar.zst`; use the `PKGBUILD` bundle to rebuild it |",
        "| Already running Docker | The Docker Compose bundle |",
        "",
        "See [Installation](installation.md) for what the installer does and how to",
        "reach the server once it is running.",
        "",
    ]
    return "\n".join(lines)


def build_page(repository: str, token: str | None) -> str:
    release = fetch_latest_release(repository, token)
    if release is None:
        return PLACEHOLDER
    return render(release, repository, is_private=fetch_is_private(repository, token))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repository",
        default=os.getenv("GITHUB_REPOSITORY", DEFAULT_REPOSITORY),
        help="owner/repo to read releases from",
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    token = os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN")
    page = build_page(args.repository, token)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(page, encoding="utf-8")
    if page == PLACEHOLDER:
        print(f"{args.output}: no published release found; wrote the placeholder page")
    else:
        print(f"{args.output}: generated from the latest published release")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
