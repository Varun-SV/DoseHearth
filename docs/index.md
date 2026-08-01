# Medication coordination that stays at home

DoseHearth is a self-hosted household medication and health-record platform. It is designed to coordinate reviewed prescriptions, flexible stock, offline reminders, caregiver escalation, and local-only document extraction without turning an AI model into a clinician.

!!! danger "Pre-alpha — do not use with real medication decisions"
    The current repository is an engineering foundation. It is not ready for production health data, adherence decisions, or real-world medication management. Extracted fields are always drafts and must never activate a regimen without human review.

<div class="grid cards" markdown>

-   :material-home-lock:{ .lg .middle } **Household controlled**

    ---

    Run a private household server on hardware you control, with direct HTTPS or VPN access.

-   :material-cellphone-clock:{ .lg .middle } **Offline first**

    ---

    Keep reminders and dose logging available when a phone cannot reach the server, then synchronize idempotently.

-   :material-account-group:{ .lg .middle } **Family aware**

    ---

    Coordinate independent adults, dependants, pets, and temporary caregivers with explicit access boundaries.

-   :material-file-eye:{ .lg .middle } **Local document intelligence**

    ---

    Run multilingual OCR and optional small vision models locally, while requiring field-level manual correction.

</div>

## Product invariants

1. Unreviewed OCR, barcode, import, or model output cannot activate a prescription.
2. A new prescription cannot silently replace an active regimen.
3. Scheduled reminders do not consume stock; confirmed events and explicit transactions do.
4. Uncertainty remains visible instead of being converted into a confident guess.
5. Health documents and model inputs stay on the household phone or server.
6. DoseHearth provides administrative coordination, never medical advice.

## System at a glance

```mermaid
flowchart TB
  P["Offline mobile app"] <--> G["HTTPS or household VPN"]
  W["Web administration"] <--> G
  G <--> S["DoseHearth server"]
  S <--> D[("Household data")]
  S <--> A["Local OCR and vision"]
```

## Where to begin

- Read [Getting started](getting-started.md) for the current project state and evaluation path.
- Read [Installation](installation.md) for release availability, planned Docker-free native installers, and the current developer evaluation route.
- Read the [Safety model](safety-model.md) before changing medication or reminder logic.
- Read the [Architecture](architecture.md) and [Development guide](development.md) before contributing code.
