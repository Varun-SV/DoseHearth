# Release engineering

## Installed workflow boundaries

| Workflow | Pull request | Main branch | Publication |
| --- | --- | --- | --- |
| CI | Test server, web, mobile, containers, version sync, and release definitions | Repeat validation | Never |
| Documentation | Strict MkDocs build | Deploy public Pages site | Documentation only |
| Dependency security | Audit Python and npm dependencies | Repeat and scheduled audit | Never |
| Developer Docker setup bundles | Build short-lived source archives | No automatic run | Never |
| Coordinated product release | No build | Runs only when `VERSION` changes on `main`, or on a manual rebuild | Draft first; published only after every required job succeeds |

The tracked version is currently `0.1.0-dev.0`. A prerelease identifier containing `dev`, `development`, or `snapshot` disables every release job. Therefore merging the release-engineering pull request installs the pipeline but cannot create a tag, draft, package, image, store submission, or published release.

## Atomic release flow

```mermaid
flowchart TD
  V["Protected VERSION PR"] --> C["Credential and version preflight"]
  C --> D["Private draft release"]
  D --> B["Required platform builds"]
  B --> T["Package lifecycle tests"]
  T --> S["Configured store submissions"]
  S --> A["Exact asset matrix, checksums, SPDX, provenance"]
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
| Linux | DEB, RPM, TAR.GZ, systemd service | x64 and ARM64 |

Where an operating system does not officially support both CPU families, that operating system's official architecture is the release-blocking target.

`VERSION` accepts Semantic Versioning without build metadata. GitHub's monotonically increasing run number becomes the numeric Windows and macOS installer revision, so prerelease upgrades remain ordered even where a platform cannot represent `alpha` or `beta` in its native version field.

NAS packages, the release container, and the mobile store builds are not part of the release matrix. The mobile clients are still a shell that does not talk to the server, so there is nothing to publish for them yet.

## Signing policy

Windows and Apple credential groups are optional only while they are wholly absent:

- Missing Windows publisher credentials produce conspicuously `UNSIGNED` MSI/ZIP assets.
- Missing Apple Developer ID credentials produce `UNSIGNED` PKG/ZIP assets and skip notarization.
- Once a credential group is partially configured, preflight fails closed, because that usually
  means a secret was renamed or dropped rather than deliberately omitted.
- Once a group is fully configured, its signing becomes mandatory.

## Lifecycle evidence

Each native runner first executes the packaged server's `doctor` command and health endpoint. Release jobs then install the native service package, verify health, restart the service, uninstall it, and assert that the data probe remains. Windows and macOS tests execute on their matching native CPU runners; Linux runs on native x64 and ARM64 runners.

These tests validate packaging mechanics. They do not waive product-level gates such as complete authentication, encrypted backups, scheduled restore tests, schema rollback, accessibility, OCR qualification, or independent security assessment. A non-development `VERSION` pull request must not be approved until those product gates are complete.

## Rebuild behavior

A manual run rebuilds the current `VERSION`. It may reuse an existing private draft and replace its asset set only after all builds succeed. It refuses to modify an already-published release. Published versions are immutable; corrections require a new version.
