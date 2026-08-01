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
2. **Multiple households or care organization:** the server uses PostgreSQL with household identifiers, forced row-level policies, separate migration/runtime roles, and negative tenant-isolation tests.

The application uses shared repository contracts so both profiles execute the same domain behavior. Backup, restore, migration, upgrade, scheduling, inventory, and offline-sync tests must qualify each supported profile independently.

The default native distribution bundles the server runtime and web assets and registers an operating-system service. It does not require Docker. Docker Compose remains an optional distribution.

## Consequences

- A family can install a self-contained server without administering PostgreSQL or Docker.
- A shared server retains PostgreSQL's database-enforced isolation controls.
- Schema evolution and data-access code must support two engines and pass a shared conformance suite.
- SQLite mode cannot be enabled for multiple households, even if the host is powerful enough.
- The present Docker-backed package wrappers remain development artifacts until the native service, upgrade, backup, TLS, and recovery paths are implemented and qualified.

## Deferred decisions

- The verified migration workflow between SQLite and PostgreSQL.
- Platform-specific HTTPS termination and certificate automation.
- Native runtime bundling technology and service account details for each operating system.
- Signing, notarization, automatic update channels, and rollback windows.
