from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

import dosehearth.runtime_state as runtime_state
from dosehearth.native import initialize_layout, main, serve
from dosehearth.network import (
    PHONE_ACCESS_DEFAULT_MARKER,
    NetworkConfig,
    NetworkConfigurationError,
    apply_phone_access_default,
    load_network_config,
    publish_admin_url,
    save_network_config,
)


def test_network_defaults_are_loopback_only() -> None:
    config = NetworkConfig()
    assert config.listen_mode == "local"
    assert config.bind_host == "127.0.0.1"
    assert config.port == 8765
    assert config.browser_url == "http://127.0.0.1:8765"


def test_all_interfaces_is_vendor_neutral() -> None:
    config = NetworkConfig(
        listen_mode="all",
        advertised_url="https://dosehearth.private.example",
    )
    assert config.bind_host == "0.0.0.0"
    assert config.browser_url == "https://dosehearth.private.example"


@pytest.mark.parametrize(
    "target",
    [
        "192.168.50.20",
        "10.7.0.4",
        "100.64.1.2",
        "fd7a:115c:a1e0::10",
        "dosehearth.home.arpa",
        "dosehearth.vpn.internal",
    ],
)
def test_specific_bind_accepts_ip_or_hostname(target: str) -> None:
    config = NetworkConfig(listen_mode="address", listen_address=target)
    assert config.bind_host == target


@pytest.mark.parametrize(
    "target",
    ["", "-bad.example", "bad-.example", "bad name", "https://example.com"],
)
def test_specific_bind_rejects_invalid_host_targets(target: str) -> None:
    with pytest.raises(ValidationError):
        NetworkConfig(listen_mode="address", listen_address=target)


def test_advertised_url_is_separate_from_bind_target() -> None:
    config = NetworkConfig(
        listen_mode="address",
        listen_address="10.20.30.40",
        advertised_url="https://meds.example.internal:9443/",
    )
    assert config.bind_host == "10.20.30.40"
    assert config.advertised_url == "https://meds.example.internal:9443"


@pytest.mark.parametrize(
    "url",
    [
        "meds.example.internal",
        "ftp://meds.example.internal",
        "https://user:secret@meds.example.internal",
        "https://meds.example.internal/path",
        "https://meds.example.internal/?token=secret",
    ],
)
def test_invalid_advertised_urls_fail_closed(url: str) -> None:
    with pytest.raises(ValidationError):
        NetworkConfig(advertised_url=url)


def test_tls_certificate_and_key_are_atomic_pair() -> None:
    with pytest.raises(ValidationError):
        NetworkConfig(tls_certificate="server.crt")
    with pytest.raises(ValidationError):
        NetworkConfig(tls_private_key="server.key")


def test_network_configuration_round_trips_atomically(tmp_path: Path) -> None:
    config = NetworkConfig(
        listen_mode="address",
        listen_address="dosehearth.home.arpa",
        port=9443,
        advertised_url="https://dosehearth.home.arpa:9443",
    )
    path = save_network_config(tmp_path, config)
    assert path == tmp_path / "network.json"
    assert load_network_config(tmp_path) == config
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["listen_mode"] == "address"
    assert payload["advertised_url"] == "https://dosehearth.home.arpa:9443"


