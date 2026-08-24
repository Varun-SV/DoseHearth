# Getting started

## Current status

DoseHearth is pre-alpha. The server, web admin, and mobile clients can manage the medication loop: versioned calendar/elapsed/PRN/phased schedules, deterministic occurrences, encrypted offline dose/reminder actions, revision conflicts and corrections, exact inventory effects, native reminders, and caregiver escalation.

It also includes encrypted document/OCR review, expiring emergency sharing, reviewed FHIR
R4/R5 exchange, verified backup creation, and PostgreSQL forced-RLS tenant provisioning. It does
**not** yet provide real-device-qualified mobile delivery, PostgreSQL operator replacement restore,
HealthKit/Health Connect or the remaining calendar/widget/home integrations, human-qualified
translations/accessibility, or production-signed packages on every target platform. It has had no
independent security assessment. Use synthetic data only.

!!! info "No end-user installer has been released"
    Official DoseHearth releases will include Docker-free native installers. The Docker commands below are only the current developer and evaluation route.

## Evaluation path

The fastest supported evaluation path is Docker Compose:

```bash
cp .env.example .env
# Replace every CHANGE_ME value.
docker compose config --quiet
docker compose up --build
```

Open `https://localhost`. The local development certificate may require browser approval. The first visit shows a setup wizard that creates the household and its first manager account; the server refuses a second setup, so the household cannot be claimed twice. The API health endpoint is available at `https://localhost/healthz`.

!!! warning "No production health data"
    Authentication, scoped authorization, automatic pre-upgrade backups, and restore verification
    are implemented, but not every recovery/platform/integration and independent-review gate is
    complete. Treat every deployment as disposable development infrastructure.

## Current evaluation artifacts

| Route | Intended user | Output |
| --- | --- | --- |
| Source checkout | Contributors | Full monorepo and development commands |
| Portable Docker bundle | Home-server and NAS users | ZIP or TAR.GZ with deployment source, configuration, checksums, and setup command |
| Native release pipeline | Maintainers validating release engineering | Short-lived native packages; never an end-user download unless the coordinated draft passes and publishes |

The source-evaluation archives still require Docker. They are deliberately named developer bundles and never use native installer extensions. Official native packages contain the runtime and do not require Docker.

The complete-release target is a Docker-free native service using embedded SQLite for a single household. Multi-household and care-organization installations use bundled, DoseHearth-managed PostgreSQL by default or connect to an external PostgreSQL service. Docker Compose remains an optional deployment route. See the accepted [server storage profile](decisions/server-storage-profiles.md) and [release installer](decisions/release-installers.md) decisions.

Continue with [Installation](installation.md) or [Development](development.md).
