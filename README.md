# DoseHearth

DoseHearth is a self-hosted household medication and health-record platform in active development. Its target is a household-controlled server coordinating offline-capable Android and iOS clients, reviewed prescriptions, flexible inventory, reminders, escalation, and local document extraction.

> **Project status:** pre-alpha. The executable product now includes the hardened medication loop, encrypted offline mobile actions/reminders, caregiver escalation, encrypted document/OCR review with explicit prescription activation, verified backup creation, emergency sharing, reviewed FHIR exchange, and PostgreSQL tenant isolation/provisioning. It is **not a dependable public release yet**: PostgreSQL replacement restore, HealthKit/Health Connect and the remaining product integrations, production mobile signing/real-device qualification, translations/accessibility, and independent security/safety/legal review remain open. Use synthetic data only.

## What makes DoseHearth different

- A household-controlled server: embedded SQLite for one household, or supervised PostgreSQL with forced RLS, separated database roles, tenant-aware login, and operator provisioning for multiple households.
- Independent adults, children, dependent adults, pets, and time-limited caregivers in one permission model.
- Flexible inventory for tablets, strips, blister packs, bottles, liquids, puffs, patches, sachets, ampoules, and custom units.
- Stock forecasts derived from active prescriptions; physical stock changes only after a confirmed dose or explicit inventory transaction.
- Deterministic calendar, elapsed, PRN, cycle, alternating, taper, and routine-relative schedule rules with stable logical occurrence identity.
- Append-only dose revisions with cross-device conflicts and compensating inventory corrections.
- Offline native reminders and writes, re-alert/escalation, an in-app caregiver inbox, SMTP, and signed generic webhooks.
- Encrypted immutable documents, phone/server OCR proposals, mandatory field review, prescription versions, schedule preview, and explicit activation.
- Encrypted backups with automatic disposable restore verification, scheduled local/WebDAV/S3 delivery, backup-health Attention, and a guarded offline SQLite restore path.
- Expiring selective emergency summaries and human-reviewed FHIR R4/R5 import/export.
- No cloud AI dependency and no medical advice, diagnosis, interaction checking, or automated dosage changes.

## Repository layout

| Path | Purpose |
| --- | --- |
| `server/` | FastAPI service and deterministic medication-domain engine |
| `web/` | React/TypeScript household administration shell |
| `mobile/` | Flutter Android/iOS client shell |
| `db/` | Optional PostgreSQL row-policy hardening; the schema itself is defined by the server models |
| `docs/` | Product, architecture, safety, scheduling, data, and delivery specifications |
| `packaging/` | Portable and OS-native server setup assets |

Public project documentation is built from `docs/` and is intended for `https://varun-sv.github.io/DoseHearth/` after GitHub Pages is enabled for the repository.

## Quick start

Docker Compose is the currently implemented evaluation path. The release workflows also build and lifecycle-test Docker-free native services for Windows, macOS, and Linux, but those artifacts remain pre-alpha and may be unsigned. Native packages use embedded SQLite for a single household; the Compose/operator profile provides PostgreSQL multi-household isolation. Schema migration is automatic and refuses an upgrade unless a verified pre-upgrade backup can be created.

```bash
cp .env.example .env
# Replace every CHANGE_ME value before starting.
docker compose up --build
```

The reverse proxy listens on `https://localhost`, the web shell is served at `/`, and the API is available below `/api/`. For remote access, configure a real HTTPS hostname or connect through a household VPN such as Tailscale or WireGuard.

Local development:

```bash
make test
make web-install
make web-build
```

Build the documentation or portable server setup bundles:

```bash
python -m pip install -r docs/requirements.txt
mkdocs build --strict
python scripts/build_setup_bundle.py --all --version 0.1.0-dev.0
```

## Non-negotiable safety rules

1. Extracted data is always a draft until a human confirms every clinically relevant field.
2. A new prescription never silently stops or replaces an active regimen.
3. Inventory is decremented by confirmed events, never merely because a reminder was scheduled.
4. Uncertain text is visibly uncertain; the system must not invent a confident value.
5. AI processing stays on the phone or household server.
6. DoseHearth remains administrative and must not provide medical advice.

See [the product requirements](docs/product-requirements.md), [safety model](docs/safety-model.md), [threat model](docs/threat-model.md), [local AI plan](docs/local-ai.md), and [competitive landscape](docs/competitive-landscape.md) before contributing.

## Licensing direction

The intended public release is source-available for noncommercial use, with a separate commercial license. Because this repository is private and the final legal text has not been reviewed, all rights are currently reserved. See [LICENSE.md](LICENSE.md).
