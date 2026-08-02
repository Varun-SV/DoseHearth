# Development

## Prerequisites

- Python 3.12
- Node.js 22 and npm
- Flutter stable with a Dart SDK compatible with `mobile/pubspec.yaml`
- Docker Engine or Docker Desktop with Compose v2 for integration testing

## Server

```bash
python -m venv .venv
. .venv/bin/activate
python -m pip install -e './server[dev]'
cd server
pytest
ruff check src tests
```

## Web administration

```bash
cd web
npm ci
npm run typecheck
npm run test
npm run build
```

## Mobile foundation

```bash
cd mobile
flutter pub get
flutter analyze
flutter test
```

## Documentation

```bash
python -m pip install -r docs/requirements.txt
mkdocs serve
mkdocs build --strict
```

## Setup-package tooling

```bash
python scripts/build_setup_bundle.py --all --version 0.1.0-dev.0
python -m unittest discover -s scripts/tests -v
```

The generated archives go to `dist/setup/`, which is ignored by Git. Native MSI, DEB, RPM, and PKG outputs are built on GitHub-hosted runners because their packaging tools are platform-specific.

`VERSION` is the shared product-version source of truth. Check synchronization with `python scripts/release/versioning.py check`. A development version containing the prerelease identifier `dev`, `development`, or `snapshot` cannot trigger a product release.

## Pull-request expectations

Every change should explain its safety impact, migration impact, offline behavior, and validation evidence. Medication-domain behavior must be deterministic and covered at boundaries. Never use real prescriptions or health records as fixtures.
