# Release credentials

Release secrets belong in **Repository settings → Secrets and variables → Actions**. Never commit a keystore, certificate, provisioning profile, private key, password, or generated `key.properties` file.

## Permanent Android update key — required before the first release

Android requires every APK to be signed, and future updates must use the same signing identity. Generate this key once on a trusted offline-capable computer:

```bash
keytool -genkeypair -v \
  -keystore dosehearth-android-release.jks \
  -alias dosehearth \
  -keyalg RSA \
  -keysize 4096 \
  -validity 10000
```

Choose unique, high-entropy store and key passwords and enter the project owner's truthful certificate identity when prompted. Then create these four GitHub secrets:

| Secret | Value |
| --- | --- |
| `ANDROID_KEYSTORE_BASE64` | Base64 encoding of the complete `.jks` file on one line |
| `ANDROID_KEYSTORE_PASSWORD` | Keystore password |
| `ANDROID_KEY_PASSWORD` | `dosehearth` key-entry password |
| `ANDROID_KEY_ALIAS` | `dosehearth` |

Keep at least two encrypted offline backups in separate physical locations, plus a printed recovery record for the alias and ownership. Test one backup with `keytool -list` before deleting any working copy. Losing this key can make seamless Android updates impossible.

## Optional credential groups

Every row in a group must be present together. A partial group blocks a release so that a package cannot silently fall back to an unsigned or non-store path.

### Windows publisher signing

| Secret | Purpose |
| --- | --- |
| `WINDOWS_SIGNING_CERTIFICATE_BASE64` | Base64 PKCS#12/PFX code-signing certificate and private key |
| `WINDOWS_SIGNING_CERTIFICATE_PASSWORD` | PFX import password |

When both are available, the workflow signs the packaged executables and MSI with SHA-256 plus a trusted timestamp. The `UNSIGNED` label is then removed for Windows.

### macOS Developer ID and notarization

| Secret | Purpose |
| --- | --- |
| `APPLE_MAC_APPLICATION_CERTIFICATE_BASE64` | Developer ID Application certificate as base64 P12 |
| `APPLE_MAC_INSTALLER_CERTIFICATE_BASE64` | Developer ID Installer certificate as base64 P12 |
| `APPLE_MAC_CERTIFICATE_PASSWORD` | P12 import password |
| `APPLE_APPLICATION_IDENTITY` | Exact Keychain Developer ID Application identity |
| `APPLE_INSTALLER_IDENTITY` | Exact Keychain Developer ID Installer identity |
| `APP_STORE_CONNECT_KEY_ID` | App Store Connect API-key ID |
| `APP_STORE_CONNECT_ISSUER_ID` | App Store Connect issuer ID |
| `APP_STORE_CONNECT_PRIVATE_KEY_BASE64` | Base64 `.p8` private key |

The full group makes code signing, package signing, notarization, and stapling release-blocking. The `UNSIGNED` label is removed only after those steps pass.

### Google Play

| Secret | Purpose |
| --- | --- |
| `GOOGLE_PLAY_SERVICE_ACCOUNT_JSON` | Play Console service-account JSON with least-privilege release access |

When configured, the coordinated release cannot publish until the AAB upload is accepted into the internal-track draft. Human review or later rollout may still be pending.

### iOS, TestFlight, and App Store

| Secret | Purpose |
| --- | --- |
| `APPLE_IOS_DISTRIBUTION_CERTIFICATE_BASE64` | Apple Distribution certificate as base64 P12 |
| `APPLE_IOS_CERTIFICATE_PASSWORD` | P12 import password |
| `APPLE_IOS_PROVISIONING_PROFILE_BASE64` | App Store provisioning profile for `in.varunsv.dosehearth` |
| `APPLE_TEAM_ID` | Apple Developer Team ID |
| `APP_STORE_CONNECT_KEY_ID` | Shared App Store Connect API-key ID |
| `APP_STORE_CONNECT_ISSUER_ID` | Shared issuer ID |
| `APP_STORE_CONNECT_PRIVATE_KEY_BASE64` | Shared base64 `.p8` private key |

Until this complete group exists, early releases include an explicit iOS-unavailable notice. Once configured, a signed IPA build and accepted TestFlight upload are mandatory.

## Secret rotation

- Never rotate the Android update key as routine hygiene. Follow the store's supported key-upgrade process if a rotation is ever required.
- Renew expiring publisher certificates before the release that crosses their expiry date.
- Revoke an App Store Connect or Google service-account key immediately if exposure is suspected, then replace the complete group before another release.
- After adding or replacing a group, run the coordinated workflow manually while the release remains a draft and inspect its signing evidence.
