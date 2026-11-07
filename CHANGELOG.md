# Changelog

All notable project changes will be documented here.

The format follows the principles of Keep a Changelog, and release versions use Semantic Versioning where it fits the product lifecycle.

## Unreleased

## 0.3.0 - 2026-11-07

Version 0.2.0 was prepared but never published (its release run could not
start), so 0.3.0 ships both the 0.2.0 fixes below and the changes that followed.

### Added
- 3D interactive welcome flow in the web app: household setup is a guided
  four-step flow (Household, You, Sign-in, Review) and sign-in shares the same
  lazily loaded three.js scene, with flat fallbacks for missing WebGL and
  reduced motion.
- Scroll-driven 3D landing page for the documentation site, with a static
  fallback.
- Family setup guide (Windows server, Android phones, Tailscale for away from
  home).
- Manual "Family build" workflow that builds only the Android APK and the
  Windows x64 MSI.

### Changed
- Windows installs listen on the network by default, once, so household phones
  can connect. The service maintains program-scoped firewall rules limited to
  Private/Domain networks and Tailscale addresses; uninstall removes them, and a
  later local-only choice is kept.
- The Windows tray lists copyable phone addresses (`http://IP:port`), marks the
  Tailscale address, and offers the advertised or hostname address where set.
- The Android server field starts empty with a LAN/Tailscale hint, accepts
  addresses typed without `http://` (insecure-HTTP consent still required), and
  explains how to fix an unreachable server.
- Release and family builds share one rising build number
  (`1000 + commit count`), so Windows and Android upgrades always apply.

### Fixed
- The Windows tray waits for the server before opening the browser, offers to
  start a stopped service, and explains timeouts with a link to the logs. The
  installer's finish step opens DoseHearth once it is ready.
- The Windows service restarts a crashed server with bounded backoff instead of
  stopping at the first exit, and never leaves a server running after the
  service stops.

### Security
- Web toolchain updated (vite 8.3.5, vitest 4.1.12, patched source-map-js) to
  clear high and moderate advisories.

### Fixed (prepared for 0.2.0)
- Native SQLite upgrades preserve dependent household records while rebuilding
  parent tables, check foreign-key integrity, and restore enforcement on failure.
- Windows and frozen native runtimes include IANA timezone data for fresh setup,
  legacy schedule migration, India aliases, and daylight-saving schedules.
- The Windows service and tray executables include their native .NET libraries;
  installer completion offers to start the tray immediately.
- The web administration shell revalidates after upgrades, initial connections
  retry while the service starts, and expired sessions remain on the sign-in page.
- Native startup refuses an already damaged household directory with explicit
  pre-upgrade backup recovery guidance instead of offering a second setup.

### Validation (prepared for 0.2.0)
- Native smoke checks load the bundled JavaScript/CSS and perform non-UTC setup
  with no system timezone database. Regression coverage upgrades a populated
  0.1.5 schema and retains its profile, stock, schedules, and historical dose action.
- Ready PR Windows CI additionally upgrades the published 0.1.5 MSI on x64 and
  arm64 and checks service restart, retained data, tray startup, and uninstall.

## 0.1.8 - 2026-10-01

### Fixed

- Supersedes 0.1.7 for native Windows installs: an existing single-household database can create the
  required verified encrypted pre-upgrade snapshot before Backup & recovery has ever been configured,
  using a domain-separated key derived from the retained host master key; the native restore CLI can
  explicitly reuse that same local key for same-installation rollback without exposing the secret.
- The Windows service now persists server stdout/stderr under the retained logs directory and stops
  its SCM-visible service when the real server child exits unexpectedly, so startup failures are
  diagnosable instead of leaving a misleading Running service with an unreachable web API.
- The Windows MSI maintenance UI no longer overlays DoseHearth banner text with WiX's built-in
  Change/Repair/Remove heading and subtitle.
- The Windows MSI now uses DoseHearth-specific setup copy across welcome, license, install
  location, progress, completion, and maintenance screens, with clearer guidance about the local
  service and retained household data.


## 0.1.7 - 2026-10-01

### Added

- Schedule Model V2 supports multiple rules and dose variants, weekday and calendar-day
  recurrence, selected dates and exclusions, elapsed intervals, PRN limits, cycles,
  alternating doses, phased tapers, and planned/observed routine-relative schedules.
- Profile-scoped travel contexts have explicit effective periods, audit history, and a
  mandatory occurrence-impact preview in the web administrator.
- Dose occurrences now have authoritative revision state, cross-device conflict detection,
  immutable corrections, compensating stock entries, and a persistent inventory-attention queue.

### Changed

