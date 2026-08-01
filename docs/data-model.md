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

The executable baseline is `db/schema.sql` for the PostgreSQL multi-household profile. Row policies default-deny when no household context is present and are forced for table owners, but production must still use separate migration/runtime database roles. The single-household SQLite schema and shared repository conformance suite have not been implemented yet. The baseline remains incomplete until migrations, key management, retention, and isolation tests exist.
