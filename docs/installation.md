# Installation

## Release availability

DoseHearth has not published an end-user release. The build pipeline described here produces Windows, macOS, and Linux packages, but nothing has been released and the project must not be used with production health data.

!!! success "Official installers are Docker-free"
    A published DoseHearth installer contains the server executable, the local web administration interface, and background-service integration. Installing Docker is **not** a prerequisite.

| Release route | Architectures | User installs Docker? |
| --- | --- | --- |
| Windows desktop MSI or portable ZIP | x64, ARM64 | No |
| Windows Server MSI or portable ZIP | Official Windows Server architecture | No |
| macOS PKG or portable ZIP | Intel, Apple silicon | No |
| Linux DEB, RPM, or TAR.GZ | x64, ARM64 | No |
| Docker Compose | x64, ARM64 | Yes; optional operator route |

The [Downloads](downloads.md) page lists the assets from the most recent published release, grouped by platform, and is regenerated whenever a release is published. Only assets attached to a published, versioned [GitHub Release](https://github.com/Varun-SV/DoseHearth/releases) are official downloads. Expiring Actions artifacts and developer bundles are not installers.

## What the native installer does

- Installs the DoseHearth server runtime and embedded web administration assets.
- Registers a Windows service, Linux systemd service, or macOS launch daemon as appropriate.
- Binds the administration service to `127.0.0.1:8765` by default.
- Keeps the household data directory when the application is uninstalled.
- Displays a clear early-release warning when the platform publisher certificate is not yet configured.

The native package uses the embedded SQLite profile and creates the database on first start. The first-run wizard then creates the household and its first manager account. Selecting managed or external PostgreSQL for multi-household and care-organization installations is still configured by hand through `DOSEHEARTH_DATABASE_URL`.

## Current source evaluation

Contributors can currently exercise the incomplete stack from a source checkout with Docker Compose. This is a development route, not a prerequisite inherited by future installers:

```bash
cp .env.example .env
# Replace every CHANGE_ME value.
docker compose config --quiet
docker compose up --build
```

The `Developer Docker setup bundles` workflow produces short-lived ZIP/TAR.GZ copies of this source route. It never publishes releases and never produces native-looking MSI, DEB, RPM, PKG, SPK, or QPKG files.

## Connecting securely

The installed service is deliberately local-only. For another device to connect:

1. Prefer a household VPN such as WireGuard or Tailscale; or
2. Configure a trusted reverse proxy, valid certificate, DNS, and direct HTTPS.

Do not expose port 8765 directly to the internet. Remote-access and TLS setup must be reviewed before real household use becomes supported.

## Verifying a future download

Every coordinated release includes:

- `SHA256SUMS` covering every downloadable asset;
- a versioned SPDX dependency and artifact manifest;
- an in-toto/SLSA provenance statement and, where the repository plan supports it, a GitHub cryptographic build attestation;
- `STORE-STATUS.md`; and
- `EARLY-RELEASE-NOTICE.md` while any official target still lacks its production publisher signature.

Windows SmartScreen and macOS Gatekeeper warnings are expected for assets whose filenames contain `UNSIGNED`. Do not work around such warnings without first checking the checksum and provenance. Those labels are removed only after the corresponding signing and notarization gates pass.