- Logical calendar occurrence IDs derive from regimen version, rule, nominal local slot, and
  dose variant; resolved UTC time and timezone database output are metadata rather than identity.
- Prescribed dose amounts and exact inventory consumption are modeled separately and projected
  through unit-aware, expiry-aware FEFO inventory calculations.
- Schedule history includes stopped regimens whose effective lifetime overlaps the requested
  window, and profile archive requires an explicit decision about active regimens.
- The web regimen builder exposes the complete V2 schedule vocabulary with a 30-day preview,
  home/travel timezone policy, instructions, effective boundaries, and mixed-unit-safe stock UI.

### Fixed

- A second device can no longer consume inventory twice for the same logical occurrence, and a
  taken dose corrected to a non-taken outcome restores stock through an auditable ledger entry.
- Scheduled dose writes regenerate and verify occurrence identity instead of trusting arbitrary
  client UUID or scheduled-time metadata; deliberate PRN administrations use UUIDv4 identities.
- Stock-entry units are rejected before persistence when they cannot convert to a medication's
  canonical unit, and inventory reconciliation failures remain visible until resolved.

## 0.1.6 - 2026-08-14

### Added

- Web administration now has a dedicated inventory workspace for stock lots, explicit adjustments, and an actor-attributed transaction history with before/after counts and notes.
- Household administration now treats people and pets as medication profiles separately from sign-in accounts, with self-profile links for members/managers and delegated profile grants for caregivers and guests.
- Settings is now a manager-only server control centre covering General, Server & Network, Household, AI & Document Intelligence, Security, Backups & Storage, Notifications & Integrations, and About & Diagnostics, backed by an honest read-only server-status surface.
- The signed-in Flutter client now reads real server-authorized profiles, medications, regimens, Today schedules, dose history, and inventory instead of production demo data, with encrypted offline snapshots for the verified authorization scope.

### Changed

- Adding a person or pet creates a medication profile first; creating login access is a separate, explicit action.
- Stock receipts can record batch, acquisition/expiry dates, location, and reconciliation context, while corrections, discards, expiry changes, and dose-driven consumption remain explicit ledger entries.
- Native server/network Settings report the currently effective runtime state and deployment ownership without exposing host secrets or pretending pending host configuration is already live.
- Mobile authorization and synchronization now fail closed across scope changes, expiry, rejected sessions, storage failures, and interrupted cache writes; correlated server reads use scoped opaque data revisions to avoid publishing mixed medical snapshots.
- Mobile Today handling preserves unaffected home/elapsed schedules when fixed travel-local regimens lack verified travel context, while refusing to infer a travel timezone from the device clock.

## 0.1.5 - 2026-08-13

### Added

- Native installs now support vendor-neutral local/all/specific-address network exposure, an advertised client URL, optional native TLS, and a Windows notification-area controller for opening and managing the installed server.
- Household managers can configure a generic OpenAI-compatible AI provider with separate OCR-assistance, vision/document-understanding, and text/normalization model assignments, model discovery, connection testing, and write-only API-key handling.
- Coordinated Linux releases now include native Arch/pacman `.pkg.tar.zst` packages and reproducible architecture-specific PKGBUILD bundles for x64 and ARM64 alongside the existing DEB, RPM, and portable archives.

### Changed

- Linux/macOS native networking uses protected retained configuration plus a non-sensitive preferred-URL marker, while service launchers open the configured canonical endpoint instead of assuming localhost.
- The coordinated release asset matrix and permanent CI coverage now validate Arch package metadata, lifecycle hooks, real pacman install/upgrade/removal behavior, and retained household data.


## 0.1.4 - 2026-08-12

### Added

- Coordinated GitHub releases now build and publish a versioned Android APK and AAB alongside the server and Docker assets, so the Android client is directly downloadable from the release page.
- Android release builds consume the permanent update-key secret group when configured and verify both APK and AAB signatures before publication.

### Changed

- If Android release signing secrets are not configured yet, the pipeline still produces explicitly named `DEVELOPMENT-SIGNED` bootstrap assets and warns that they cannot be upgraded in place after switching to the permanent key.
- Mobile authentication now uses the DoseHearth server's role and profile scope, encrypted session persistence, revocation-aware cache cleanup, and fail-closed routing instead of the earlier mock role selector.

## 0.1.3 - 2026-08-12

### Fixed

- Linux release lifecycle validation now checks retained private household data with the
  required privileges instead of treating the intended `0750` data-directory permissions as
  data loss.
- Removing the Linux package now stops the running `dosehearth.service` before disabling it,
  so uninstall does not leave an orphaned server process while household data remains retained.
