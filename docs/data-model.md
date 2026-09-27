# Canonical data model

```mermaid
erDiagram
  HOUSEHOLD ||--o{ PROFILE : contains
  HOUSEHOLD ||--o{ MEMBERSHIP : authorizes
  PROFILE ||--o{ DOCUMENT : owns
  DOCUMENT ||--o{ EXTRACTED_FIELD : yields
  PROFILE ||--o{ PRESCRIPTION_VERSION : receives
  PRESCRIPTION_VERSION ||--o{ REGIMEN : defines
  MEDICATION ||--o{ REGIMEN : scheduled_as
  MEDICATION ||--o{ STOCK_LOT : stocked_as
  REGIMEN ||--o{ OCCURRENCE_STATE : schedules
  OCCURRENCE_STATE ||--o{ DOSE_EVENT : revised_by
  STOCK_LOT ||--o{ INVENTORY_TRANSACTION : changes
  HOUSEHOLD ||--|| TENANT_DIRECTORY : resolves
  PROFILE ||--o{ SHARE_GRANT : projects
```

## Modeling rules

- Household ownership is explicit on every sensitive aggregate, even when derivable through a relation.
- Profiles are subjects and may represent humans or pets; authentication belongs to memberships, not profiles.
- Source documents are immutable blobs. Corrections affect structured projections, not the original.
- Prescription versions are immutable. Activation and supersession are explicit lifecycle events.
- Medication keeps exact display wording separate from normalized concepts and optional regional identifiers.
- Stock lots use a canonical consumption unit plus a recorded packaging-conversion snapshot.
- Dose and inventory changes are append-only events with compensating corrections.
- Share tokens are stored as hashes and expose only a precomputed scoped projection.

The executable schema is defined once, by the SQLAlchemy models in `server/src/dosehearth/models.py`, and is created by the server on first boot. The same definitions serve both storage profiles: SQLite for a single household and PostgreSQL for multi-household installations. Two column types bridge the gap between them — timestamps stay timezone-aware, and quantities stay exact decimals rather than floats.

SQLite is restricted to the single-household deployment mode. PostgreSQL migrations enable and
force a `household_isolation` policy on every household-owned table. The runtime role is separately
validated as `NOSUPERUSER`/`NOBYPASSRLS`, owns no application tables, and receives a
transaction-local `app.household_id` before protected queries. Tenant/session/share directory
tables contain only the minimum routing material needed to discover that context. CI includes
negative tests showing that a runtime connection without context sees no protected household and
that one tenant cannot read or insert another tenant's rows. `db/postgres-rls.sql` remains a readable
reference for operators; Alembic is the executable source of policy installation.

Documents, OCR runs, extracted fields, prescription versions, backup runs/settings, operational
alerts, share grants/token directories, FHIR import drafts, tenant directories, and fine-grained
profile grants are executable tables. Source document bytes live outside the relational database in
AES-GCM envelopes bound to household/document/digest metadata; stored credentials use a host-owned
master key. Verified encrypted backups include both the database and those companion envelopes.
