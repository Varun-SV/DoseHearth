# DoseHearth mobile

This directory contains the shared Flutter application plus the retained Android host for the DoseHearth mobile client.

The signed-in application is server-driven. After authentication, the client requests only resources authorized by the server and renders those returned records; production screens do not contain synthetic household names, medications, schedules, stock counts, or OCR results.

Current real-data surfaces use the DoseHearth API for:

- the household mobile-data revision used to reject mixed read generations (`GET /api/v1/mobile/data-revision`);
- authorized profiles, including archived profiles that remain in scope (`GET /api/v1/profiles?include_archived=true`);
- medications (`GET /api/v1/medications`);
- regimens, including stopped regimens needed to describe dose history (`GET /api/v1/regimens?include_stopped=true`);
- the rolling Today schedule (`GET /api/v1/schedule/today`);
- recent dose history (`GET /api/v1/doses?limit=100`);
- stock lots (`GET /api/v1/inventory/lots`).

A successful sync must observe the same household data revision before and after the six correlated resource reads. If a household mutation commits during that fan-out, the pass is discarded and retried rather than being published or cached as one mixed snapshot.

Manager accounts receive household-wide data, normal members receive only their linked self profile, and caregiver/guest accounts receive only explicitly delegated profiles. The client also applies a fail-closed profile filter to returned data as defense in depth; the server remains the authorization authority.

The signed-in surface renders authorized profiles, Today, medications, regimens, dose history, and inventory as read-only server records. Scheduled doses preserve the server-returned local wall time and timezone, decimal quantities are not rounded to one decimal place, date-only inventory expiry values keep their stored calendar date, and regimen summaries include their stored scheduling constraints. While the signed-in surface remains open and online, data is refreshed periodically so rolling Today statuses do not remain stale indefinitely.

Document capture/OCR, a dedicated attention feed, and document records are not implemented by the server yet. Mobile surfaces say so rather than displaying placeholder medical records.

## Offline data

Successful server data is stored through the encrypted `cache.profile:...` namespace owned by the authorization cache-pruner contract. On Android those values are AES-GCM encrypted in SQLite and the encryption key is held by Android Keystore.

Manager sessions use one authoritative whole-household snapshot. Member/caregiver/guest sessions use one authoritative encrypted scoped envelope containing the complete current snapshot plus the exact server-verified profile-ID set. That single secure-store row is the generation commit point, so an interrupted cleanup cannot combine a new profile row with an older row and resurrect a deleted medication, dose, or stock record. Legacy multi-profile rows are never merged; only a single-profile v1 row has a safe migration fallback.

The app may display the last successful encrypted snapshot while offline only while the previously verified authentication session remains non-expired. If authorization refresh reports the device offline, the data layer does **not** perform new server requests until authorization can be revalidated. Revoked profile scopes are pruned by the authentication layer, and logout/account switching clears profile caches and the pending dose outbox.

There is no synthetic fallback when a server has no records or a device has no cache. An uncached online launch displays an explicit loading state until the initial request finishes; only a completed response may produce empty-record messages.

## Android host

The Android project is committed under `mobile/android` with the stable application ID `in.varunsv.dosehearth`. It is generated from and pinned to Flutter 3.44.9's Android template.

Native foundations include:

- exact `AlarmManager` scheduling when Android grants exact-alarm special access, with an inexact `setAndAllowWhileIdle` fallback;
- reboot / exact-alarm-permission-change rescheduling;
- high-importance private reminder notifications and capability-checked full-screen intents;
- Android 13+ notification-permission bridging;
- notification/full-screen actions bridged back into Dart rather than silently recording a medical action natively; and
- AES-GCM encrypted SQLite records with a non-exportable Android Keystore key for reminders and durable offline data.

Cloud backup is disabled for the Android application.

The current transport remains HTTPS-only and uses normal certificate verification. Deliberate operator-approved HTTP support, with a strong warning and per-server consent, is a separate transport change and is not part of the server-driven-data work.

## Running Android locally

Use Flutter 3.44.9 (the same version pinned by CI), then:

```bash
cd mobile
flutter pub get
flutter analyze
flutter test
flutter run
```

Keystores, certificates, provisioning profiles, and generated `key.properties` files must never be committed.

## Android CI artifacts

Pull-request CI builds a release-mode APK and AAB using Flutter 3.44.9 and uploads them as a **development-signed CI artifact**. This is a compile/installability gate and a convenient preview artifact; it is not a DoseHearth product release and is not published to GitHub Releases.

Production APK/AAB publication remains a later release-engineering step. The permanent Android signing key will be supplied through GitHub secrets and retained offline once configured.

## Work still required

- Wire real dose-resolution writes and offline outbox replay into the server-driven Today/reminder experience; the encrypted outbox and server idempotency contract already exist, but this PR keeps the new data surfaces read-only rather than retaining the old synthetic reminder action screen.
- Deliberate insecure-HTTP opt-in for operator-approved LAN deployments while keeping HTTPS the default.
- iOS local notifications, background reconciliation, notification categories, and optional Critical Alerts entitlement handling.
- Camera/document picker, on-device OCR adapter, barcode scanning, HealthKit, and Health Connect.
- Production Android signing and coordinated APK/AAB release publication.
