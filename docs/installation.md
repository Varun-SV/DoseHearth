# Installation

## Supported setup artifacts

The `Server setup packages` workflow creates the following unsigned pre-alpha artifacts:

!!! warning "Current artifacts are Docker-backed"
    The MSI, DEB, RPM, and PKG files currently wrap the development Compose payload and therefore still require Docker. The accepted release architecture replaces these with a self-contained operating-system service; Docker remains an optional installation route.

| Operating system | Portable bundle | Native package | Runtime prerequisite |
| --- | --- | --- | --- |
| Windows x64 | ZIP | MSI | Docker Desktop with Compose v2 |
| Linux x64 | TAR.GZ | DEB and RPM | Docker Engine with Compose v2 |
| Linux ARM64 | TAR.GZ | DEB and RPM | Docker Engine with Compose v2 |
| macOS Intel | TAR.GZ | PKG | Docker Desktop with Compose v2 |
| macOS Apple silicon | TAR.GZ | PKG | Docker Desktop with Compose v2 |

Packages contain checksummed deployment source, Compose configuration, the PostgreSQL schema, Caddy configuration, and platform management scripts. They do not contain real data, credentials, model weights, Docker itself, or a medical-device claim.

## Portable bundle

=== "Linux or macOS"

    ```bash
    tar -xzf dosehearth-setup-<version>-<platform>.tar.gz
    cd dosehearth-setup-<version>-<platform>
    ./dosehearth setup
    ```

=== "Windows PowerShell"

    ```powershell
    Expand-Archive .\dosehearth-setup-<version>-windows-x86_64.zip
    Set-Location .\dosehearth-setup-<version>-windows-x86_64
    .\dosehearth.ps1 setup
    ```

The setup command checks Docker and Compose, creates `.env` from the template, generates a random PostgreSQL password, validates the Compose model, and starts the stack. Review `.env` before exposing the server outside the host.

## OS package wrapper

=== "Windows MSI"

    Install the MSI, then run an elevated PowerShell terminal:

    ```powershell
    & "$env:ProgramFiles\DoseHearth\dosehearth.ps1" setup
    ```

=== "Debian or Ubuntu"

    ```bash
    sudo dpkg -i dosehearth-server_<version>_amd64.deb
    sudo DOSEHEARTH_HOME=/var/lib/dosehearth dosehearth setup
    ```

=== "Fedora, RHEL, or compatible"

    ```bash
    sudo rpm -i dosehearth-server-<version>.x86_64.rpm
    sudo DOSEHEARTH_HOME=/var/lib/dosehearth dosehearth setup
    ```

=== "macOS"

    ```bash
    sudo installer -pkg DoseHearth-Server-<version>.pkg -target /
    dosehearth setup
    ```

## Management commands

The POSIX `dosehearth` command and Windows `dosehearth.ps1` expose the same administrative verbs:

| Command | Behavior |
| --- | --- |
| `doctor` | Verify the payload, Docker, Compose, configuration, and deployment directory |
| `setup` | Prepare configuration and start the development stack |
| `start` | Start the existing deployment |
| `stop` | Stop containers without deleting volumes |
| `restart` | Restart the deployment |
| `status` | Show container state |
| `logs` | Follow service logs |
| `update` | Rebuild images from the installed payload and restart |

No command deletes volumes or backups. Uninstallation deliberately leaves household data in place until the operator removes it explicitly.

## Internet exposure

Prefer a household VPN during pre-alpha testing. If using direct HTTPS, set `DOSEHEARTH_HOST` to a real hostname, configure DNS, restrict firewall exposure, and verify Caddy obtains a valid certificate. Never expose the current foundation to production health data.

## Signing status

Generated MSI, DEB, RPM, PKG, ZIP, and TAR.GZ artifacts are unsigned development outputs. Windows signing, Apple Developer ID signing and notarization, Linux repository signing, SBOMs, provenance attestations, and verified upgrade/rollback are release gates—not decorative checkboxes.
