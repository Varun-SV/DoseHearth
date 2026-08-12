# DoseHearth mobile

This directory contains the shared Flutter application plus the retained Android host for the DoseHearth mobile client.

The current UI implements the approved pre-alpha product direction for:

- household Today dashboard and family context;
- medicines, stock, expiry, and prescription-review surfaces;
- full-screen dose-resolution flow;
- records and household profile foundations; and
- household-server enrollment / connection UI.

The screens still use synthetic records. Real household data must not be connected to the mobile UI until account-to-profile authorization is enforced by the server and the role-specific manager/member experience is reviewed.

## Android host

The Android project is committed under `mobile/android` with the stable application ID `in.varunsv.dosehearth`. It is generated from and pinned to Flutter 3.44.9's Android template.

Native foundations now include:

- exact `AlarmManager` scheduling when Android grants exact-alarm special access, with an inexact `setAndAllowWhileIdle` fallback;
- reboot / exact-alarm-permission-change rescheduling;
- high-importance private reminder notifications and capability-checked full-screen intents;
- Android 13+ notification-permission bridging;
- notification/full-screen actions bridged back into Dart rather than silently recording a medical action natively; and
- AES-GCM encrypted SQLite records with a non-exportable Android Keystore key for reminders and durable offline data.

Cloud backup is disabled for the Android application and cleartext network traffic is rejected. DoseHearth expects HTTPS or a private VPN path to the household server.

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

## Role-aware data access before real-data integration

The server already authenticates `manager`, `member`, `caregiver`, and `guest` memberships, but profiles are not yet linked to accounts and several read APIs are household-scoped. Before the mobile client requests real medication data we must add an explicit account-to-profile/access-grant model and enforce it server-side.

The corresponding mobile design pass should include separate login, manager household overview, and normal-member self-only experiences. Caregiver and guest views should be permission-scoped variants rather than aliases of the normal member view.

## Native work still required

- iOS local notifications, background reconciliation, notification categories, and optional Critical Alerts entitlement handling.
- Camera/document picker, on-device OCR adapter, barcode scanning, HealthKit, and Health Connect.
- Secure device enrollment, certificate trust guidance, and VPN/direct-HTTPS connection setup.
- Server-backed role/profile authorization and real-data synchronization.
- Production Android signing and coordinated APK/AAB release publication.
