# Product requirements

## Product statement

DoseHearth is a self-hosted household medication and medical-record organizer. It stores records, turns reviewed prescriptions into deterministic schedules, reminds people on their phones, reconciles confirmed doses with flexible inventory, and escalates unresolved reminders to authorized household managers. It is administrative software, not a clinician.

## Release policy

The public product is released only when the complete vision and the release gates in `delivery-plan.md` are satisfied. Private development builds and controlled test households may use incomplete milestones with synthetic data and explicit pre-alpha labeling.

## Users and access

One installation can be configured during setup for either one household or multiple isolated households.

Supported profiles:

- Independent adults.
- Children and dependent adults.
- Pets.
- Temporary caregivers and guests.

A household manager has full access to household profiles. Temporary access is explicitly scoped by profile, permitted actions, record categories, and expiry. Local invitation links or QR codes are required; OIDC/SSO is optional.

## Connectivity and offline behavior

- Clients connect through direct HTTPS or a user-managed VPN.
- Reminders, permitted actions, and dose logging work without the server.
- Synchronization is idempotent and preserves an append-only history when connectivity returns.
- Opaque APNs/FCM wake-up identifiers are configurable per household; notification payloads contain no medication or person details.

## Medication and inventory

Medication identity preserves the exact source wording while optionally mapping regional identifiers and normalized active ingredient, strength, and dosage form. Fully custom medicines are supported.

Inventory supports arbitrary nested packaging and canonical consumption units, including strips, blister packs, boxes, bottles, tablets, capsules, liquids, drops, puffs, patches, sachets, ampoules, and household-defined units. Each stock lot can record quantity, batch, expiry, acquisition date, source, location, and conversion metadata.

An active prescription updates the projected run-out date immediately. Planned reminders do not change physical stock. Only confirmed doses and explicit stock transactions change on-hand balances.

## Scheduling

The engine must support:

- Fixed local times, weekdays, and calendar dates.
- Elapsed intervals and per-prescription travel time-zone behavior.
- As-needed doses with prescribed limits.
- Tapers, cycles, alternating doses, and meal-relative timing.
- Prescription-configured actions such as taken, snooze, skip-with-reason, held-by-clinician, refused, vomited, or custom administrative states.

Unresolved reminders re-alert the member and then notify an authorized manager after a prescription-configured grace period. A mobile OS may allow a visual notification to be dismissed; the underlying dose remains unresolved until an allowed resolution is recorded.

## Documents and extraction

Inputs include prescription photos/PDFs, packaging, labels, barcodes, discharge or visit instructions, lab reports, and general medical records. OCR and structured extraction are best effort across document layouts and handwriting.

All processing occurs on the phone or server. CPU-only execution is supported; phone OCR can provide a faster path, while a local GPU profile targets systems with approximately 6 GB VRAM. Every extracted field retains source coordinates, confidence, model provenance, and review state.

No extraction may directly activate or alter a regimen. A scan creates a draft. A manager confirms the new prescription and manually decides whether an old regimen is stopped.

## Languages

The mobile apps, web administration, reminders, exports, generated reports, OCR, and structured extraction are multilingual. Distribution combines curated human-reviewed launch languages, downloadable offline OCR/language packs, community translation packs, and an English fallback for missing strings.

## Records and interoperability

Lab and general medical records structure every identifiable field without interpreting clinical meaning. Internal resources align with FHIR concepts and provide versioned R4/R5 import/export adapters. Optional regional drug identifiers include RxNorm, WHO ATC, and country-specific sources.

Complete-release integrations include Apple Health, Android Health Connect, calendars, widgets, wearable reminders, Home Assistant, MQTT, generic webhooks, and secure FHIR exchange.

## Emergency access

- Printable/exportable medication summary.
- Offline emergency medication card.
- Expiring read-only QR or web link.
- Secure selective sharing with a doctor or caregiver.

## Operations

The release must provide Docker-free native installers for nontechnical families and professionally managed systems, while retaining Docker Compose as an optional route for home servers, NAS systems, and home labs. A single-household setup uses embedded SQLite. Multi-household and care-organization setups use PostgreSQL and database-enforced tenant isolation. Their installers provide a DoseHearth-managed PostgreSQL service by default and an external PostgreSQL connection option for professional operators.

Backups include encrypted manual export, encrypted local/NAS snapshots, S3-compatible or WebDAV destinations, scheduled restore tests, and backup-health alerts. Backup and restore qualification applies independently to both server data profiles.

Live database encryption relies on host full-disk encryption by product decision. The UI must clearly explain that this protects powered-off media, not data from a running compromised host or privileged operator. Audit history detail is configurable per household, with a mandatory security minimum that cannot be disabled.

## Explicit non-goals

- Diagnosing, triaging, or treating a condition.
- Recommending a dose, medicine, substitution, or interaction decision.
- Automatically interpreting whether a lab result is good, bad, or urgent.
- Silently replacing clinician instructions.
- Sending health data to a hosted AI service.
