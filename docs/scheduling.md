# Deterministic scheduling specification

Scheduling is a pure domain function. Given the same versioned regimen, time-zone database, evaluation interval, and travel context, every client and server must derive the same occurrence identifiers and instants.

## Rule families

| Family | Examples | Time basis |
| --- | --- | --- |
| Fixed local | 08:00 and 20:00; Monday/Friday; selected dates | Prescription-configured home zone or current travel zone |
| Elapsed interval | Every 6 hours from first dose | Absolute elapsed duration |
| PRN | As needed, at most 4 doses in 24 hours | Rolling-limit window plus optional minimum interval |
| Taper | 2 daily for 3 days, then 1 daily for 4 days | Ordered immutable phases |
| Cycle | 21 days on, 7 days off | Anchor plus repeated phase pattern |
| Alternating | 5 mg and 10 mg on alternating days | Anchor date plus phase parity |
| Relative | With breakfast; 30 minutes before a meal | Planned profile routine, dated overrides, and recorded actual routine events |

## Time-zone policy per prescription

- `home`: fixed wall-clock time in the prescription's home zone; travel changes the displayed local instant.
- `travel_local`: preserve the wall-clock time in the device's verified current zone.
- `elapsed`: preserve the absolute interval from an anchor instant.

Travel-zone changes are recorded as events and never inferred solely from a transient device clock change. The UI previews the next affected occurrences before applying a change.

## Daylight-saving behavior

- Ambiguous local time: choose the earlier instant unless the regimen explicitly selects the later fold.
- Nonexistent local time: move forward to the first valid local minute.
- Each generated occurrence stores the time-zone database version where the platform exposes it.

## Identity and revisions

Occurrence IDs are deterministic UUIDv5 values derived from regimen-version ID, rule ID, nominal local/absolute slot, and dose variant. Editing a regimen creates a new immutable version; it does not rewrite already resolved events.

## Escalation

Each occurrence carries alert time, initial grace duration, re-alert policy, manager escalation duration, and permitted resolution actions. Offline devices can execute the local portion. A manager escalation that requires push is queued until the device or server has connectivity.
