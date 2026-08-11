# DoseHearth mobile

This directory contains the shared Flutter application, domain contracts, reminder abstractions, and offline-sync foundation for the DoseHearth Android and iOS clients.

The current UI implements the approved pre-alpha product direction for:

- household Today dashboard and family context;
- medicines, stock, expiry, and prescription-review surfaces;
- full-screen dose-resolution flow;
- records and household profile foundations; and
- household-server enrollment / connection UI.

The screens still use synthetic records. Server enrollment, durable encrypted storage, and native platform capabilities are intentionally represented as UI/behavioral foundations until the corresponding APIs and bridges are implemented.

## Running the shared Flutter app

Native Android/iOS project files are not committed yet. For local UI development, generate them from the pinned Flutter toolchain without overwriting the tracked shared files:

```bash
cd mobile
flutter create --platforms=android,ios --org in.varunsv --project-name dosehearth_mobile .
flutter test
flutter run
```

Review generated native changes before committing. Keystores, provisioning profiles, certificates, and generated `key.properties` files must never be committed.

The next mobile engineering phase is to retain and customize the Android project for DoseHearth-specific native behavior, then add APK/AAB build and release automation. The coordinated release workflow does not publish mobile artifacts yet.

## Native bridges still required

- Android exact-alarm permission, reboot rescheduling, notification actions, and policy-compliant full-screen intent fallback.
- iOS local notifications, background reconciliation, notification categories, and optional Critical Alerts entitlement handling.
- Encrypted SQLite using an OS-keystore-wrapped database key.
- Camera/document picker, on-device OCR adapter, barcode scanning, HealthKit, and Health Connect.
- Secure device enrollment, certificate trust guidance, and VPN/direct-HTTPS connection setup.

The current outbox is an in-memory contract and test fixture. It must be replaced by encrypted durable storage before device testing with real household data.
