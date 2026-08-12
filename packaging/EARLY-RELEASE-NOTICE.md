# Early release — signature warning

This asset was built by DoseHearth's GitHub Actions release pipeline, but the platform publisher certificate or store account is not configured yet.

- Windows SmartScreen or macOS Gatekeeper may show an unknown-publisher warning.
- Linux packages are distributed as direct downloads, not through a signed package repository.
- Android assets ending `PERMANENT-KEY` use the configured DoseHearth update key. If the signing secrets are not configured, assets are explicitly named `DEVELOPMENT-SIGNED`; those bootstrap builds are for direct testing only and cannot be upgraded in place to a future production-signed build, so uninstall them before switching signing keys.
- iOS builds are omitted until Apple signing and TestFlight credentials are configured.

Verify the asset against `SHA256SUMS` and the included provenance evidence. When the repository plan supports GitHub cryptographic build attestations, verify that attestation as well. These labels and warnings are removed automatically for platforms whose production signing credentials have been configured and verified.
