# Opaque push relay

DoseHearth supports the same relay protocol in two deployment modes:

| Mode | Endpoint rule | Typical operator |
| --- | --- | --- |
| Self-hosted | Private HTTP or HTTPS | The household or its home-server administrator |
| Hosted opaque | HTTPS required | A trusted service operator running the reference relay for multiple homes |

During registration, the mobile app gives its FCM/APNs provider token to the relay through the
household server. The household server keeps only the random returned handle. Later escalation
requests contain that handle and a random event UUID—never a profile, medication, schedule, dose
result, household name, or server URL. The relay emits a generic visible notification; opening the
app performs the normal authenticated refresh from the household server.

The reference service is in `relay/`. It encrypts provider tokens with a relay-only 32-byte master
key, indexes them with a keyed digest, scopes every handle to a hashed client bearer token, applies
a durable per-client rate limit, and prunes inactive subscriptions. A disabled device is
unregistered promptly when possible and becomes locally disabled even if relay cleanup must retry.

## Self-hosted Compose profile

1. Create a Firebase project for the Android/iOS bundle ID `in.varunsv.dosehearth`, enable FCM/APNs,
   and place the Firebase service-account JSON at the path named by
   `DOSEHEARTH_RELAY_FIREBASE_SERVICE_ACCOUNT_FILE`.
2. Generate a URL-safe base64 32-byte `DOSEHEARTH_RELAY_MASTER_KEY` and a separate random
   `DOSEHEARTH_RELAY_CLIENT_TOKENS` bearer value. Never reuse the server master key.
3. Start the optional profile:

```bash
docker compose --profile relay up --build -d relay
```

4. In **Settings → Notifications & integrations**, select **Self-hosted relay**, enter
   `http://relay:8090/v1/relay` for the same Compose network, and save the matching bearer token.
5. Build the mobile apps with the complete `DOSEHEARTH_FIREBASE_*` Dart-define group. A build with
   no group remains intentionally local-reminders-only.

For a hosted deployment, terminate HTTPS before `/v1/relay`, issue a different high-entropy bearer
token to every household server, retain the relay database and master key securely, monitor 5xx/429
rates, and configure FCM/APNs credential rotation. The hosted relay sees network metadata and wake
timing even though the protocol payload is opaque; the settings UI describes that privacy boundary
before opt-in.

Remote push supplements rather than replaces the 60-day local reminder horizon. If the relay,
internet, APNs, or FCM is unavailable, local scheduled notifications continue to work.
