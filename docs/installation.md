# Installation

## Release availability

DoseHearth has not published an end-user release. The repository remains a pre-alpha engineering foundation and must not be used with production health data.

!!! success "Official installers are Docker-free"
    A published DoseHearth installer contains the server executable, local web administration interface, background-service integration, and desktop controller where the operating system supports one. Installing Docker is **not** a prerequisite.

| Release route | Architectures | User installs Docker? |
| --- | --- | --- |
| Windows desktop MSI or portable ZIP | x64, ARM64 | No |
| Windows Server MSI or portable ZIP | Official Windows Server architecture | No |
| macOS PKG or portable ZIP | Intel, Apple silicon | No |
| Linux DEB, RPM, or TAR.GZ | x64, ARM64 | No |
| Synology SPK | x64, ARM64 models supported by the package | No |
| QNAP QPKG | x64, ARM64 models supported by the package | No |
| TrueNAS SCALE custom app | x64 | No manual Docker installation; TrueNAS manages its app runtime |
| Docker Compose | x64, ARM64 | Yes; optional operator route |

Only assets attached to a published, versioned [GitHub Release](https://github.com/Varun-SV/DoseHearth/releases) are official downloads. Expiring Actions artifacts and developer bundles are not installers.

## What the native installer does

- Installs the DoseHearth server runtime and embedded web administration assets.
- Registers a Windows service, Linux systemd service, macOS launch daemon, or NAS service as appropriate.
- Adds a DoseHearth tray or menu-bar controller on supported desktop operating systems.
- Binds the administration service to `127.0.0.1:8765` by default.
- Keeps the household data directory when the application is uninstalled.
- Displays a clear early-release warning when the platform publisher certificate is not yet configured.

The first-run storage-profile wizard is still under development. The accepted target is embedded SQLite for a single household, managed PostgreSQL for multi-household/care-organization installations, or a validated external PostgreSQL service.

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
