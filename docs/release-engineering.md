# Release engineering

## Workflow boundaries

| Workflow | Pull request | Main branch | Version tag or manual run |
| --- | --- | --- | --- |
| CI | Test server, web, mobile, and container builds | Repeat validation | Not a release mechanism |
| Documentation | Strict MkDocs build | Build and deploy public Pages site | Manual main-branch redeploy allowed |
| Dependency security | Audit Python and npm dependencies | Repeat audit | Weekly scheduled audit |
| Server setup packages | Validate Docker-backed packaging prototypes | No publication | Generate temporary engineering artifacts only |
| Release installers | Validate native packaging without publication | No publication | Build, verify, sign, and attach native installers to a qualified draft release |

The release-installer workflow is an accepted target and is not implemented yet. No current workflow creates a public application release. DoseHearth's product policy requires the complete release gates to pass before distribution.

## Accepted release flow

```mermaid
flowchart TD
  V["Approved version change"] --> D["Draft GitHub Release"]
  D --> B["Native build matrix"]
  B --> T["Clean install, upgrade, and recovery tests"]
  T --> S["Sign, checksum, SBOM, and provenance"]
  S --> P["Publish release and installers"]
```

Official assets include Windows MSI and portable ZIP, Linux x64/ARM64 DEB, RPM, and TAR.GZ, and macOS Intel/Apple-silicon PKG outputs. Docker Compose and container images remain optional, separately labelled release assets.

Pull requests may build short-lived unsigned artifacts for validation. A release stays draft until every required platform passes clean installation, first-run database initialization, service restart, upgrade, rollback, backup/restore, and uninstall-with-data-retention tests. Published assets include checksums, SBOMs, provenance, and the required platform signatures.

## Current packaging prototypes

The current `Server setup packages` workflow packages the Compose deployment source. Its outputs require Docker, expire as Actions artifacts, and are never official installers. This boundary prevents a native-looking file extension from being mistaken for a Docker-free product release.

## Triggering package generation

Use **Actions → Server setup packages → Run workflow** only to test the current engineering prototypes. Its `v*` trigger does not constitute a product release and must be removed or repurposed when the native release workflow is implemented.

## Pages activation

The repository owner must perform the one-time GitHub setting after merging the workflow:

1. Open **Settings → Pages**.
2. Under **Build and deployment**, select **GitHub Actions**.
3. Keep the `github-pages` environment restricted to `main`.
4. Remember that this documentation site is public even though the source repository remains private.

Expected URL: `https://varun-sv.github.io/DoseHearth/`.

## Required future hardening

- Pin third-party actions by reviewed immutable commit SHA.
- Generate SBOMs for images and packages.
- Sign container images and checksums with keyless provenance.
- Sign MSI packages and macOS packages; notarize macOS artifacts.
- Sign Linux repositories and publish verified metadata.
- Test clean install, upgrade, rollback, uninstall-with-data-retention, backup, and restore on every supported platform.
