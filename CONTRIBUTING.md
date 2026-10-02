# Contributing

DoseHearth handles medication schedules and sensitive household records, so correctness beats velocity.

Before opening a change:

1. Read `docs/safety-model.md` and `docs/architecture.md`.
2. Keep domain calculations deterministic and independent of UI or AI output.
3. Add tests for boundary cases, including time zones, daylight-saving changes, unit conversion, offline replay, and tenant isolation where applicable.
4. Never add telemetry, remote AI, or third-party data transmission without an explicit architecture decision and household opt-in.
5. Do not include real prescriptions, patient data, tokens, model weights, or production backups in fixtures.

Pull requests should state the safety impact, migration impact, test evidence, and whether the change affects offline synchronization.

## Development checks

Run the checks for each changed surface:

```bash
cd server && pytest && ruff check src tests
cd ../web && npm ci && npm run typecheck && npm run test && npm run build
cd ../mobile && flutter analyze && flutter test
cd .. && mkdocs build --strict
python -m unittest discover -s scripts/tests -v
```

The [development guide](docs/development.md) explains local setup. The [release-engineering guide](docs/release-engineering.md) documents Pages and setup-package workflow boundaries.

## Actions budget and draft pull requests

Open work in progress as a **draft pull request**. CI, documentation validation,
dependency audits, and Docker developer bundles skip all runner jobs while the PR
is draft. Pushes to a draft do not allocate runners. Mark the PR **Ready for review**
when local validation is complete; that event runs the normal checks, and later
pushes to a ready PR rerun them. Converting back to draft cancels older CI, audit,
and developer-bundle runs through their existing concurrency groups.

Checks on `main`, scheduled dependency audits, and manual workflows are preserved.
Release builds still run only for a `VERSION` change on `main` or a manual release.
Do not bump `VERSION` in the workflow-budget PR; use a separate release-fix PR.
