# Installation

## Release availability

DoseHearth's coordinated pipeline can publish early pre-alpha assets for Windows, macOS, Linux,
Docker, Android, and an explicitly unsigned iOS qualification archive. These builds are for
evaluation and must not be used with production health data.

!!! success "Official installers are Docker-free"
    A published DoseHearth installer contains the server executable, the local web administration interface, and background-service integration. Installing Docker is **not** a prerequisite.

| Release route | Architectures | User installs Docker? |
| --- | --- | --- |
| Windows desktop MSI or portable ZIP | x64, ARM64 | No |
| Windows Server MSI or portable ZIP | Official Windows Server architecture | No |
| macOS PKG or portable ZIP | Intel, Apple silicon | No |
| Linux DEB, RPM, pacman `.pkg.tar.zst`, or TAR.GZ | x64, ARM64 | No |
| Docker Compose | x64, ARM64 | Yes; optional operator route |

Android release-mode APK/AAB assets are development-signed unless the permanent update key is
configured. The iOS `UNSIGNED-QUALIFICATION` archive is a build gate, not an installable iPhone
distribution; TestFlight/device installation requires Apple signing and provisioning.

The [Downloads](downloads.md) page lists the assets from the most recent published release, grouped by platform, and is regenerated whenever a release is published. Only assets attached to a published, versioned [GitHub Release](https://github.com/Varun-SV/DoseHearth/releases) are official downloads. Expiring Actions artifacts and developer bundles are not installers.

### Arch Linux and pacman

Each coordinated release includes native pacman packages in `.pkg.tar.zst` format for x86_64 and aarch64, plus an architecture-specific `PKGBUILD` source bundle. Install the prebuilt package with:

```bash
sudo pacman -U DoseHearth-Server-<version>-linux-x64-UNSIGNED-x86_64.pkg.tar.zst
# Arch Linux ARM / aarch64:
sudo pacman -U DoseHearth-Server-<version>-linux-arm64-UNSIGNED-aarch64.pkg.tar.zst
```

Arch packages follow the distribution convention of **not enabling services automatically**. After installation, enable and start `dosehearth.service` when ready. The package ships `sysusers.d` and `tmpfiles.d` definitions so pacman's systemd hooks create the unprivileged `dosehearth` account and retained `/var/lib/dosehearth` directory without making household data package-owned.

The x86_64 artifact targets Arch Linux. The aarch64 artifact targets Arch Linux ARM / compatible pacman-based aarch64 systems; upstream Arch Linux itself officially targets x86_64.

To inspect or rebuild the package, extract the matching `DoseHearth-Server-<version>-linux-<architecture>-PKGBUILD.tar`, download the matching `...-UNSIGNED.tar.gz` portable archive from the same release into that directory, review the recipe/support files, then run `makepkg -si`. The generated PKGBUILD pins the portable archive and support files by SHA-256.

## What the native installer does

- Installs the DoseHearth server runtime and embedded web administration assets.
- Registers a Windows service, Linux systemd service, or macOS launch daemon as appropriate. Arch/pacman packages install the unit but leave enablement to the operator.
- Starts with the administration service bound to `127.0.0.1:8765` on Linux and macOS. On Windows it listens on port 8765 on all interfaces so household phones can connect, with firewall rules limited to Private networks and Tailscale (see below).
- Persists host networking in the retained DoseHearth data directory.
- Keeps the household data directory when the application is uninstalled.
- Displays a clear early-release warning when the platform publisher certificate is not yet configured.
- On Windows MSI installs, adds a per-user notification-area controller that starts at sign-in.

The native package uses the embedded SQLite single-household profile and creates the database on first start. The first-run wizard then creates the household and its first manager account.

PostgreSQL multi-household deployments use separate runtime, migration, backup, and restore roles
and URLs. The Compose bootstrap creates those roles; migrations force RLS; startup verifies the
runtime role cannot bypass or own protected tables. A supervised operator provisions each tenant
with the migration connection while the application is stopped or under an operator change window:

```bash
export DOSEHEARTH_DEPLOYMENT_MODE=multi_household
export DOSEHEARTH_MIGRATION_DATABASE_URL='postgresql+psycopg://...'
dosehearth-server tenant create \
  --name 'Example household' \
  --slug example-home \
  --timezone Europe/London \
  --manager-login manager \
  --manager-name 'Household manager' \
  --password-file /protected/initial-password
```

The initial manager must replace that handover password. Mobile/web login on a shared server also
requires the household slug. Multi-household live replacement restore is not implemented, so this
mode remains pre-alpha despite its enforced isolation and provisioning path.

## Current source evaluation

Contributors can exercise the stack from a source checkout with Docker Compose. This is a development route, not a prerequisite inherited by native installers:

```bash
cp .env.example .env
# Replace every CHANGE_ME value.
docker compose config --quiet
docker compose up --build
```

The `Developer Docker setup bundles` workflow produces short-lived ZIP/TAR.GZ copies of this source route. It never publishes releases and never produces native-looking MSI, DEB, RPM, PKG, SPK, or QPKG files.

## Connecting securely

DoseHearth separates **where the server listens** from **how clients find it**. This keeps the networking model independent of Tailscale, WireGuard, ZeroTier, NetBird, OpenVPN, ordinary LANs, router DNS, internal DNS, and reverse proxies.

The stored native policy supports:

- `local` — loopback only (`127.0.0.1`), the default;
- `all` — all IPv4 interfaces (`0.0.0.0`);
- `address` — a specific IP address or resolvable hostname;
- an optional `advertised_url` used as the canonical client-facing URL; and
- an optional TLS certificate/private-key pair for native HTTPS.

Installed service networking is host-level configuration. The Windows controller requests UAC when applying it. On Linux and macOS, use administrator privileges for `network set` and `network show`; ordinary users can still use `dosehearth network url` and `dosehearth open` because the service publishes only the preferred non-sensitive URL separately from the protected configuration.

`network set` updates the existing native policy rather than replacing unspecified fields. Omitting `--port`, `--advertised-url`, or the TLS certificate/key pair preserves the stored value, so a listen-mode-only change cannot accidentally reset a custom port or downgrade HTTPS. Use `--clear-advertised-url` or `--clear-tls` only when you intentionally want to remove those values.

Examples for Linux/macOS native installs:

```bash
sudo dosehearth network show

sudo dosehearth network set \
  --listen-mode all \
  --port 8765 \
  --advertised-url https://dosehearth.home.arpa

sudo dosehearth network set \
  --listen-mode address \
  --listen-address 10.7.0.4 \
  --port 8765 \
  --advertised-url https://meds.private.example

dosehearth network url
dosehearth open
```

A hostname is a first-class **advertised** endpoint and may also be used as an advanced bind target. For dynamic interfaces, binding to `all` and advertising a stable DNS name is usually more robust because DNS or VPN addresses may change without requiring the server to bind a different literal address.

VPN or LAN reachability is not authentication. DoseHearth's own session and profile authorization still apply after a client reaches the service. Do not expose port 8765 directly to the public internet. Authenticated mobile access should use HTTPS, either with DoseHearth's native certificate/key settings or through a trusted reverse proxy.

Operating-system firewall and routing policy remain under the host operator's control. A successful bind does not guarantee that another device can cross the host firewall. DoseHearth does not silently create broad inbound firewall rules when a listen policy is changed. The one exception is the Windows MSI: its service keeps two program-scoped inbound rules for `dosehearth-server.exe` — **DoseHearth Server (Private network)** (Private and Domain profiles) and **DoseHearth Server (Tailscale)** (any profile, remote addresses `100.64.0.0/10` and `fd7a:115c:a1e0::/48` only) — and uninstall removes them. Mark your home Wi-Fi as a Private network in Windows settings.

### Windows notification-area controller

The Windows MSI installs a **DoseHearth Server** tray controller that starts when a user signs in and appears in the notification area / **Show hidden icons**. It can:

- show whether the Windows service is running;
- open the configured DoseHearth endpoint once the server answers, explaining the problem (and offering to start the service or open logs) if it does not;
- list copyable **Phone addresses** (for example `http://192.168.1.20:8765`) from the active adapters, marking Tailscale addresses that work away from home;
- edit Local / All interfaces / Specific address-or-hostname networking;
- configure the advertised URL and optional TLS certificate/key paths;
- save host-level changes through a UAC-elevated helper and restart the service;
- restart the service explicitly; and
- open the retained logs directory.

Quitting the controller does **not** stop the DoseHearth server.

## Verifying a download

Every coordinated release includes:

- `SHA256SUMS` covering every downloadable asset;
- a versioned SPDX dependency and artifact manifest;
- an in-toto/SLSA provenance statement and, where the repository plan supports it, a GitHub cryptographic build attestation;
- `STORE-STATUS.md`; and
- `EARLY-RELEASE-NOTICE.md` while any official target still lacks its production publisher signature.

Windows SmartScreen and macOS Gatekeeper warnings are expected for assets whose filenames contain `UNSIGNED`. Do not work around such warnings without first checking the checksum and provenance. Those labels are removed only after the corresponding signing and notarization gates pass.
