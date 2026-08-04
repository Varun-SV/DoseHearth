# Server storage profiles

- **Status:** Accepted
- **Decision:** D1
- **Date:** 2026-08-02

## Context

DoseHearth must be approachable for a family installing it on one computer, but one server installation may also host several isolated households or be operated by a care organization. Requiring a separately managed database for every family would make the native installer unnecessarily heavy. Using a single embedded database for unrelated households would remove an important defense-in-depth boundary.

The final product must also install without Docker. Containers remain useful for home labs, NAS systems, development, and professionally managed deployments, but they are a route rather than a prerequisite.

## Decision

DoseHearth has two server data profiles selected during setup:

1. **Single household:** the server embeds SQLite and enforces a one-household limit for the installation.
2. **Multiple households or care organization:** the server uses PostgreSQL with household identifiers, forced row-level policies, separate migration/runtime roles, and negative tenant-isolation tests. The native installer offers a DoseHearth-managed PostgreSQL component by default and also accepts a supported external PostgreSQL service.

In managed mode, the installer owns PostgreSQL initialization, dedicated service identities, generated credentials, schema migrations, health checks, backup coordination, supported-version upgrades, and service supervision. Uninstalling DoseHearth preserves the managed database unless the operator performs a separate, explicit data-removal action.

In external mode, setup validates connectivity and compatibility before activating the installation. The external operator owns PostgreSQL availability, patching, backup, restore, and infrastructure recovery; DoseHearth still owns its schema migrations and compatibility checks.

The application uses shared repository contracts so both profiles execute the same domain behavior. Backup, restore, migration, upgrade, scheduling, inventory, and offline-sync tests must qualify each supported profile independently.

The default native distribution bundles the server runtime and web assets and registers an operating-system service. It does not require Docker. Docker Compose remains an optional distribution.

## Consequences

- A family can install a self-contained server without administering PostgreSQL or Docker.
- A shared server retains PostgreSQL's database-enforced isolation controls.
- Multi-household operators can choose a self-contained managed database or integrate an existing professionally operated PostgreSQL service.
- Managed PostgreSQL increases package size and makes database patching, upgrade rollback, and recovery part of DoseHearth's release responsibility.
- External PostgreSQL failures must be diagnosed without DoseHearth attempting to reconfigure or replace operator-managed infrastructure.
- Schema evolution and data-access code must support two engines and pass a shared conformance suite.
- SQLite mode cannot be enabled for multiple households, even if the host is powerful enough.
- The present Docker-backed developer bundles remain source-evaluation artifacts until the native service, upgrade, backup, TLS, and recovery paths are implemented and qualified.

## Deferred decisions

- The verified migration workflow between SQLite and PostgreSQL.
- Platform-specific HTTPS termination and certificate automation.
- Native runtime bundling technology and service account details for each operating system.
- Signing, notarization, automatic update channels, and rollback windows.
