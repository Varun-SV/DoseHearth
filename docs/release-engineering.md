# Release engineering

## Installed workflow boundaries

| Workflow | Pull request | Main branch | Publication |
| --- | --- | --- | --- |
| CI | Test server, web, mobile, containers, version sync, and release definitions | Repeat validation | Never |
| Documentation | Strict MkDocs build | Deploy public Pages site | Documentation only |
| Dependency security | Audit Python and npm dependencies | Repeat and scheduled audit | Never |
| Developer Docker setup bundles | Build short-lived source archives | No automatic run | Never |
| Coordinated product release | No build | Runs only when `VERSION` changes on `main`, or on a manual rebuild | Draft first; published only after every required job succeeds |

The tracked version is read from `VERSION` (currently `0.1.8`). A prerelease identifier containing
`dev`, `development`, or `snapshot` disables every release job. Other versions create a private
draft first and publish only after the exact required asset set succeeds.

## Atomic release flow

```mermaid
flowchart TD
  V["Protected VERSION PR"] --> C["Credential and version preflight"]
  C --> D["Private draft release"]
  D --> B["Required platform builds"]
  B --> T["Package lifecycle tests"]
  T --> A["Exact asset matrix, checksums, SPDX, provenance"]
  A --> P["Automatic publication"]
```

The workflow never publishes a partial asset set. Builds communicate through short-lived Actions artifacts; only the final job may replace assets on the private draft. It compares the exact local and remote filenames before changing the draft to published. A failed build, lifecycle test, store submission, checksum, supported attestation, upload, or comparison leaves the release as a draft. While the repository itself is private, a published release remains visible only to people who can access the repository.

Every release includes an SPDX manifest and an in-toto/SLSA provenance statement whose digests are covered by `SHA256SUMS`. GitHub-hosted cryptographic artifact attestations run automatically for a public repository. GitHub currently limits attestations for private repositories by plan; a private Enterprise repository can opt in by setting the repository variable `ENABLE_GITHUB_ATTESTATIONS=true`. The unsigned provenance statement is labelled as evidence, not misrepresented as a cryptographic attestation.

## Required release matrix

| Family | Official outputs | Architecture policy |
| --- | --- | --- |
| Windows desktop | MSI, portable ZIP, Windows service | x64 and ARM64 |
| Windows Server | MSI and portable ZIP | Every architecture officially supported by the selected Windows Server release |
| macOS | PKG, portable ZIP, launchd service | Intel and Apple silicon |
| Linux | DEB, RPM, pacman `.pkg.tar.zst`, PKGBUILD source bundle, TAR.GZ, systemd service | x64 and ARM64 |
| Android | Release-mode APK and AAB | Android-supported ARM/x64 payloads in the Flutter build |
| iOS | Explicitly unsigned qualification `.app.zip` | arm64 device build; not an installable distribution |

Where an operating system does not officially support both CPU families, that operating system's official architecture is the release-blocking target.

`VERSION` accepts Semantic Versioning without build metadata. A shared build number — `1000 +` the commit count of the built commit, from `python scripts/release/versioning.py build-number` (requires full history, `fetch-depth: 0`) — becomes the numeric Windows and macOS installer revision and the Android versionCode. The release workflow and the manual **Family build** workflow both use it, so their builds form one rising sequence: prerelease upgrades stay ordered even where a platform cannot represent `alpha` or `beta` in its native version field, and a family build never blocks a later official release as a downgrade. The base of 1000 keeps every new build above the earlier per-run numbers.

NAS packages, a registry-published server container, and mobile store submissions are not part of
this pre-alpha matrix. The Android artifact is installable for controlled testing but may use the
development key. The iOS archive is intentionally not installable until Apple distribution
credentials and provisioning are supplied in a future workflow.

## Signing policy

Windows and Apple credential groups are optional only while they are wholly absent:

- Missing Windows publisher credentials produce conspicuously `UNSIGNED` MSI/ZIP assets.
- Missing Apple Developer ID credentials produce `UNSIGNED` PKG/ZIP assets and skip notarization.
- Once a credential group is partially configured, preflight fails closed, because that usually
  means a secret was renamed or dropped rather than deliberately omitted.
- Once a group is fully configured, its signing becomes mandatory.

