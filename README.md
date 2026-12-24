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
- Encrypted originals, phone and server OCR, configurable local image and text models, field review, prescription versions, schedule preview, and explicit activation.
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

### Run a local evaluation without Docker

Install the server in a Python 3.12 virtual environment and build the web client as described in [Development](docs/development.md). From the repository root with the environment active, run `python scripts/evaluate.py`. Open [the local evaluation server](http://127.0.0.1:8765) and create a test household. Use synthetic data only. This launcher ignores existing DoseHearth environment settings, listens on loopback and keeps its own state and key in `data/evaluation/`. Press Ctrl+C to stop.

If you already run a local model service, configure its address in the app. To start a separate installed Ollama instance with an existing model store instead, add `--ollama-models PATH_TO_MODEL_STORE`. This option requires port 11434 to be free. It makes no model downloads.

## Try a prescription scan

Use a synthetic JPEG or PNG. Sign in as a household manager, create the matching profile, then open **Records & sharing → Configure models**. Choose the server running your model, click **Save & discover models**, select a vision model for **Image to fields**, and save the assignments. Upload the original, choose the scan method and check its destination before you click **Run scan**.

Compare every proposal with the original. Review the subject, exact medication wording, quantity, unit and schedule. Creating a draft, approving it and activating a previewed regimen are separate steps. You can also enter missing fields manually and finish review without a model.

See [local model setup and troubleshooting](docs/local-ai.md) and [the synthetic browser test](docs/development.md#prescription-browser-test).

## Non-negotiable safety rules

1. Extracted data is always a draft until a human confirms every clinically relevant field.
2. A new prescription never silently stops or replaces an active regimen.
3. Inventory is decremented by confirmed events, never merely because a reminder was scheduled.
4. Uncertain text is visibly uncertain; the system must not invent a confident value.
5. Use phone OCR, household server OCR or a trusted model service on the household network. Verify where that service processes and retains data.
6. DoseHearth remains administrative and must not provide medical advice.

See [the product requirements](docs/product-requirements.md), [safety model](docs/safety-model.md), [threat model](docs/threat-model.md), [local AI plan](docs/local-ai.md), and [competitive landscape](docs/competitive-landscape.md) before contributing.

## Licensing direction

The repository is public. [LICENSE.md](LICENSE.md) contains the current all-rights-reserved notice. The planned noncommercial and commercial license terms still need owner and legal review.
