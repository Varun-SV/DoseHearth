# Operations

## Pre-alpha operating boundary

Only disposable test deployments with synthetic data are supported. Production operation requires the release gates in the [delivery plan](delivery-plan.md), including tenant-isolation tests, encrypted backups, scheduled restore verification, upgrade rollback, accessibility review, and an independent security assessment.

## First-run checklist

- Confirm host full-disk encryption is enabled.
- Keep the host OS, Docker runtime, and router patched.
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

From a source checkout, use `docker compose` directly.

## Data lifecycle

PostgreSQL data is stored in the `postgres-data` Docker volume. Caddy state is stored in `caddy-data` and `caddy-config`. Removing containers does not remove those volumes; running `docker compose down --volumes` does. The setup tooling never runs that destructive form.

Backups are not release-ready yet. Copying a database volume while PostgreSQL is running is not a valid backup strategy. The eventual backup subsystem must create encrypted, restorable snapshots and run scheduled restore tests.

## Upgrade boundary

The pre-alpha `update` command rebuilds installed source and restarts containers. It does not yet perform schema migration planning, compatibility checks, automatic snapshots, rollback, or restore verification. Do not use it on irreplaceable data.

## Troubleshooting

1. Run `dosehearth doctor` or the Windows equivalent.
2. Run `docker compose config --quiet` from the deployment directory.
3. Inspect `docker compose ps` and `docker compose logs`.
4. Confirm ports 80 and 443 are available.
5. Confirm the PostgreSQL health check succeeds before debugging the API.

When reporting a problem, remove tokens, passwords, hostnames, prescription text, personal details, and document images from logs.
