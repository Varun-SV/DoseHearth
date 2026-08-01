# Competitive landscape

Research refreshed 1 August 2026. This is a product comparison, not a claim that competitors are unsafe or unsuitable.

| Product | Relevant strengths | Difference from DoseHearth's target |
| --- | --- | --- |
| [Medisafe](https://medisafeapp.com/pro-tip-add-a-medfriend/) | Mature mobile reminders, refill tracking, complex schedules, reports, and Medfriend escalation after missed-dose alerts | Hosted consumer service rather than a household-controlled Jellyfin-style server; not positioned as a local document/record extraction platform |
| [ScanMyPills](https://apps.apple.com/us/app/scanmypills-family-caregiver/id6754493741) | Family Care Circle, shared dose actor/history, label OCR, refill alerts, reconciliation, emergency summaries, and audit trail | Mobile service using account infrastructure rather than a general self-hosted server; DoseHearth targets offline server sync, local pluggable OCR/VLM, arbitrary stock packaging, and broader records/interoperability |
| [mojApteczka](https://apps.apple.com/sg/app/mojapteczka/id6760895282) | Family medicine cabinet, expiry tracking, package/prescription scanning on-device, explicit user confirmation, and Poland's official drug registry | Region-specific mobile cabinet rather than a globally extensible self-hosted household record server |
| [Medicine Cabinet](https://github.com/snachodog/medicine-cabinet) | Self-hosted household medication, prescription, profile, sharing, and dose-history management | Strong direct overlap; DoseHearth additionally targets offline native alarms, manager escalation, local multilingual document extraction, arbitrary packaging conversions, general records, and FHIR/integration adapters |
| [MedAssist-ng](https://github.com/DanielVolz/medassist-ng) | Self-hosted Docker deployment, multi-person support, OIDC, stock across packs/blisters/loose pills, schedules, run-out warnings, and notification channels | Strong direct overlap in self-hosted medication inventory; DoseHearth's planned differentiators are offline Android/iOS state, prescription review/versioning, medical-record ingestion, caregiver permissions/escalation, and global local-only OCR |
| [MedAssist](https://github.com/njic/medassist) | Simple self-hosted inventory, reorder reminders, schedule dashboard, and travel quantity planning | Narrower inventory/planning scope and no complete household record/mobile/OCR architecture |
| [Darnahi](https://github.com/seapoe1809/Health_server) | Self-hosted medical history and FHIR R4-oriented records with local AI | Broader health-assistant direction including personalized suggestions; DoseHearth deliberately stays administrative and centers medication logistics and reminders |

## Conclusion

The family-manager idea is valuable, but family visibility or caregiver alerts alone are not unique: Medisafe, ScanMyPills, mojApteczka, and self-hosted projects already cover meaningful parts of it. DoseHearth's defensible product thesis is the **combination** of:

1. Household-controlled self-hosting.
2. Reliable offline native reminders and event synchronization.
3. Explicit caregiver escalation and expiring granular access.
4. Prescription-version review with no automatic activation or replacement.
5. Arbitrary packaging/lot inventory tied only to confirmed events.
6. Local multilingual document extraction across prescriptions and general records.
7. Emergency sharing, FHIR adapters, and home-automation integrations in one system.

No mature project found in this review clearly ships that complete bundle. This is a time-bounded finding, not proof that no such project exists.
