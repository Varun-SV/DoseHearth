# Operations

## Pre-alpha operating boundary

Only disposable test deployments with synthetic data are supported. The repository now exercises tenant isolation, encrypted backups, disposable restore verification, and installer data-retention lifecycles, but production operation still requires every gate in the [delivery plan](delivery-plan.md), including platform recovery drills, real-device qualification, accessibility review, and an independent security assessment.

## First-run checklist

- Confirm host full-disk encryption is enabled.
- Keep the host OS, DoseHearth package, router, and any optional container runtime patched.
- Replace every placeholder in `.env` and restrict its file permissions.
- Use a household VPN or a valid HTTPS hostname.
- Keep the push relay disabled unless the household explicitly opts in.
- Do not install unreviewed OCR or vision models.
- Use only synthetic records during pre-alpha development.

## Routine commands

```bash
dosehearth doctor
dosehearth status
dosehearth logs
```

These commands control a Docker-free native installation. From the current source-evaluation checkout, use `docker compose` directly.

## Data lifecycle

The source-evaluation PostgreSQL data is stored in the `postgres-data` Docker volume. Encrypted documents and local backup artifacts use `server-data`; Caddy state uses `caddy-data` and `caddy-config`; an enabled opaque relay uses `relay-data`. Removing containers does not remove those volumes; running `docker compose down --volumes` does. The setup tooling never runs that destructive form.

Native package lifecycle tests use the platform data location (`%ProgramData%\DoseHearth`, `/var/lib/dosehearth`, or `/Library/Application Support/DoseHearth/data`) and assert that uninstall retains it.

## Backup and recovery

Managers configure single-household backup scheduling in **Settings → Backup & recovery**. Every
`.dhbackup` contains a transactionally consistent database snapshot, encrypted document envelopes,
and the application master key. The whole archive is then encrypted with the separately retained
recovery passphrase. A backup is not marked successful until DoseHearth decrypts it into a
disposable database, checks schema/table counts and database integrity, and authenticates every
document. Optional WebDAV and S3-compatible uploads occur only after that verification.

For a Docker-free SQLite service, the equivalent offline commands are:

```bash
dosehearth backup create --passphrase-file /protected/recovery-passphrase
dosehearth backup verify /path/to/DoseHearth-....dhbackup \
  --passphrase-file /protected/recovery-passphrase
sudo dosehearth restore /path/to/DoseHearth-....dhbackup \
  --passphrase-file /protected/recovery-passphrase \
  --confirm-replace RESTORE
```

The launcher stops the native service for restore, keeps timestamped recovery copies of the
previous SQLite database/documents/key, swaps the verified database last, and restarts the service.
Keep the passphrase outside the DoseHearth host and test a downloaded backup on a disposable host.

PostgreSQL creation uses `pg_dump` under an exported repeatable-read snapshot and verifies the
archive by restoring it into a disposable database through the separated backup/restore roles.
The repository does **not yet** provide the destructive operator command that replaces a live
PostgreSQL installation from that archive; this remains a release gate and is reported as such by
the capability endpoint. Never copy a running PostgreSQL volume as a backup.

## Upgrade boundary

The source-evaluation `update` command rebuilds and restarts containers; native packages are
upgraded through their operating-system package lifecycle. On server startup, a schema change first
creates and verifies an encrypted pre-upgrade backup. Compose/operator deployments still require an
explicit `DOSEHEARTH_BACKUP_PASSPHRASE`. A single-household native service first reuses the
manager-configured, master-key-encrypted backup passphrase; if the installation predates backup
settings, it derives a domain-separated local rollback key from the retained host `master.key` so
the first MSI/PKG/native-package upgrade can still create and verify its snapshot. That local key is
for same-installation rollback only and does not replace a manager-retained portable recovery
passphrase. If that automatic native snapshot is needed for same-installation recovery,
stop the service and use:

```text
dosehearth-server restore BACKUP.dhbackup --use-native-pre-upgrade-key --confirm-replace RESTORE
```

The flag derives the key from the retained host `master.key` without printing or storing the
derived secret and is intentionally not valid for portable backups created with a manager-owned
passphrase.

Automatic rollback after a failed migration and a qualified live-PostgreSQL replacement restore
are still open. Do not use these pre-alpha paths on irreplaceable data.

## Troubleshooting

1. Run `dosehearth doctor`, or `dosehearth-server doctor` from the installed runtime.
2. For a native package, inspect the Windows service, systemd journal, or macOS launch daemon log.
3. For a source checkout only, run `docker compose config --quiet`, `docker compose ps`, and `docker compose logs`.
4. Confirm the configured local or HTTPS port is available.
5. Confirm the selected database profile is healthy before debugging the API.

When reporting a problem, remove tokens, passwords, hostnames, prescription text, personal details, and document images from logs.

## Windows upgrade recovery

Version 0.3.0 repairs the upgrade path from 0.1.5 (these fixes were prepared as
0.2.0, which was never published). It preserves the Windows service's state in
`%ProgramData%\DoseHearth`, bundles the timezone database, and keeps the tray
controller registered for sign-in. The interactive installer's Finish page opens
DoseHearth once the server answers; silent installs start the service, and the
tray starts from the Start menu or at the next sign-in.

If an earlier upgrade already made profiles or schedules disappear, installing
new code cannot recreate deleted records. Keep the existing state and backups.
The native server detects a household whose tenant directory was lost and logs
an explicit recovery error rather than opening the fresh-setup wizard. Read
`%ProgramData%\DoseHearth\logs\server.log` for the startup error. Closing the
tray controller does not stop the Windows service.

Restore the verified snapshot from before the failed upgrade on the same PC,
using an elevated PowerShell window. Replace the backup filename with the one
in `%ProgramData%\DoseHearth\backups\pre-upgrade`. Do not delete `master.key`:
the automatically created snapshot uses that installation's protected key.

```powershell
Stop-Service DoseHearth
& "$env:ProgramFiles\DoseHearth Server\dosehearth-server.exe" restore `
  "$env:ProgramData\DoseHearth\backups\pre-upgrade\YOUR-BACKUP.dhbackup" `
  --data-dir "$env:ProgramData\DoseHearth" `
  --use-native-pre-upgrade-key --confirm-replace RESTORE
# Continue only if restore reports success.
if ($LASTEXITCODE -ne 0) { throw 'Restore failed; keep the service stopped.' }
Start-Service DoseHearth
```

A manager-configured portable snapshot instead requires its original passphrase
through `--passphrase-file`. Restore keeps a recovery copy of the replaced
SQLite database. Version 0.3.0 then migrates the restored state through the fixed
upgrade path. If both the original state and its backups/master key were deleted,
those records cannot be recovered by an application update.
