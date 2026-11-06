# DoseHearth native server package

This package includes the DoseHearth server runtime and local web administration interface. Docker is not required. The server stores a single household's records in an embedded SQLite database and creates it on first start, so there is no separate database to install.

On Linux and macOS DoseHearth starts **local-only** on `http://127.0.0.1:8765`; network exposure is an explicit host-operator choice. The Windows MSI exists so household phones can connect, so a fresh Windows install (or one still on the untouched old loopback default) listens on all interfaces once, and the service adds program-scoped Windows Firewall rules that allow only Private/Domain networks and Tailscale addresses (`100.64.0.0/10`, `fd7a:115c:a1e0::/48`). Choosing **Local** afterwards is respected across restarts and upgrades. Set `DOSEHEARTH_PHONE_ACCESS_DEFAULT=true|false` to override this default on any platform.

## Network model

Native packages persist host networking in the retained DoseHearth data directory as `network.json`.

The bind policy and the address clients use are intentionally separate:

- `local` — loopback only (`127.0.0.1`), the safe default.
- `all` — all IPv4 interfaces (`0.0.0.0`). This naturally covers LAN and VPN adapters without vendor-specific integration.
- `address` — bind a specific IP address **or resolvable hostname**.
- `advertised_url` — optional canonical URL for clients, QR enrollment, DNS, reverse proxies, and VPN DNS. It may differ from the bind target.
- `tls_certificate` + `tls_private_key` — optional native TLS. They must be configured together. A reverse proxy may instead terminate TLS while DoseHearth listens privately behind it.

Installed network configuration is host-level state. On Windows the tray controller requests UAC when saving it. On Linux and macOS, use administrator privileges for `network set`/`network show`; `dosehearth open` and `dosehearth network url` remain usable by an ordinary desktop user through a separate public endpoint marker that contains only the preferred URL.

Examples for an installed Linux/macOS service:

```text
sudo dosehearth network show
sudo dosehearth network set --listen-mode all --port 8765 \
  --advertised-url https://dosehearth.home.arpa

sudo dosehearth network set --listen-mode address \
  --listen-address 10.7.0.4 --port 8765 \
  --advertised-url https://meds.private.example

dosehearth network url
dosehearth open
```

Environment variables and explicit `serve --host/--port` flags remain operator overrides for containers and advanced deployments.

Changing the stored network policy requires the native service to restart. The Windows tray controller performs that restart after saving. On Linux use `sudo systemctl restart dosehearth`; on macOS use `sudo launchctl kickstart -k system/in.varunsv.dosehearth.server`.

Binding externally does **not** make the network trusted. DoseHearth authentication and household/profile authorization still apply. Operating-system firewall, VPN routing, DNS, and reverse-proxy policy remain part of the host environment. Authenticated mobile access should use HTTPS.

## Package controls

- Windows MSI: the **DoseHearth Server** Windows service starts at boot. A per-user **DoseHearth Server** tray controller starts at sign-in and appears in the Windows notification area / **Show hidden icons**. It opens DoseHearth once the server answers (instead of showing a browser error during the first start), lists copyable phone addresses such as `http://192.168.1.20:8765` with Tailscale addresses marked, edit network settings with UAC, restart the service, and open logs.
- Linux DEB/RPM: run `dosehearth status`, `dosehearth logs`, `dosehearth open`, or use `dosehearth network ...` for host networking; host-level configuration changes require `sudo`.
- macOS PKG: a launch daemon starts at boot; run `dosehearth status`, `dosehearth logs`, `dosehearth open`, or use `dosehearth network ...`; host-level configuration changes require administrator privileges.
- Portable archives: run the included launcher from an unprivileged account. The Windows service tray controller is intentionally not included in portable archives.

## Safety status

DoseHearth is administrative software. It does not provide medical advice. Until the project declares a production-ready release, use synthetic data only and do not rely on it for medication decisions.
