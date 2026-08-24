# Early release — signature warning

This asset was built by DoseHearth's GitHub Actions release pipeline, but the platform publisher certificate or store account is not configured yet.

- Windows SmartScreen or macOS Gatekeeper may show an unknown-publisher warning.
- Linux packages are distributed as direct downloads, not through a signed package repository.
- Android assets ending `PERMANENT-KEY` use the configured DoseHearth update key. If the signing secrets are not configured, assets are explicitly named `DEVELOPMENT-SIGNED`; those bootstrap builds are for direct testing only and cannot be upgraded in place to a future production-signed build, so uninstall them before switching signing keys.
- The iOS `UNSIGNED-QUALIFICATION` archive proves the release-mode application builds, but it is not installable on a normal iPhone. A signed/TestFlight iOS delivery still requires an Apple distribution identity, provisioning profile, and App Store Connect configuration.
- Android/iOS remote wake-ups are enabled only when the coordinated build receives the complete `DOSEHEARTH_FIREBASE_*` repository-variable group and the operator configures the matching FCM/APNs project. Without that group, local reminders continue to work but push escalation is deliberately disabled in the app build.

Verify the asset against `SHA256SUMS` and the included provenance evidence. When the repository plan supports GitHub cryptographic build attestations, verify that attestation as well. These labels and warnings are removed automatically for platforms whose production signing credentials have been configured and verified.
