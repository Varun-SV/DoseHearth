from __future__ import annotations

import json
import os
from pathlib import Path

import dosehearth.native as native
from dosehearth.native import doctor, parse_args, serve
from dosehearth.network import NetworkConfig, save_network_config


def test_doctor_initializes_private_runtime_layout(tmp_path: Path) -> None:
    result = doctor(tmp_path)
    assert result["status"] == "ok"
    assert (tmp_path / "backups").is_dir()
    assert (tmp_path / "documents").is_dir()
    assert (tmp_path / "network.json").is_file()
    marker = json.loads((tmp_path / "runtime.json").read_text(encoding="utf-8"))
    assert marker["medical_capability"] == "administrative_only"
    # The Windows package enables LAN connections on first run.
    assert result["network"]["listen_mode"] == ("all" if os.name == "nt" else "local")
    assert result["network"]["effective_host"] == ("0.0.0.0" if os.name == "nt" else "127.0.0.1")


def test_native_cli_defers_network_defaults_to_stored_configuration() -> None:
    args = parse_args([])
    assert args.command == "serve"
    assert args.host is None
    assert args.port is None


def test_serve_uses_stored_network_configuration(tmp_path: Path, monkeypatch) -> None:
    save_network_config(tmp_path, NetworkConfig(listen_mode="all", port=9123))
    recorded: dict[str, object] = {}

    def fake_run(app: str, **kwargs: object) -> None:
        recorded["app"] = app
        recorded.update(kwargs)

    monkeypatch.delenv("DOSEHEARTH_HOST", raising=False)
    monkeypatch.delenv("DOSEHEARTH_PORT", raising=False)
    monkeypatch.setattr("uvicorn.run", fake_run)
    serve(tmp_path)

    assert recorded["app"] == "dosehearth.api:app"
    assert recorded["host"] == "0.0.0.0"
    assert recorded["port"] == 9123


def test_explicit_environment_overrides_stored_network_configuration(
    tmp_path: Path, monkeypatch
) -> None:
    save_network_config(tmp_path, NetworkConfig(listen_mode="all", port=9123))
    marker = tmp_path / "public-admin-url"
    recorded: dict[str, object] = {}

    def fake_run(app: str, **kwargs: object) -> None:
        recorded.update(kwargs)

    monkeypatch.setenv("DOSEHEARTH_HOST", "127.0.0.2")
    monkeypatch.setenv("DOSEHEARTH_PORT", "9876")
    monkeypatch.setenv("DOSEHEARTH_ADMIN_URL_FILE", str(marker))
    monkeypatch.setattr("uvicorn.run", fake_run)
    serve(tmp_path)

    assert recorded["host"] == "127.0.0.2"
    assert recorded["port"] == 9876
    assert marker.read_text(encoding="utf-8") == "http://127.0.0.2:9876\n"


def test_serve_points_the_database_at_the_installed_data_directory(
    tmp_path: Path, monkeypatch
) -> None:
    """Native packages must keep the SQLite database in the retained data directory."""

    monkeypatch.delenv("DOSEHEARTH_STATE_DIR", raising=False)
    monkeypatch.delenv("DOSEHEARTH_HOST", raising=False)
    monkeypatch.delenv("DOSEHEARTH_PORT", raising=False)
    recorded: dict[str, object] = {}

    def fake_run(app: str, **kwargs: object) -> None:
        recorded["app"] = app

    monkeypatch.setattr("uvicorn.run", fake_run)
    serve(tmp_path)

    assert recorded["app"] == "dosehearth.api:app"
    assert os.environ["DOSEHEARTH_STATE_DIR"] == str(tmp_path)


def test_native_restore_can_use_local_pre_upgrade_recovery_key(
    tmp_path: Path, monkeypatch
) -> None:
    backup_file = tmp_path / "backups" / "pre-upgrade" / "before-upgrade.dhbackup"
    args = parse_args(
        [
            "restore",
            str(backup_file),
            "--data-dir",
            str(tmp_path),
            "--use-native-pre-upgrade-key",
            "--confirm-replace",
            "RESTORE",
        ]
    )
    captured: dict[str, object] = {}
    derived = "dh-native-upgrade-v1-test-recovery-material"

    def fake_restore(
        source: Path,
        passphrase: str,
        *,
        target_database: Path,
        target_documents: Path,
        target_master_key: Path,
    ) -> Path:
        captured.update(
            source=source,
            passphrase=passphrase,
            target_database=target_database,
            target_documents=target_documents,
            target_master_key=target_master_key,
        )
        return tmp_path / "dosehearth.pre-restore.sqlite3"

    monkeypatch.setattr(native, "native_pre_upgrade_passphrase", lambda: derived)
    monkeypatch.setattr("dosehearth.backup.restore_sqlite_backup", fake_restore)

    result = native._restore(args)

    assert captured["source"] == backup_file
    assert captured["passphrase"] == derived
    assert captured["target_database"] == tmp_path / "dosehearth.sqlite3"
    assert captured["target_documents"] == tmp_path / "documents"
    assert captured["target_master_key"] == tmp_path / "master.key"
    assert result["status"] == "restored"

