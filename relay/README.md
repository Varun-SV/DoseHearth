# DoseHearth opaque push relay

This service is the same deployable relay for both supported modes:

- **Self-hosted:** the household/operator runs it behind their own HTTPS reverse proxy (an
  internal HTTP URL is also accepted when the relay and server share a trusted private network).
- **Hosted opaque:** an operator runs the relay for one or more household servers behind HTTPS.
  Each server receives a separate strong bearer token.

The relay necessarily receives an FCM/APNs provider token during registration. It encrypts that
token with a relay-only key and returns a random subscription handle. Later wake requests contain
only that handle and a random event UUID. They never contain a household, person, medication,
schedule, server URL, or dose result. The generic notification tells the recipient to open the
authenticated DoseHearth app, which then reads the Attention inbox from the household server.

## Required configuration

Set:

- `DOSEHEARTH_RELAY_MASTER_KEY` to URL-safe base64 encoding exactly 32 random bytes;
- `DOSEHEARTH_RELAY_CLIENT_TOKENS` to one or more comma-separated random bearer tokens, at least
  24 characters each;
- `DOSEHEARTH_RELAY_FIREBASE_SERVICE_ACCOUNT_FILE` to a Firebase service-account JSON file that
  can send FCM HTTP v1 messages; and
- `DOSEHEARTH_RELAY_DATABASE` to a persistent SQLite path.

Optional controls are `DOSEHEARTH_RELAY_REQUESTS_PER_MINUTE` (default 120) and
`DOSEHEARTH_RELAY_SUBSCRIPTION_RETENTION_DAYS` (default 180).

Run the repository profile after placing the Firebase JSON at the configured secret path:

```bash
docker compose --profile relay up --build -d relay
```

Then configure **Web admin → Settings → Notifications & integrations → Push relay** with:

- mode `Self-hosted relay` and `http://relay:8090/v1/relay` when the DoseHearth server uses the
  same Compose network; or
- mode `Hosted opaque relay` and the externally hosted `https://.../v1/relay` endpoint.

Use the matching client bearer token in the write-only relay-token field. Hosted mode refuses
plain HTTP. Do not expose the container's port directly to the public internet; terminate HTTPS,
apply ordinary infrastructure monitoring, and back up the relay database and master key.

## Development

```bash
cd relay
python -m pip install -e '.[dev]'
pytest
ruff check src tests
```
