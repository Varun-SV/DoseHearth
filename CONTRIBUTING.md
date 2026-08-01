# Contributing

DoseHearth handles medication schedules and sensitive household records, so correctness beats velocity.

Before opening a change:

1. Read `docs/safety-model.md` and `docs/architecture.md`.
2. Keep domain calculations deterministic and independent of UI or AI output.
3. Add tests for boundary cases, including time zones, daylight-saving changes, unit conversion, offline replay, and tenant isolation where applicable.
4. Never add telemetry, remote AI, or third-party data transmission without an explicit architecture decision and household opt-in.
5. Do not include real prescriptions, patient data, tokens, model weights, or production backups in fixtures.

Pull requests should state the safety impact, migration impact, test evidence, and whether the change affects offline synchronization.
