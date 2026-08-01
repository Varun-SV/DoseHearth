# Threat model

## Assets

- Identity and household membership.
- Prescription images, medical records, lab data, and extracted text.
- Medication schedules, adherence events, inventory, and emergency summaries.
- Access grants, device credentials, backup keys, and audit history.

## Trust boundaries

```mermaid
flowchart TD
  U["Household member"] --> D["Mobile or browser"]
  D --> N["Untrusted network"]
  N --> S["Household server"]
  S --> DB[("Database and documents")]
  S --> B["Encrypted backup destination"]
```

The device, network, server process, host administrator, backup destination, and optional push provider are distinct boundaries. In multi-household mode, every household is mutually untrusted even when hosted by one operator.

## Primary threats and controls

| Threat | Required controls |
| --- | --- |
| Cross-household data access | Household ID on every owned row, authorization at service boundaries, forced PostgreSQL row policies, separate migration/runtime roles, negative isolation tests |
| Stolen phone | Encrypted local database, OS-backed device key, biometric/PIN re-entry for sensitive views, remote device revocation |
| Replayed offline action | Device-scoped idempotency key, append-only event ledger, server acknowledgement cursor |
| Malicious caregiver | Least-privilege grants by profile/action/category, automatic expiry, manager-visible access history |
| Compromised OCR/model | Sandboxed worker, no network by default, strict typed output, confidence gate, mandatory human review |
| Forged reminder action | Signed device session, occurrence binding, allowed-action validation, audit trail |
| Expired public share | High-entropy token, stored token hash, hard expiry, revocation, read-only scoped projection |
| Backup disclosure | Client/server-side encryption before upload, separate backup passphrase/key, restore verification |
| Host theft while powered off | User-verified host full-disk encryption and documented setup check |
| Compromised/root host | Explicitly outside confidentiality guarantee; minimize exposure, patch host, isolate service, use dedicated operator controls |
| Push metadata disclosure | Household opt-in; opaque random event ID only; fetch details over authenticated HTTPS |
| Supply-chain compromise | Pinned lockfiles, dependency automation, signed releases/SBOM before public launch, minimal images |

## Mandatory audit floor

Households may configure detail, but cannot disable logging for authentication failures, membership and permission changes, caregiver grants, emergency-share creation/revocation, document deletion, prescription activation/replacement, backup/restore operations, and audit-setting changes.

## Known limitation: full-disk encryption

The chosen live-data approach relies on host full-disk encryption. A container cannot reliably prove the host volume is encrypted across every NAS and operating system. Setup therefore records an operator attestation and shows periodic guidance, but must never display a false cryptographic guarantee. Independent backup encryption remains mandatory.
