# DoseHearth native server package

This package includes the DoseHearth server runtime and local web administration interface. Docker is not required. The server stores a single household's records in an embedded SQLite database and creates it on first start, so there is no separate database to install.

DoseHearth listens on `http://127.0.0.1:8765` by default. Keep it on the local machine until HTTPS or a household VPN has been configured. Server data is retained when the application is uninstalled so that an accidental uninstall does not erase household records.

## Package controls

- Windows MSI: the **DoseHearth Server** Windows service starts at boot; run `Start-DoseHearth.ps1` to open the interface.
- Linux DEB/RPM: run `dosehearth status`, `dosehearth logs`, or `dosehearth open`.
- macOS PKG: a launch daemon starts at boot; run `dosehearth status`, `dosehearth logs`, or `dosehearth open`.
- Portable archives: run the included launcher from an unprivileged account.

## Safety status

DoseHearth is administrative software. It does not provide medical advice. Until the project declares a production-ready release, use synthetic data only and do not rely on it for medication decisions.
