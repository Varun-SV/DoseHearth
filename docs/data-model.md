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
  REGIMEN ||--o{ DOSE_EVENT : produces
  STOCK_LOT ||--o{ INVENTORY_TRANSACTION : changes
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

Household isolation is currently enforced in the application layer: every query filters on `household_id`, and the behaviour is covered by tests. `db/postgres-rls.sql` holds the database-level row policies as defence in depth, but it is **not applied**; it requires the server to set `app.household_id` per transaction, which is not yet implemented. Its header records what has to be true before it is switched on.

Documents, extracted fields, and share grants are described above as the target model but are not implemented; those tables are absent until the capture and review feature exists. Migrations, key management, and retention remain open.
