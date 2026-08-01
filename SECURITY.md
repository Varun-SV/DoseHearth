# Security policy

DoseHearth is pre-alpha and must not be used with production health data.

## Reporting a vulnerability

Use GitHub's private vulnerability reporting or a private security advisory for this repository. Do not disclose household data, credentials, access tokens, prescription images, or a working exploit in a public issue.

## Security boundaries

- Host full-disk encryption protects powered-off storage; it does not protect data from a compromised host administrator.
- Multi-household mode isolates tenants at the application and PostgreSQL row-policy layers, but the server operator remains a trusted privileged party.
- Backups must be encrypted independently before leaving the server.
- Push services may receive only an opaque event identifier, and only when the household enables that relay.
- OCR and vision processing must run locally.

The detailed model is in `docs/threat-model.md`.
