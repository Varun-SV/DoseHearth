# DoseHearth server setup

This unsigned package contains the DoseHearth pre-alpha Docker deployment source and a small operating-system management command.

## Safety status

- Development and evaluation only.
- Synthetic data only.
- No medical advice or production health-data support.
- Docker Engine or Docker Desktop with Compose v2 is required.

## Start

Linux or macOS:

```bash
./dosehearth setup
```

Windows PowerShell:

```powershell
.\dosehearth.ps1 setup
```

Run `doctor` first if setup reports a prerequisite problem. The command creates independent random PostgreSQL credentials for the administrator, runtime, migration, backup, and restore roles; creates separate encryption and backup secrets in `.env`; validates the Compose model; and starts the local stack. Copy the backup passphrase to a separate password manager before relying on backups, and review the generated configuration before enabling remote access.

The management command never deletes Docker volumes. Read the public installation and operations documentation before proceeding.