- Pull requests now exercise the real Linux native runtime, DEB/RPM packaging, service start,
  restart, uninstall, and retained-data checks independently on x64 and ARM64 runners before
  a release version can reach `main`.

## 0.1.2 - 2026-08-12

### Changed

- Pull-request CI now builds the Linux DEB/RPM packages and Windows MSI packages for both x64 and
  ARM64 package definitions, so installer-toolchain and authoring failures are caught before a
  version bump reaches `main`.
- Windows installer creation uses WiX Toolset 5.0.2 with a build-local UI extension cache. This
  keeps the existing v4 WiX authoring model without implicitly accepting the EULA enforced by
  WiX Toolset 7 in automated builds.

### Fixed

- Linux DEB/RPM creation no longer emits a duplicate `file_info` mapping for the packaged server
  executable, which nFPM 2.47.0 correctly rejects as invalid YAML.
- Windows MSI creation no longer fails before loading `WixToolset.UI.wixext` because of the WiX 7
  OSMF EULA acceptance gate.

## 0.1.1 - 2026-08-12

### Fixed

- Windows native-release smoke tests now stop the full PyInstaller one-file process tree before
  removing their temporary SQLite data, preventing healthy x64 and ARM64 builds from failing with
  a file-lock error during cleanup.
- Linux native-release jobs now use Go 1.26.4, satisfying the pinned nFPM 2.47.0 toolchain
  requirement on both x64 and ARM64 runners.

## 0.1.0 - 2026-08-11

### Added

- Persistent storage for the household server, sharing one set of model definitions across the
  single-household SQLite profile and the multi-household PostgreSQL profile.
- Account authentication with scrypt password hashing, opaque bearer sessions stored only as
  hashes, and a single-use first-run setup that cannot be replayed against a configured server.
- Household roles — manager, member, caregiver, guest — enforced per endpoint, with time-limited
  caregiver grants that lapse immediately rather than at token expiry.
- Household API for profiles, medications, regimens, stock lots, dose logging, and forecasts.
- Schedule projection over stored regimens covering fixed-time, interval, and as-needed rules,
  reporting per-occurrence status.
- As-needed dose limits enforced from the prescriber-entered maximum, rolling window, and minimum
  interval.
- Web setup wizard, sign-in, and a dashboard driven entirely by server data, including dose
  logging and dialogs for profiles, medicines, stock, and regimens.
- A Downloads page on the documentation site, generated from the latest published release and
  grouped by platform, with checksum verification instructions.
- The portable Docker Compose bundles are now published as release assets instead of expiring
  after fourteen days as pull-request artifacts.

- Household membership: invite people with a role, optionally time-limited, and list, disable, or
  re-enable them. The household's last active manager cannot be disabled.
- Password lifecycle: change your own, and a manager can reset someone else's. A password set by
  someone else grants a sign-in and nothing else until its holder replaces it.
- Session management: list active sessions, revoke one, or revoke every other.
- A read surface for the audit log, restricted to managers and scoped to their household.
- Sign-in throttling per login name and per client address, counted in the database so a restart
  cannot reset an attacker's budget.

### Changed

- The server migrates its own schema with Alembic on boot instead of calling `create_all`, so an
  existing installation can be upgraded without losing its medication history.
- Changing or resetting a password revokes every other session for that account.
- Publishing a release rebuilds and redeploys the documentation site, so the Downloads page
  follows a version upgrade without anyone editing a file.
- The server defines and creates its own schema, replacing the separately maintained
  `db/schema.sql` that had drifted from the application and would have half-applied under Compose.
- Inventory forecasts derive projected daily use from the household's own active regimens instead
  of accepting a caller-supplied figure.
- Documentation and the capability endpoint now state which features exist and which do not.

### Removed

- The AI worker service, which logged a warning and then slept indefinitely; document capture and
  extraction are not implemented and the placeholder implied otherwise.
- Mock dashboard content — example medicines, invented profiles, and a hardcoded dose count.
- Web navigation entries pointing at features that do not exist.

### Fixed

- Dose logging is idempotent per device and sequence, so an offline outbox replay records once
  rather than decrementing stock twice.
- A confirmed dose with insufficient recorded stock is still logged, and reported as not applied to
  inventory, instead of failing and losing the fact that the medicine was taken.
- A dose taken before its scheduled time counts toward the day's progress.

### Security

- Local-only AI boundary, human review gates, and documented threat model.
- Household scoping enforced on every query and covered by tests. The PostgreSQL row policies move
  to `db/postgres-rls.sql` as documented, deliberately unapplied defence in depth; they require
  per-transaction household context that the server does not yet set.

## Release status

No version is approved for production health data or real medication decisions.
