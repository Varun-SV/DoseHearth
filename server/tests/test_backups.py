from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from dosehearth import api, db
from dosehearth.backup import (
    MAGIC,
    BackupArtifact,
    BackupError,
    restore_sqlite_backup,
    verify_backup,
)
from dosehearth.document_store import read_document
from dosehearth.secrets import encrypt_secret

PASSPHRASE = "test-recovery-passphrase-keep-safe"


def _configure_and_run(
    client: TestClient,
    headers: dict[str, str],
    directory: Path,
) -> tuple[dict, Path]:
    configured = client.post(
        "/api/v1/backups/settings",
        headers=headers,
        json={
            "enabled": True,
            "interval_hours": 12,
            "retention_count": 3,
            "local_directory": str(directory),
            "encryption_passphrase": PASSPHRASE,
        },
    )
    assert configured.status_code == 200, configured.text
    assert configured.json()["passphrase_configured"] is True
    run = client.post("/api/v1/backups/run", headers=headers)
    assert run.status_code == 201, run.text
    assert run.json()["status"] == "succeeded", run.text
    path = directory / run.json()["backup_name"]
    assert path.is_file()
    return run.json(), path


def test_backup_settings_secrets_are_encrypted_and_run_is_restore_verified(
    client: TestClient,
    manager: dict[str, str],
    monkeypatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("DOSEHEARTH_DOCUMENT_DIR", str(tmp_path / "documents"))
    run, path = _configure_and_run(client, manager, tmp_path / "backups")
    assert run["restore_verified_at"] is not None
    assert run["sha256"]
    assert path.read_bytes().startswith(MAGIC)
    assert PASSPHRASE.encode() not in path.read_bytes()

    with db.session_scope() as session:
        stored = session.execute(
            text("SELECT encryption_passphrase FROM backup_settings")
        ).scalar_one()
    assert stored.startswith("dh1:")
    assert PASSPHRASE not in stored

    downloaded = client.get(
        f"/api/v1/backups/runs/{run['id']}/download", headers=manager
    )
    assert downloaded.status_code == 200, downloaded.text
    assert downloaded.content == path.read_bytes()
    assert downloaded.headers["X-Content-SHA256"] == run["sha256"]


def test_verified_backup_restores_database_documents_and_master_key_atomically(
    client: TestClient,
    household: dict,
    monkeypatch,
    tmp_path: Path,
) -> None:
    source_documents = tmp_path / "source-documents"
    monkeypatch.setenv("DOSEHEARTH_DOCUMENT_DIR", str(source_documents))
    clear = b"immutable prescription bytes"
    uploaded = client.post(
        "/api/v1/documents",
        params={
            "profile_id": household["profile"]["id"],
            "document_type": "prescription",
        },
        headers={
            **household["headers"],
            "Content-Type": "text/plain",
            "X-DoseHearth-Filename": "source.txt",
        },
        content=clear,
    )
    assert uploaded.status_code == 201, uploaded.text
    _, backup_path = _configure_and_run(
        client, household["headers"], tmp_path / "backups"
    )

    target_database = tmp_path / "restored" / "dosehearth.sqlite3"
    target_database.parent.mkdir()
    with sqlite3.connect(target_database) as old:
        old.execute("CREATE TABLE previous_installation (value TEXT)")
        old.execute("INSERT INTO previous_installation VALUES ('recover me')")
    target_documents = tmp_path / "restored" / "documents"
    target_documents.mkdir()
    (target_documents / "stale.dhdoc").write_bytes(b"stale")
    target_key = tmp_path / "restored" / "master.key"
    target_key.write_text("old-key\n", encoding="ascii")

    recovery = restore_sqlite_backup(
        backup_path,
        PASSPHRASE,
        target_database=target_database,
        target_documents=target_documents,
        target_master_key=target_key,
    )
    assert recovery.is_file()
    with sqlite3.connect(recovery) as previous:
        assert previous.execute("SELECT value FROM previous_installation").fetchone() == (
            "recover me",
        )
    with sqlite3.connect(target_database) as restored:
        assert restored.execute("SELECT count(*) FROM households").fetchone() == (1,)
        row = restored.execute(
            "SELECT id, household_id, sha256, storage_key FROM documents"
        ).fetchone()
    assert row is not None
    assert not (target_documents / "stale.dhdoc").exists()

    monkeypatch.setenv("DOSEHEARTH_DOCUMENT_DIR", str(target_documents))
    recovered = read_document(
        UUID(row[1]),
        UUID(row[0]),
        digest=row[2],
        relative_key=row[3],
    )
    assert recovered == clear
    assert target_key.read_text(encoding="ascii").strip()


def test_tampering_or_wrong_passphrase_fails_authentication(
    client: TestClient,
    manager: dict[str, str],
    monkeypatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("DOSEHEARTH_DOCUMENT_DIR", str(tmp_path / "documents"))
    _, backup_path = _configure_and_run(client, manager, tmp_path / "backups")

    with pytest.raises(BackupError) as wrong:
        verify_backup(backup_path, "different-passphrase-long-enough", db.get_engine())
    assert wrong.value.code == "authentication_failed"

    damaged = tmp_path / "damaged.dhbackup"
    payload = bytearray(backup_path.read_bytes())
    payload[-1] ^= 0x01
    damaged.write_bytes(payload)
    with pytest.raises(BackupError) as tampered:
        verify_backup(damaged, PASSPHRASE, db.get_engine())
    assert tampered.value.code == "authentication_failed"


def test_failed_backup_is_persisted_in_the_attention_inbox(
    client: TestClient,
    manager: dict[str, str],
    tmp_path: Path,
) -> None:
    impossible_directory = tmp_path / "not-a-directory"
    impossible_directory.write_text("occupied", encoding="utf-8")
    configured = client.post(
        "/api/v1/backups/settings",
        headers=manager,
        json={
            "local_directory": str(impossible_directory),
            "encryption_passphrase": PASSPHRASE,
        },
    )
    assert configured.status_code == 200, configured.text

    run = client.post("/api/v1/backups/run", headers=manager)
    assert run.status_code == 201, run.text
    assert run.json()["status"] == "failed"
    assert run.json()["error_code"] == "unexpected_error"

    alerts = client.get("/api/v1/backups/alerts", headers=manager)
    assert alerts.status_code == 200, alerts.text
    assert len(alerts.json()) == 1
    assert alerts.json()[0]["category"] == "backup_failed"
    acknowledged = client.post(
        f"/api/v1/backups/alerts/{alerts.json()[0]['id']}/acknowledge",
        headers=manager,
    )
    assert acknowledged.status_code == 200, acknowledged.text
    assert acknowledged.json()["status"] == "acknowledged"


def test_pre_upgrade_backup_reuses_the_encrypted_configured_passphrase(
    monkeypatch,
    tmp_path: Path,
) -> None:
    migration_engine = create_engine(
        f"sqlite+pysqlite:///{tmp_path / 'old.sqlite3'}",
        future=True,
    )
    with migration_engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE backup_settings "
                "(encryption_passphrase VARCHAR(4096))"
            )
        )
        connection.execute(
            text(
                "INSERT INTO backup_settings (encryption_passphrase) "
                "VALUES (:passphrase)"
            ),
            {"passphrase": encrypt_secret(PASSPHRASE)},
        )

    captured: dict[str, object] = {}

    def create_backup(engine, target: Path, passphrase: str) -> BackupArtifact:
        captured.update(engine=engine, target=target, passphrase=passphrase)
        return BackupArtifact(
            path=target,
            sha256="0" * 64,
            size_bytes=1,
            schema_revision="old-revision",
            restore_verified_at=datetime.now(UTC),
        )

    runtime_engine = object()
    monkeypatch.delenv("DOSEHEARTH_BACKUP_PASSPHRASE", raising=False)
    monkeypatch.setenv("DOSEHEARTH_DEPLOYMENT_MODE", "single_household")
    monkeypatch.setenv("DOSEHEARTH_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(api, "get_migration_engine", lambda: migration_engine)
    monkeypatch.setattr(api, "get_engine", lambda: runtime_engine)
    monkeypatch.setattr(api, "current_revision", lambda _engine: "old-revision")
    monkeypatch.setattr(api, "head_revision", lambda: "new-revision")
    monkeypatch.setattr(api, "create_verified_backup", create_backup)

    api._verified_pre_upgrade_backup()

    assert captured["engine"] is runtime_engine
    assert captured["passphrase"] == PASSPHRASE
    assert Path(captured["target"]).parent == tmp_path / "state/backups/pre-upgrade"
