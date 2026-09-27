# DoseHearth mobile

This directory contains the shared Flutter application and its Android and iOS hosts.

The signed-in application is server-driven. After authentication, the client requests only resources authorized by the server and renders those returned records; production screens do not contain synthetic household names, medications, schedules, stock counts, or OCR results.

Current real-data surfaces use the DoseHearth API for:

- the household mobile-data revision used to reject mixed read generations (`GET /api/v1/mobile/data-revision`);
- authorized profiles, including archived profiles that remain in scope (`GET /api/v1/profiles?include_archived=true`);
- medications (`GET /api/v1/medications`);
- regimens, including stopped regimens needed to describe dose history (`GET /api/v1/regimens?include_stopped=true`);
- a 60-day verified occurrence horizon for offline reminders (`GET /api/v1/schedule`);
- recent dose history (`GET /api/v1/doses?limit=100`);
- stock lots (`GET /api/v1/inventory/lots`); and
- caregiver attention, dose-resolution, reminder-interaction, and opaque push-registration APIs.

A successful sync must observe the same household data revision before and after the correlated resource reads. If a household mutation commits during that fan-out, the pass is discarded and retried rather than being published or cached as one mixed snapshot.

Manager accounts receive household-wide data, normal members receive only their linked self profile, and caregiver/guest accounts receive only explicitly delegated profiles. The client also applies a fail-closed profile filter to returned data as defense in depth; the server remains the authorization authority.

The signed-in surface renders authorized profiles, Today, medications, regimens, dose history, and inventory; managers also receive the caregiver Attention inbox. Authorized non-guest users can record scheduled and PRN doses, snooze reminders, and explicitly reconcile cross-device conflicts. Dose resolutions and reminder interactions use separate encrypted outboxes and a single durable device sequence. Scheduled doses preserve the server-returned local wall time and timezone, decimal quantities are not rounded to one decimal place, date-only inventory expiry values keep their stored calendar date, and regimen summaries include their stored scheduling constraints.

Authorized users can capture a camera image, choose an image/PDF/file, run Latin, Chinese,
Devanagari, Japanese, or Korean OCR on the device, edit the untrusted text proposal, and upload
the encrypted original plus proposal to the manager review queue. The phone cannot approve a
field or activate a regimen. PDFs and non-image files are uploaded for server/manual review rather
than being interpreted on the phone.

## Offline data and actions

Successful server data is stored through the encrypted `cache.profile:...` namespace owned by the authorization cache-pruner contract. Android encrypts values with AES-GCM and a non-exportable Android Keystore key; iOS uses AES-GCM with a Keychain-held key.

Manager sessions use one authoritative whole-household snapshot. Member/caregiver/guest sessions use one authoritative encrypted scoped envelope containing the complete current snapshot plus the exact server-verified profile-ID set. That single secure-store row is the generation commit point, so an interrupted cleanup cannot combine a new profile row with an older row and resurrect a deleted medication, dose, or stock record. Legacy multi-profile rows are never merged; only a single-profile v1 row has a safe migration fallback.

The app may display the last successful encrypted snapshot while offline only while the previously verified authentication session remains non-expired. If authorization refresh reports the device offline, the data layer does **not** perform new server requests until authorization can be revalidated. Revoked profile scopes are pruned by the authentication layer, and logout/account switching clears profile caches and both pending outboxes.

There is no synthetic fallback when a server has no records or a device has no cache. An uncached online launch displays an explicit loading state until the initial request finishes; only a completed response may produce empty-record messages.

## Native reminders

Both native projects use the stable application ID/bundle ID `in.varunsv.dosehearth` and are pinned to Flutter 3.44.9.

Android provides:

- exact `AlarmManager` scheduling when special access is granted, with an inexact `setAndAllowWhileIdle` fallback;
- reboot and exact-alarm-permission-change rescheduling;
- high-importance private reminder notifications and capability-checked full-screen intents;
- Android 13+ notification-permission bridging; and
- notification actions bridged back into Dart, with encrypted durable retention until acknowledged.

iOS provides equivalent standard local notifications, notification categories and actions, encrypted native action retention, and Keychain-backed storage. DoseHearth does not require Apple's Critical Alerts entitlement for the first dependable release. iOS retains the nearest reminders within the platform's pending-notification limit; Android retains and reschedules the full synchronized horizon.

Cloud backup is disabled for the Android application. HTTPS is the default and certificate verification is never silently downgraded. An operator may explicitly approve insecure HTTP per server after the app displays the transport warning; that consent does not apply to another server.

Remote wake-ups use Firebase Cloud Messaging only in builds supplied with Firebase project identifiers at compile time. Manager devices and caregiver devices with a current `view_attention` grant may register. The phone sends its provider token to the configured DoseHearth relay-registration endpoint; the household server persists only the returned opaque subscription handle. The relay must send a generic visible OS notification containing no medication, profile, dose, household, or server details. A foreground delivery, notification tap, or notification-launched app then performs the normal authenticated refresh. DoseHearth does not claim that a terminated mobile app silently fetches protected records in the background. Local reminders remain functional when remote push is disabled or unavailable.

## Running locally

Use Flutter 3.44.9 (the same version pinned by CI), then:

```bash
cd mobile
flutter pub get
flutter analyze
flutter test
flutter run
```

To enable remote wake-ups, provide the `DOSEHEARTH_FIREBASE_*` Dart defines used by `FirebasePushTokenGateway` and configure APNs for the same Firebase iOS application. Omitting them deliberately produces a local-reminders-only build.

Keystores, certificates, provisioning profiles, Firebase configuration files, and generated `key.properties` files must never be committed.

## Mobile CI artifacts

Pull-request CI builds release-mode APK/AAB artifacts and a no-codesign iOS application. These are compile/installability gates and previews; they are not DoseHearth product releases.

## Work still required

- Barcode scanning, HealthKit, Health Connect, calendar/widget integrations, and human-qualified language packs.
- Production Android and iOS signing, store provisioning, real-device notification/OCR qualification, and coordinated signed release publication.
- Production relay/APNs/FCM credential provisioning and hosted-service operations qualification.
