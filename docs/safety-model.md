# Safety model

DoseHearth is administrative software. Its safest failure mode is to show uncertainty and request human action.

## Safety invariants

1. **No unreviewed activation.** OCR, barcode, import, and model output can create only a draft.
2. **No implicit replacement.** Activating a prescription requires an explicit decision for every overlapping active regimen.
3. **No invented certainty.** Low-confidence and conflicting fields remain unresolved; a guessed value cannot be presented as verified.
4. **No scheduled stock mutation.** Only confirmed dose events or explicit inventory transactions change physical stock.
5. **No medical advice.** The system does not recommend whether a person should take, stop, replace, or change a medicine.
6. **Reversible administration.** Corrections append compensating history and preserve the original event.
7. **Platform-honest alarms.** Android and iOS limitations are stated plainly; visual persistence is not described as guaranteed.
8. **Local processing.** Health data is not sent to a hosted AI provider.

## Document review gate

Each extracted field stores:

- Raw source text and normalized candidate.
- Page and bounding geometry.
- OCR and extraction model/version.
- Confidence and validation warnings.
- Reviewer, decision, and timestamp.

Activation is blocked until required fields are confirmed: subject, medicine identity as written, strength where present, dose amount/unit, route where present, schedule, start/end constraints, prescriber/document date where applicable, and every unresolved conflict.

## Reminder lifecycle

```mermaid
stateDiagram-v2
  [*] --> Scheduled
  Scheduled --> Alerting: Due
  Alerting --> Snoozed: Snooze
  Snoozed --> Alerting: Snooze expires
  Alerting --> Resolved: Permitted action
  Alerting --> Realerting: Grace elapsed
  Realerting --> ManagerEscalated: Escalation elapsed
  ManagerEscalated --> Resolved: Permitted action
  Resolved --> Corrected: Append correction
```

Dismissal of an OS notification does not transition the dose to resolved. A prescription defines which resolution actions are valid and whether they consume inventory.

## Platform constraints

- Android exact alarms and full-screen intents are permission- and policy-controlled and may degrade to prominent notifications.
- iOS notifications are dismissible. Critical Alerts require a special entitlement and do not make a notification literally non-dismissible.
- The reliable invariant is that unresolved state persists in DoseHearth, re-alerts according to policy, and escalates when configured.

## Human factors

The UI must avoid color-only status, provide large accessible actions, require deliberate confirmation for regimen activation, show the original document beside extracted data, and distinguish "not recorded" from "not taken." Reports state that adherence reflects recorded actions and may be incomplete.