def test_load_network_config_wraps_permission_errors(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "network.json"
    original_exists = Path.exists

    def denied_exists(candidate: Path) -> bool:
        if candidate == path:
            raise PermissionError("permission denied by test")
        return original_exists(candidate)

    monkeypatch.setattr(Path, "exists", denied_exists)
    with pytest.raises(NetworkConfigurationError, match="permission denied by test"):
        load_network_config(tmp_path)


def test_network_cli_persists_generic_configuration(tmp_path: Path, capsys) -> None:
    result = main(
        [
            "network",
            "set",
            "--data-dir",
            str(tmp_path),
            "--listen-mode",
            "all",
            "--port",
            "8765",
            "--advertised-url",
            "https://dosehearth.private.example",
        ]
    )
    assert result == 0
    written = json.loads(capsys.readouterr().out)
    assert written["restart_required"] is True
    assert written["config"]["listen_mode"] == "all"
    assert load_network_config(tmp_path).advertised_url == "https://dosehearth.private.example"


def test_network_set_preserves_omitted_port_url_and_tls(tmp_path: Path, capsys) -> None:
    save_network_config(
        tmp_path,
        NetworkConfig(
            listen_mode="all",
            port=9443,
            advertised_url="https://dosehearth.home.example",
            tls_certificate="/etc/dosehearth/server.crt",
            tls_private_key="/etc/dosehearth/server.key",
        ),
    )

    assert (
        main(
            [
                "network",
                "set",
                "--data-dir",
                str(tmp_path),
                "--listen-mode",
                "local",
            ]
        )
        == 0
    )
    capsys.readouterr()
    stored = load_network_config(tmp_path)
    assert stored.listen_mode == "local"
    assert stored.listen_address is None
    assert stored.port == 9443
    assert stored.advertised_url == "https://dosehearth.home.example"
    assert stored.tls_certificate == "/etc/dosehearth/server.crt"
    assert stored.tls_private_key == "/etc/dosehearth/server.key"


def test_network_set_requires_explicit_flags_to_clear_url_and_tls(
    tmp_path: Path, capsys
) -> None:
    save_network_config(
        tmp_path,
        NetworkConfig(
            listen_mode="all",
            port=9443,
            advertised_url="https://dosehearth.home.example",
            tls_certificate="/etc/dosehearth/server.crt",
            tls_private_key="/etc/dosehearth/server.key",
        ),
    )

    assert (
        main(
            [
                "network",
                "set",
                "--data-dir",
                str(tmp_path),
                "--listen-mode",
                "all",
                "--clear-advertised-url",
                "--clear-tls",
            ]
        )
        == 0
    )
    capsys.readouterr()
    stored = load_network_config(tmp_path)
    assert stored.port == 9443
    assert stored.advertised_url is None
    assert stored.tls_certificate is None
    assert stored.tls_private_key is None


@pytest.mark.parametrize("listen_mode", ["local", "all"])
def test_network_set_rejects_listen_address_outside_address_mode(
    tmp_path: Path, listen_mode: str
) -> None:
    with pytest.raises(
        SystemExit, match="--listen-address can only be used with --listen-mode address"
    ):
        main(
            [
                "network",
                "set",
                "--data-dir",
                str(tmp_path),
                "--listen-mode",
                listen_mode,
                "--listen-address",
                "10.0.0.4",
            ]
        )


def test_network_set_clears_stale_address_when_switching_modes(
    tmp_path: Path, capsys
) -> None:
    save_network_config(
        tmp_path,
        NetworkConfig(listen_mode="address", listen_address="10.0.0.4"),
    )
    assert (
        main(
            [
                "network",
                "set",
                "--data-dir",
                str(tmp_path),
                "--listen-mode",
                "all",
            ]
        )
        == 0
    )
    capsys.readouterr()
    stored = load_network_config(tmp_path)
    assert stored.listen_mode == "all"
    assert stored.listen_address is None


def test_network_set_rejects_partial_tls_replacement(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="certificate and private key must be supplied together"):
        main(
            [
                "network",
                "set",
                "--data-dir",
                str(tmp_path),
                "--listen-mode",
                "local",
                "--tls-certificate",
                "/tmp/server.crt",
            ]
        )


def test_network_set_validation_is_reported_without_pydantic_traceback(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(
            [
                "network",
                "set",
                "--data-dir",
                str(tmp_path),
                "--listen-mode",
                "address",
            ]
        )
    message = str(exc_info.value)
    assert message.startswith("invalid network configuration:")
    assert "listen_address is required when listen_mode is address" in message


def test_network_url_command_prints_advertised_url(tmp_path: Path, capsys) -> None:
    save_network_config(
        tmp_path,
        NetworkConfig(
            listen_mode="all",
            advertised_url="https://dosehearth.vpn.internal",
        ),
    )
    assert main(["network", "url", "--data-dir", str(tmp_path)]) == 0
    assert capsys.readouterr().out.strip() == "https://dosehearth.vpn.internal"


def test_admin_url_marker_is_public_and_contains_only_client_endpoint(
    tmp_path: Path, monkeypatch
) -> None:
    marker = tmp_path / "run" / "admin-url"
    monkeypatch.setenv("DOSEHEARTH_ADMIN_URL_FILE", str(marker))
    config = NetworkConfig(
        listen_mode="all",
        advertised_url="https://dosehearth.private.example",
        tls_certificate="/secret/server.crt",
        tls_private_key="/secret/server.key",
    )
    publish_admin_url(tmp_path, config)
    assert marker.read_text(encoding="utf-8") == "https://dosehearth.private.example\n"
    if os.name != "nt":
        assert marker.stat().st_mode & 0o777 == 0o644


def test_admin_url_marker_uses_effective_runtime_endpoint(tmp_path: Path, monkeypatch) -> None:
    marker = tmp_path / "run" / "admin-url"
    monkeypatch.setenv("DOSEHEARTH_ADMIN_URL_FILE", str(marker))
    publish_admin_url(
        tmp_path,
        NetworkConfig(),
        host="127.0.0.2",
        port=9000,
        tls_enabled=True,
    )
    assert marker.read_text(encoding="utf-8") == "https://127.0.0.2:9000\n"


def test_network_save_preserves_existing_posix_owner(tmp_path: Path) -> None:
    config = NetworkConfig()
    path = save_network_config(tmp_path, config)
    before = path.stat()
    save_network_config(tmp_path, NetworkConfig(listen_mode="all"))
    after = path.stat()
    assert (after.st_uid, after.st_gid) == (before.st_uid, before.st_gid)


def test_serve_exposes_effective_runtime_endpoint_only_while_running(
    tmp_path: Path, monkeypatch
) -> None:
    import uvicorn

    observed: dict[str, object] = {}
    certificate = tmp_path / "server.crt"
    private_key = tmp_path / "server.key"
    certificate.write_text("certificate", encoding="utf-8")
    private_key.write_text("key", encoding="utf-8")

    def fake_run(*args, **kwargs) -> None:
        observed["endpoint"] = runtime_state.current_runtime_endpoint()
        observed["tls_enabled"] = runtime_state.current_runtime_tls_enabled()

    monkeypatch.setattr(uvicorn, "run", fake_run)
    monkeypatch.setenv("DOSEHEARTH_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DOSEHEARTH_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("DOSEHEARTH_TLS_CERTIFICATE", str(certificate))
    monkeypatch.setenv("DOSEHEARTH_TLS_PRIVATE_KEY", str(private_key))

    serve(tmp_path, host_override="0.0.0.0", port_override=9444)

    assert observed["endpoint"] == ("0.0.0.0", 9444)
    assert observed["tls_enabled"] is True
    assert runtime_state.current_runtime_endpoint() is None
    assert runtime_state.current_runtime_tls_enabled() is None


def test_launcher_network_url_never_falls_back_to_protected_config(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    launcher = repo_root / "packaging" / "native" / "dosehearth"
    command = [str(launcher)]
    if os.name == "nt":
        git = shutil.which("git")
        bash = Path(git).parents[1] / "bin/bash.exe" if git else None
        if not bash or not bash.is_file():
            pytest.skip("the native launcher test needs Git Bash on Windows")
        script = tmp_path / "dosehearth"
        script.write_text(launcher.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
        command = [str(bash), script.as_posix()]
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    fake_server = runtime_dir / "dosehearth-server"
    fake_server.write_text(
        "#!/bin/sh\necho unexpected-runtime-call >&2\nexit 99\n",
        encoding="utf-8",
        newline="\n",
    )
    fake_server.chmod(0o755)

    env = os.environ.copy()
    env.pop("DOSEHEARTH_ADMIN_URL", None)
    env["DOSEHEARTH_RUNTIME_DIR"] = runtime_dir.as_posix()
    env["DOSEHEARTH_DATA_DIR"] = (tmp_path / "protected-data").as_posix()
    env["DOSEHEARTH_ADMIN_URL_FILE"] = (tmp_path / "missing-admin-url").as_posix()
    result = subprocess.run(
        [*command, "network", "url"],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )

    assert result.returncode == 1
    assert "preferred URL is not available yet" in result.stderr
    assert "unexpected-runtime-call" not in result.stderr


def test_phone_access_default_opens_fresh_install(tmp_path: Path) -> None:
    assert apply_phone_access_default(tmp_path) is True
    assert load_network_config(tmp_path).listen_mode == "all"
    assert (tmp_path / PHONE_ACCESS_DEFAULT_MARKER).is_file()


def test_phone_access_default_upgrades_untouched_loopback_default(tmp_path: Path) -> None:
    save_network_config(tmp_path, NetworkConfig())
    assert apply_phone_access_default(tmp_path) is True
    config = load_network_config(tmp_path)
    assert config.listen_mode == "all"
    assert config.port == 8765


def test_phone_access_default_keeps_customized_configuration(tmp_path: Path) -> None:
    save_network_config(tmp_path, NetworkConfig(listen_mode="local", port=9000))
    assert apply_phone_access_default(tmp_path) is False
    assert load_network_config(tmp_path).listen_mode == "local"


def test_phone_access_default_runs_only_once(tmp_path: Path) -> None:
    apply_phone_access_default(tmp_path)
    # The household deliberately returns to loopback-only afterwards.
    save_network_config(tmp_path, NetworkConfig())
    assert apply_phone_access_default(tmp_path) is False
    assert load_network_config(tmp_path).listen_mode == "local"


def test_native_layout_applies_phone_access_default_when_enabled(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("DOSEHEARTH_PHONE_ACCESS_DEFAULT", "true")
    initialize_layout(tmp_path)
    assert load_network_config(tmp_path).listen_mode == "all"


def test_native_layout_keeps_loopback_when_phone_access_default_disabled(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("DOSEHEARTH_PHONE_ACCESS_DEFAULT", "false")
    initialize_layout(tmp_path)
    assert load_network_config(tmp_path).listen_mode == "local"
