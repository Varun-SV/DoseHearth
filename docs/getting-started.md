# Getting started

## Current status

DoseHearth is a private-development, pre-alpha foundation. The repository currently demonstrates deterministic schedule preview, time-zone and daylight-saving resolution, flexible inventory conversion and run-out forecasting, a household administration UI shell, an offline mobile outbox foundation, and a PostgreSQL tenant-isolation baseline.

It does **not** yet provide the complete medication loop, production authentication, encrypted document storage, qualified OCR, native alarm bridges, reliable backup restoration, or a release-grade installer. Use synthetic data only.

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

Open `https://localhost`. The local development certificate may require browser approval. The API health endpoint is available at `https://localhost/healthz`.

!!! warning "No production health data"
    The foundation has not completed authentication, authorization, backup, upgrade, retention, security-assessment, or recovery gates. Treat every deployment as disposable development infrastructure.

## Current evaluation artifacts

| Route | Intended user | Output |
| --- | --- | --- |
| Source checkout | Contributors | Full monorepo and development commands |
| Portable Docker bundle | Home-server and NAS users | ZIP or TAR.GZ with deployment source, configuration, checksums, and setup command |
| OS package wrapper | Users evaluating MSI, DEB/RPM, or PKG installation mechanics | Operating-system package containing the Docker deployment payload and management command |

These pre-alpha package wrappers still require Docker. They are internal build-pipeline prototypes, not released end-user installers.

The complete-release target is a Docker-free native service using embedded SQLite for a single household. Multi-household and care-organization installations use bundled, DoseHearth-managed PostgreSQL by default or connect to an external PostgreSQL service. Docker Compose remains an optional deployment route. See the accepted [server storage profile](decisions/server-storage-profiles.md) and [release installer](decisions/release-installers.md) decisions.

Continue with [Installation](installation.md) or [Development](development.md).
