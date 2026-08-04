# Operations

## Pre-alpha operating boundary

Only disposable test deployments with synthetic data are supported. Production operation requires the release gates in the [delivery plan](delivery-plan.md), including tenant-isolation tests, encrypted backups, scheduled restore verification, upgrade rollback, accessibility review, and an independent security assessment.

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

The current source-evaluation PostgreSQL data is stored in the `postgres-data` Docker volume. Caddy state is stored in `caddy-data` and `caddy-config`. Removing containers does not remove those volumes; running `docker compose down --volumes` does. The setup tooling never runs that destructive form.

Native package lifecycle tests use the platform data location (`%ProgramData%\DoseHearth`, `/var/lib/dosehearth`, or `/Library/Application Support/DoseHearth/data`) and assert that uninstall retains it. The complete storage and backup implementation remains a product release gate.

Backups are not release-ready yet. Copying a database volume while PostgreSQL is running is not a valid backup strategy. The eventual backup subsystem must create encrypted, restorable snapshots and run scheduled restore tests.

## Upgrade boundary

The pre-alpha source-evaluation `update` command rebuilds installed source and restarts containers. The native updater is not implemented yet. Neither route currently performs qualified schema migration planning, compatibility checks, automatic snapshots, rollback, or restore verification. Do not use either on irreplaceable data.

## Troubleshooting

1. Run `dosehearth doctor`, or `dosehearth-server doctor` from the installed runtime.
2. For a native package, inspect the Windows service, systemd journal, or macOS launch daemon log.
3. For a source checkout only, run `docker compose config --quiet`, `docker compose ps`, and `docker compose logs`.
4. Confirm the configured local or HTTPS port is available.
5. Confirm the selected database profile is healthy before debugging the API.

When reporting a problem, remove tokens, passwords, hostnames, prescription text, personal details, and document images from logs.
