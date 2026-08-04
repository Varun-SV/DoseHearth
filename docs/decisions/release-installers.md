# Release installers

- **Status:** Accepted
- **Date:** 2026-08-02

## Context

An operating-system package can look like a complete installer even when it only carries a Docker Compose payload. DoseHearth needs a clear boundary between short-lived engineering artifacts and installers that users can trust as part of a qualified release.

The project also needs cross-platform release automation similar in shape to Cascade-AI: build on the target operating system, attach installers to a versioned GitHub Release, and support an idempotent manual rebuild. DoseHearth adds stricter release gates because it coordinates sensitive health records and medication administration.

## Decision

Official Windows, Linux, macOS, Synology, QNAP, TrueNAS, Android, and iOS assets are created and published only as part of a coordinated versioned DoseHearth release. Pull requests may validate packaging definitions, but their short-lived artifacts are never presented as downloads for end users.

The release workflow creates or updates a draft release, builds the native matrix, installs each resulting package in a clean environment, and exercises first run, database initialization, service supervision, upgrade, rollback, backup/restore, and uninstall-with-data-retention. The release becomes public only after all mandatory jobs succeed and its assets have the required signatures, checksums, SBOMs, and provenance.

The native installer contains the server runtime and web administration assets and does not require Docker. It offers these setup profiles:

1. Single household with embedded SQLite.
2. Multiple households or care organization with bundled, DoseHearth-managed PostgreSQL by default.
3. Multiple households or care organization connected to a supported external PostgreSQL service.

Docker Compose and container images remain optional, clearly labelled release assets for operators who prefer containers.

The release workflow is installed while the repository uses `0.1.0-dev.0`; development-class versions skip release creation completely. A later protected pull request changes the shared product version when the complete product is qualified. Early releases require a permanent Android update key. Other unavailable publisher/store accounts may be bootstrapped with conspicuous warnings or an explicit unavailable notice; as soon as a complete credential group exists, its signing or submission becomes mandatory.

## Consequences

- The public documentation must say that no native installer exists until the first qualified release is published.
- A native-looking engineering prototype cannot be advertised as an end-user installer.
- A failed platform build cannot leave a partially populated public release.
- Release reruns must be idempotent and must not overwrite a different version's assets.
- Code signing, notarization, Linux repository trust, SBOM generation, provenance, and installer lifecycle tests are release requirements.
- The website links only to published release assets, never expiring workflow artifacts.
