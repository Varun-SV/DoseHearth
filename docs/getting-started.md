# Getting started

## Current status

DoseHearth is pre-alpha. The core medication loop works end to end: set up a household, sign in, add profiles and medicines, create a regimen on a fixed, interval, or as-needed schedule, see the day's doses, record what was taken, and watch stock and run-out forecasts follow from those confirmed doses.

It does **not** yet provide encrypted document storage, OCR or extraction, native alarm bridges, caregiver escalation, push notifications, reliable backup restoration, or a release-grade installer. It has had no security assessment. Use synthetic data only.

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
    Authentication and household authorization are implemented, but backup, upgrade, retention, security-assessment, and recovery gates are not. Treat every deployment as disposable development infrastructure.

## Current evaluation artifacts

| Route | Intended user | Output |
| --- | --- | --- |
| Source checkout | Contributors | Full monorepo and development commands |
| Portable Docker bundle | Home-server and NAS users | ZIP or TAR.GZ with deployment source, configuration, checksums, and setup command |
| Native release pipeline | Maintainers validating release engineering | Short-lived native packages; never an end-user download unless the coordinated draft passes and publishes |

The source-evaluation archives still require Docker. They are deliberately named developer bundles and never use native installer extensions. Official native packages contain the runtime and do not require Docker.

The complete-release target is a Docker-free native service using embedded SQLite for a single household. Multi-household and care-organization installations use bundled, DoseHearth-managed PostgreSQL by default or connect to an external PostgreSQL service. Docker Compose remains an optional deployment route. See the accepted [server storage profile](decisions/server-storage-profiles.md) and [release installer](decisions/release-installers.md) decisions.

Continue with [Installation](installation.md) or [Development](development.md).
