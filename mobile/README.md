# DoseHearth mobile

This directory contains the shared Flutter domain and UI shell. Native Android/iOS project files are intentionally generated from the pinned Flutter toolchain once the mobile CI image is selected:

```bash
cd mobile
flutter create --platforms=android,ios --org in.varunsv --project-name dosehearth_mobile .
flutter test
flutter run
```

Review generated changes before committing; do not overwrite `lib/`, `test/`, `pubspec.yaml`, or this file.

Release CI generates these platform directories in an isolated checkout, applies the stable `in.varunsv.dosehearth` application identifier, and injects signing material from GitHub secrets. Keystores, provisioning profiles, certificates, and generated `key.properties` files must never be committed.

## Native bridges still required

- Android exact-alarm permission, reboot rescheduling, notification actions, and policy-compliant full-screen intent fallback.
- iOS local notifications, background reconciliation, notification categories, and optional Critical Alerts entitlement handling.
- Encrypted SQLite using an OS-keystore-wrapped database key.
- Camera/document picker, on-device OCR adapter, barcode scanning, HealthKit, and Health Connect.
- Secure device enrollment, certificate trust guidance, and VPN/direct-HTTPS connection setup.

The current outbox is an in-memory contract and test fixture. It must be replaced by encrypted durable storage before device testing. The UI uses synthetic data only.
