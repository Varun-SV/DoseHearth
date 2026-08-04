# Early release — signature warning

This asset was built by DoseHearth's GitHub Actions release pipeline, but the platform publisher certificate or store account is not configured yet.

- Windows SmartScreen or macOS Gatekeeper may show an unknown-publisher warning.
- Linux packages are distributed as direct downloads, not through a signed package repository.
- The GitHub Android APK uses DoseHearth's permanent update key but is not yet distributed by Google Play.
- iOS builds are omitted until Apple signing and TestFlight credentials are configured.

Verify the asset against `SHA256SUMS` and the included provenance evidence. When the repository plan supports GitHub cryptographic build attestations, verify that attestation as well. These labels and warnings are removed automatically for platforms whose production signing credentials have been configured and verified.
