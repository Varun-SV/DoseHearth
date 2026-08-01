# Release engineering

## Workflow boundaries

| Workflow | Pull request | Main branch | Version tag or manual run |
| --- | --- | --- | --- |
| CI | Test server, web, mobile, and container builds | Repeat validation | Not a release mechanism |
| Documentation | Strict MkDocs build | Build and deploy public Pages site | Manual main-branch redeploy allowed |
| Dependency security | Audit Python and npm dependencies | Repeat audit | Weekly scheduled audit |
| Server setup packages | Validate scripts and build every portable archive | No publication | Generate portable bundles and native packages as workflow artifacts |

No workflow creates a public application release. DoseHearth's product policy requires the complete release gates to pass before distribution.

## Generated setup matrix

```mermaid
flowchart TD
  S["Tracked deployment source"] --> P["Deterministic payload builder"]
  P --> A["Portable ZIP and TAR.GZ"]
  P --> N["Native package staging"]
  N --> W["Windows MSI"]
  N --> L["Linux DEB and RPM"]
  N --> M["macOS PKG"]
```

Every portable archive contains a `SHA256SUMS` manifest. The workflow also writes a checksum beside each native package. Signing and provenance are intentionally separate release gates because unsigned development artifacts must never look production-trusted.

## Triggering package generation

Use **Actions → Server setup packages → Run workflow** and supply a semantic version without the leading `v`. A `v*` tag also triggers generation after release policy approval. Pull requests build portable bundles for validation but skip native packaging to control runner cost.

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