Android similarly uses the configured permanent update key only when all four
`ANDROID_RELEASE_*` secrets are present; otherwise filenames say `DEVELOPMENT-SIGNED`. The current
iOS job always says `UNSIGNED-QUALIFICATION`. A dependable distribution must add and qualify a
signed IPA/TestFlight path before the early-release warning can be removed.

Remote mobile wake-ups require the complete repository-variable group
`DOSEHEARTH_FIREBASE_API_KEY`, `DOSEHEARTH_FIREBASE_PROJECT_ID`,
`DOSEHEARTH_FIREBASE_MESSAGING_SENDER_ID`, `DOSEHEARTH_FIREBASE_ANDROID_APP_ID`, and
`DOSEHEARTH_FIREBASE_IOS_APP_ID`. Preflight rejects a partial group. With no group, the apps are
deliberately local-reminders-only and the early-release notice says so.

## Cutting a release

The release workflow is triggered by the `VERSION` file, and no tag is created by hand.
The coordinated server, relay, web, lockfile, and mobile manifests must match `VERSION`
before merge because release preflight validates them as one product version.

1. Open a pull request that changes `VERSION` and the coordinated product manifests to the
   version you intend to ship, for example `0.1.8-alpha.1`. Run
   `python scripts/release/versioning.py check` before merging.
2. Merge it. Pushing `VERSION` to `main` starts the `Coordinated product release`
   workflow.
3. The workflow validates the version, creates a private draft release, builds
   every required asset, verifies the complete asset matrix, and only then
   publishes the release.
4. Publishing triggers a documentation rebuild, which regenerates
   [Downloads](downloads.md) from the new release and redeploys the site.

A development version — any prerelease identifier containing `dev`, such as
`0.1.8-dev.0` — classifies as `release_enabled=false`. The workflow runs
its checks and stops without creating a tag, release, or asset. That is what
keeps day-to-day merges from publishing anything.

### What a release contains

| Group | Assets |
| --- | --- |
| Windows | MSI and portable ZIP, x64 and ARM64 |
| macOS | PKG and portable ZIP, Intel and Apple silicon |
| Linux | DEB, RPM, pacman `.pkg.tar.zst`, PKGBUILD bundle, and TAR.GZ, x64 and ARM64 |
| Docker Compose | Portable source bundles for Linux, macOS, and Windows |
| Android | APK and AAB, permanently or development signed as labelled |
| iOS | Unsigned release-mode qualification application ZIP |
| Verification | `SHA256SUMS`, an SPDX SBOM, and an in-toto provenance statement |

For pacman packaging, x86_64 targets Arch Linux while aarch64 targets Arch Linux ARM / compatible pacman-based aarch64 systems. Both are built from the same tested native runtime payload. Pacman packages use `sysusers.d`/`tmpfiles.d` for the service identity and retained data directory and intentionally do not auto-enable `dosehearth.service`. Each architecture also receives a versioned PKGBUILD bundle whose checksums pin the matching portable Linux archive.

`packaging/release/asset-policy.json` is the executable definition of that list.
The publish job refuses to release unless every pattern matches exactly one
non-empty asset, so a platform that silently failed to build blocks the release
rather than shipping a partial one.

### The Downloads page

`scripts/release/build_downloads_page.py` regenerates `docs/downloads.md` from
the latest published release each time the documentation is built. A committed
placeholder keeps `mkdocs build --strict` working before the first release, and
an unreachable API falls back to that placeholder rather than failing the build.

While the repository is private, GitHub serves release assets only to signed-in
accounts with access, and the generated page says so. The note disappears on its
own when the repository becomes public, because the script reads the
repository's visibility rather than a hardcoded setting.

## Lifecycle evidence

Each native runner first executes the packaged server's `doctor` command and health endpoint. Release jobs then install the native service package, verify health, restart the service, uninstall it, and assert that the data probe remains. Windows and macOS tests execute on their matching native CPU runners; Linux runs on native x64 and ARM64 runners.

These tests validate packaging mechanics. They do not waive product-level gates such as a live
PostgreSQL replacement-restore drill, mobile signing/real-device behavior, integration coverage,
accessibility, OCR/language qualification, or independent security/safety/legal assessment. A
non-development `VERSION` pull request must not be treated as a dependable product release until
those gates are complete, even if the early-release pipeline can technically publish it.

## Rebuild behavior

A manual run rebuilds the current `VERSION`. It may reuse an existing private draft and replace its asset set only after all builds succeed. It refuses to modify an already-published release. Published versions are immutable; corrections require a new version.
