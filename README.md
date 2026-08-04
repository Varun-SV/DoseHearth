# DoseHearth

DoseHearth is a self-hosted household medication and health-record platform. A household-controlled server coordinates offline-capable Android and iOS clients, prescription review, flexible medicine inventory, reminders, caregiver escalation, and local-only document extraction.

> **Project status:** pre-alpha. The medication loop works end to end — household setup, sign-in, profiles, medicines, regimens, scheduling, dose logging, and inventory — but DoseHearth has not been through a security assessment, has no backup or upgrade story, and is not ready for real medication decisions or production health data. Use synthetic data only.

## What makes DoseHearth different

- A household-controlled server with both single-household and isolated multi-household setup modes.
- Independent adults, children, dependent adults, pets, and time-limited caregivers in one permission model.
- Flexible inventory for tablets, strips, blister packs, bottles, liquids, puffs, patches, sachets, ampoules, and custom units.
- Stock forecasts derived from active prescriptions; physical stock changes only after a confirmed dose or explicit inventory transaction.
- Offline reminders and logging with idempotent synchronization when the server returns.
- Full unresolved-dose lifecycle: re-alert the member, then escalate to an authorized manager.
- Best-effort multilingual OCR and local vision extraction with mandatory field-level review.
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

Docker Compose is the currently implemented developer integration path; no end-user installer has been released. The server creates its own schema on first boot, so there is no migration step to run. Qualified releases will provide Docker-free native services: embedded SQLite for a single household, and bundled managed PostgreSQL by default or external PostgreSQL for multi-household and care-organization installations. Docker remains optional in that target architecture.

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
