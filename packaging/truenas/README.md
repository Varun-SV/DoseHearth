# DoseHearth for TrueNAS

TrueNAS SCALE supports x64 hardware. Import `compose.yaml` as a custom app and review the storage and port mapping before deploying it. TrueNAS manages the container runtime; users do not need to install Docker themselves.

The app listens on port 8765. Do not expose it directly to the internet. Configure HTTPS through your trusted reverse proxy or connect through a household VPN.
