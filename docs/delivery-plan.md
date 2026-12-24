# Delivery plan and release gates

The repository is public. The software remains pre-alpha and is intended for evaluation with synthetic data. The release gates below still apply.

## Milestones

1. **M0 — Foundation:** repository standards, safety model, threat model, canonical schema, deterministic schedule/inventory kernels, CI.
2. **M1 — Household core:** setup modes, local accounts/invitations, OIDC, roles, profiles, caregiver expiry, audit floor.
3. **M2 — Medication loop:** prescription versions, complete schedule families, offline mobile alarms/actions, escalation, inventory lots and forecasts.
4. **M3 — Documents:** encrypted storage, phone/server OCR, 6 GB GPU VLM profile, review workstation, language packs, barcode adapters.
5. **M4 — Records and sharing:** lab/general-record fields, emergency card, reports, expiring links, encrypted exports.
6. **M5 — Interoperability:** FHIR R4/R5 adapters, HealthKit, Health Connect, calendars, widgets, wearables, Home Assistant, MQTT, webhooks.
7. **M6 — Operations:** Docker-free native services and one-click installers, managed and external PostgreSQL modes, optional Docker/NAS packages, SQLite and PostgreSQL backup qualification, scheduled restore tests, upgrade/rollback, multi-household hardening.
8. **M7 — Release qualification:** translations, accessibility, security assessment, safety validation, store review, legal/license review, documentation.

## Release gates

- Zero path from unreviewed extraction to an active regimen.
- Schedule conformance corpus passes across server, Android, and iOS for DST, time-zone travel, restarts, clock changes, and offline periods.
- Dose event and inventory reconciliation is idempotent under duplicate, delayed, and reordered sync.
- Tenant-isolation test suite and independent security review pass.
- Backup restore tests succeed from every supported destination and version window.
- Every launch language passes human review for reminders, action labels, safety text, reports, and extraction fixtures.
- Accessibility review covers screen readers, large text, contrast, motor accessibility, and alarm actions.
- Android and iOS behavior is described without promising an impossible non-dismissible alarm.
- Regulatory and license review is complete for initial distribution markets.
