# DoseHearth native server package

This package includes the DoseHearth server runtime and local web administration interface. Docker is not required.

DoseHearth listens on `http://127.0.0.1:8765` by default. Keep it on the local machine until HTTPS or a household VPN has been configured. Server data is retained when the application is uninstalled so that an accidental uninstall does not erase household records.

## Package controls

- Windows MSI: use the **DoseHearth Server** Windows service and the tray controller.
- Linux DEB/RPM: run `dosehearth status`, `dosehearth logs`, or `dosehearth open`.
- macOS PKG: use the DoseHearth tray controller or run `dosehearth status`.
- Portable archives: run the included launcher from an unprivileged account.

## Safety status

DoseHearth is administrative software. It does not provide medical advice. Until the project declares a production-ready release, use synthetic data only and do not rely on it for medication decisions.
