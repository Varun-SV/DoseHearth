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

## Prescription browser test

After building the web client, run these commands from the repository root in the server virtual environment.

```bash
python -m pip install playwright==1.66.1
python -m playwright install chromium
python scripts/smoke_prescription.py
```

If Chrome is installed, skip the Chromium download and pass `--channel chrome`. The test uses temporary household storage, a loopback provider fixture and a synthetic image. It exercises first-run setup, keyboard navigation at phone width, model discovery, upload, correction, approval without activation, medication creation, preview invalidation and a single activated schedule. It then adds stock, records a dose and checks the balance after a correction.

To try a real local model, add `--provider http://127.0.0.1:11434/v1 --model qwen3-vl:2b-instruct`. This sends the synthetic image to the selected provider. The test expects all five fields and corrects their values during review. Passing verifies the workflow. It does not measure extraction accuracy.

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
