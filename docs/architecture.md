# Architecture

## System shape

DoseHearth begins as a modular monolith with separate workers. This keeps household installation and backup understandable while preserving boundaries that can later scale independently.

```mermaid
flowchart TB
  subgraph Clients
    M["Flutter mobile\noffline SQLite"]
    W["React web admin"]
  end

  G["HTTPS gateway"]

  subgraph Household server
    A["FastAPI application"]
    J["Schedule and job workers"]
    X["Local OCR / vision worker"]
    P[("Selected data profile\nSQLite or PostgreSQL")]
    O[("Document storage")]
  end

  M <--> G
  W <--> G
  G <--> A
  A <--> P
  A <--> O
  J <--> P
  X <--> P
  X <--> O
```

## Component choices

| Layer | Initial choice | Reason |
| --- | --- | --- |
| Mobile | Flutter plus narrow native Android/iOS bridges | One shared product surface with native alarms, notification actions, encrypted storage, push, and room for the still-pending HealthKit/Health Connect adapters |
| Web | React + TypeScript + Vite | Mature administration UI ecosystem and static deployment |
| API | FastAPI + Pydantic | Explicit contracts, strong Python local-AI ecosystem, and generated OpenAPI |
| Server data | Embedded SQLite for single-household mode; PostgreSQL for multi-household and care-organization mode | Keeps a family installation self-contained while retaining database-enforced tenant isolation where multiple households share a server |
| Mobile store | Encrypted SQLite | Offline schedules, actions, outbox, and emergency card |
| Deployment | Native operating-system service as the default release target; Docker Compose remains optional | Supports nontechnical family installation without removing the container route used by home labs and NAS systems |
| OCR | Native ML Kit plus server Tesseract/Poppler/ImageMagick | Offline phone/CPU baseline; all output remains an untrusted review proposal |
| Structured extraction | Private-network OpenAI-compatible JSON-schema adapter | Optional local-model proposals with no activation authority; GPU profiles remain unqualified |

Models are replaceable plugins, never business-rule authorities.

## Server data profiles

The selected design uses two explicitly bounded profiles:

| Setup mode | Data store | Hard boundary |
| --- | --- | --- |
| Single household | Embedded SQLite | The installation can contain exactly one household; application authorization still applies between members and profiles |
| Multiple households or care organization | Managed PostgreSQL by default, or a supported external PostgreSQL service | Every household-owned row carries its household identity, with row policies and negative isolation tests providing defense in depth |

Both profiles implement the same application repository contracts and must pass the same scheduling, inventory, sync, backup, and upgrade conformance suites. SQLite is not an allowed shortcut for hosting several households in one process. The verified export/import and migration path between profiles remains a separate decision and must be designed before release.

## Native server packaging

The release target is a self-contained server runtime that bundles the API, workers, built web administration assets, and the required language runtime. Windows Service Manager, `systemd`, and `launchd` supervise it on their respective platforms. Multi-household installers can add and supervise the managed PostgreSQL component or connect to an external service. OCR and vision model packs remain optional downloads, and CPU-only operation remains supported.

Official native installers are published only as assets of a qualified DoseHearth release. Docker Compose stays available as an optional deployment route. The current pre-alpha developer bundles carry the Docker deployment source and use only ZIP/TAR.GZ formats; they are not native installers.

## Domain boundaries

- **Identity and tenancy:** installations, households, memberships, profiles, invitations, caregivers, OIDC.
- **Documents:** originals, pages, OCR runs, extracted fields, review decisions, provenance.
- **Medication catalog:** exact wording, normalized concepts, products, regional identifiers, custom entries.
- **Prescriptions:** immutable versions, draft review, regimen activation and explicit replacement decisions.
- **Scheduling:** deterministic rule evaluation, time-zone policy, occurrence identifiers, escalation.
- **Inventory:** packaging conversions, stock lots, transactions, forecasts, expiry.
- **Sync:** device cursors, idempotent outbox events, conflict recording, tombstones.
- **Sharing and interoperability:** emergency cards, expiring grants, exports, FHIR adapters, webhooks.
- **Audit and operations:** security events, configurable record events, backups, restore verification.

## Offline synchronization

Every client mutation uses a device-generated UUID and monotonically increasing local sequence. The server accepts an event once, records its authoritative server sequence, and returns all household events after the client's cursor.

```mermaid
sequenceDiagram
  participant Phone
  participant API
  participant DB

  Phone->>Phone: Record action in local outbox
  Phone->>API: Push events with idempotency IDs
  API->>DB: Append unseen events transactionally
  DB-->>API: Server sequence range
  API-->>Phone: Acknowledgements and remote delta
  Phone->>Phone: Apply delta and advance cursor
```

Conflicts never overwrite clinical instructions silently. Concurrent edits create a reviewable conflict; append-only dose events are merged by identity rather than last-write-wins.

## Data boundary

Document bytes, extracted text, profile names, medication names, schedules, and event details remain on household-controlled devices and servers. If enabled, Apple or Google push infrastructure receives an opaque random event ID with no health meaning. External integrations are off by default and scoped per household.
