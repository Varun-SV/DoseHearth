from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text

from dosehearth import api, db
from dosehearth import migrate as migrate_module
from dosehearth.backup import (
    MAGIC,
    BackupArtifact,
    BackupError,
    _validate_backup_destination,
    create_verified_backup,
    opened_backup,
    restore_sqlite_backup,
    verify_backup,
)
from dosehearth.backup_service import run_backup
from dosehearth.document_store import read_document
from dosehearth.models import BackupSettings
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

    downloaded = client.get(f"/api/v1/backups/runs/{run['id']}/download", headers=manager)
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
    _, backup_path = _configure_and_run(client, household["headers"], tmp_path / "backups")

    target_database = tmp_path / "restored" / "dosehearth.sqlite3"
    target_database.parent.mkdir()
    with sqlite3.connect(target_database) as old:
        old.execute("CREATE TABLE previous_installation (value TEXT)")
        old.execute("INSERT INTO previous_installation VALUES ('recover me')")
    # sqlite3's connection context manager commits/rolls back but does not
    # close the handle. The restore intentionally renames this file, which
    # Windows correctly refuses while that still-live connection owns it.
    old.close()
    old_sidecars = {
        suffix: Path(f"{target_database}{suffix}")
        for suffix in ("-wal", "-shm", "-journal")
    }
    for suffix, path in old_sidecars.items():
        path.write_bytes(f"old {suffix}".encode())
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
    for suffix, old_sidecar in old_sidecars.items():
        recovery_sidecar = Path(f"{recovery}{suffix}")
        assert not old_sidecar.exists()
        assert recovery_sidecar.read_bytes() == f"old {suffix}".encode()
        # The sentinels model stale files rather than valid SQLite sidecars;
        # remove them before opening the preserved main database below.
        recovery_sidecar.unlink()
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


def test_archived_documents_are_selected_from_the_database_snapshot(
    client: TestClient,
    household: dict,
    monkeypatch,
    tmp_path: Path,
) -> None:
    """A document upload that writes its file but has not (yet) committed a
    matching database row must not be archived just because the file
    happens to exist when the document directory is scanned -- the
    archive's file set must reflect exactly what the embedded database
    snapshot captured, or the backup's own database and file set disagree
    with each other."""

    source_documents = tmp_path / "source-documents"
    monkeypatch.setenv("DOSEHEARTH_DOCUMENT_DIR", str(source_documents))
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
        content=b"a real, committed document",
    )
    assert uploaded.status_code == 201, uploaded.text

    # A file on disk with no corresponding "documents" row -- standing in
    # for an upload whose file write finished but whose row had not yet
    # committed when the backup's database snapshot was taken.
    stray = source_documents / "11111111-1111-1111-1111-111111111111" / "stray.dhdoc"
    stray.parent.mkdir(parents=True, exist_ok=True)
    stray.write_bytes(b"not really a document, no db row")

    _, backup_path = _configure_and_run(client, household["headers"], tmp_path / "backups")

    with opened_backup(backup_path, PASSPHRASE) as (_root, manifest):
        archived_document_paths = {
            entry["path"] for entry in manifest["files"] if entry["path"].startswith("documents/")
        }
    assert len(archived_document_paths) == 1
    assert not any("stray" in path for path in archived_document_paths)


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


def test_local_retention_still_applies_when_remote_delivery_fails(
    client: TestClient,
    manager: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A backup whose local archive is verified but whose remote (WebDAV/S3)
    upload fails must still have retention applied locally, or every failed
    scheduled retry leaves another undeleted archive on the server volume."""

    directory = tmp_path / "backups"
    configured = client.post(
        "/api/v1/backups/settings",
        headers=manager,
        json={
            "enabled": True,
            "interval_hours": 12,
            "retention_count": 1,
            "local_directory": str(directory),
            "encryption_passphrase": PASSPHRASE,
            "webdav_enabled": True,
            "webdav_url": "https://webdav.example.test/dosehearth",
        },
    )
    assert configured.status_code == 200, configured.text

    def failing_upload(*args: object, **kwargs: object) -> None:
        raise BackupError("webdav_upload_failed", "could not reach the WebDAV destination")

    monkeypatch.setattr("dosehearth.backup_service.upload_webdav", failing_upload)

    first = client.post("/api/v1/backups/run", headers=manager)
    assert first.status_code == 201, first.text
    assert first.json()["status"] == "failed"

    second = client.post("/api/v1/backups/run", headers=manager)
    assert second.status_code == 201, second.text
    assert second.json()["status"] == "failed"

    remaining = sorted(directory.glob("DoseHearth-*.dhbackup"))
    assert len(remaining) == 1
    assert remaining[0].name == second.json()["backup_name"]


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
            text("CREATE TABLE backup_settings (encryption_passphrase VARCHAR(4096))")
        )
        connection.execute(
            text("INSERT INTO backup_settings (encryption_passphrase) VALUES (:passphrase)"),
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


def test_native_pre_upgrade_backup_uses_host_key_before_backup_settings_exist(
    monkeypatch,
    tmp_path: Path,
) -> None:
    migration_engine = create_engine(
        f"sqlite+pysqlite:///{tmp_path / 'pre-backup-settings.sqlite3'}",
        future=True,
    )
    with migration_engine.begin() as connection:
        connection.execute(text("CREATE TABLE existing_household_data (value TEXT)"))
        connection.execute(
            text("INSERT INTO existing_household_data VALUES ('keep me')")
        )

    captured: dict[str, object] = {}

    def create_backup(engine, target: Path, passphrase: str) -> BackupArtifact:
        captured.update(engine=engine, target=target, passphrase=passphrase)
        return BackupArtifact(
            path=target,
            sha256="1" * 64,
            size_bytes=1,
            schema_revision="old-revision",
            restore_verified_at=datetime.now(UTC),
        )

    runtime_engine = object()
    derived = "dh-native-upgrade-v1-test-recovery-material"
    monkeypatch.delenv("DOSEHEARTH_BACKUP_PASSPHRASE", raising=False)
    monkeypatch.setenv("DOSEHEARTH_DEPLOYMENT_MODE", "single_household")
    monkeypatch.setenv("DOSEHEARTH_NATIVE_RUNTIME", "true")
    monkeypatch.setenv("DOSEHEARTH_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(api, "get_migration_engine", lambda: migration_engine)
    monkeypatch.setattr(api, "get_engine", lambda: runtime_engine)
    monkeypatch.setattr(api, "current_revision", lambda _engine: "old-revision")
    monkeypatch.setattr(api, "head_revision", lambda: "new-revision")
    monkeypatch.setattr(api, "native_pre_upgrade_passphrase", lambda: derived)
    monkeypatch.setattr(api, "create_verified_backup", create_backup)

    api._verified_pre_upgrade_backup()

    assert captured["engine"] is runtime_engine
    assert captured["passphrase"] == derived
    assert Path(captured["target"]).parent == tmp_path / "state/backups/pre-upgrade"


def test_native_upgrade_from_pre_backup_schema_creates_verified_snapshot_and_migrates(
    monkeypatch,
    tmp_path: Path,
) -> None:
    database = tmp_path / "native-upgrade.sqlite3"
    url = f"sqlite+pysqlite:///{database}"
    # b93d4e5f6a70 is the migration that introduced backup_settings. A native
    # installation at its direct predecessor reproduces the 0.1.7 first-
    # upgrade boundary where no manager-configured recovery secret can exist.
    command.upgrade(migrate_module.alembic_config(url), "a82f51c7d300")
    engine = create_engine(url, future=True)
    state = tmp_path / "state"

    monkeypatch.delenv("DOSEHEARTH_BACKUP_PASSPHRASE", raising=False)
    monkeypatch.setenv("DOSEHEARTH_DEPLOYMENT_MODE", "single_household")
    monkeypatch.setenv("DOSEHEARTH_NATIVE_RUNTIME", "true")
    monkeypatch.setenv("DOSEHEARTH_STATE_DIR", str(state))
    monkeypatch.setenv(
        "DOSEHEARTH_MASTER_KEY",
        "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=",
    )
    monkeypatch.setattr(api, "get_migration_engine", lambda: engine)
    monkeypatch.setattr(api, "get_engine", lambda: engine)
    monkeypatch.setattr(api, "native_pre_upgrade_passphrase", lambda: PASSPHRASE)

    api._verified_pre_upgrade_backup()

    snapshots = list((state / "backups" / "pre-upgrade").glob("*.dhbackup"))
    assert len(snapshots) == 1
    verified_at = verify_backup(snapshots[0], PASSPHRASE, engine)
    assert verified_at is not None
    with opened_backup(snapshots[0], PASSPHRASE) as (_, manifest):
        assert manifest["schema_revision"] == "a82f51c7d300"

    migrate_module.ensure_current(engine)
    assert migrate_module.current_revision(engine) == migrate_module.head_revision()
    engine.dispose()


def test_non_native_upgrade_still_requires_an_explicit_recovery_passphrase(
    monkeypatch,
    tmp_path: Path,
) -> None:
    migration_engine = create_engine(
        f"sqlite+pysqlite:///{tmp_path / 'operator.sqlite3'}",
        future=True,
    )
    with migration_engine.begin() as connection:
        connection.execute(text("CREATE TABLE existing_household_data (value TEXT)"))

    monkeypatch.delenv("DOSEHEARTH_BACKUP_PASSPHRASE", raising=False)
    monkeypatch.delenv("DOSEHEARTH_NATIVE_RUNTIME", raising=False)
    monkeypatch.setenv("DOSEHEARTH_DEPLOYMENT_MODE", "single_household")
    monkeypatch.setattr(api, "get_migration_engine", lambda: migration_engine)
    monkeypatch.setattr(api, "current_revision", lambda _engine: "old-revision")
    monkeypatch.setattr(api, "head_revision", lambda: "new-revision")

    with pytest.raises(RuntimeError, match="DOSEHEARTH_BACKUP_PASSPHRASE"):
        api._verified_pre_upgrade_backup()


def test_pre_upgrade_backup_is_not_skipped_for_a_populated_unversioned_database(
    monkeypatch,
    tmp_path: Path,
) -> None:
    """current_revision() returning None means either a fresh database or a
    pre-Alembic install whose create_all() predates the alembic_version
    table -- both look identical from that one signal. Skipping the backup
    for both would silently migrate a populated legacy database without
    the promised verified recovery snapshot."""

    url = f"sqlite+pysqlite:///{tmp_path / 'legacy.sqlite3'}"
    command.upgrade(migrate_module.alembic_config(url), migrate_module.LEGACY_BASELINE_REVISION)
    migration_engine = create_engine(url, future=True)
    with migration_engine.begin() as connection:
        connection.execute(text("DROP TABLE alembic_version"))
        connection.execute(
            text(
                "INSERT INTO households "
                "(id, name, default_locale, default_timezone, push_relay_enabled, created_at) "
                "VALUES (:id, 'Existing household', 'en', 'UTC', 0, :created_at)"
            ),
            {"id": str(UUID(int=1)), "created_at": datetime.now(UTC).isoformat()},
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
    monkeypatch.setenv("DOSEHEARTH_BACKUP_PASSPHRASE", PASSPHRASE)
    monkeypatch.setattr(api, "get_migration_engine", lambda: migration_engine)
    monkeypatch.setattr(api, "get_engine", lambda: runtime_engine)
    monkeypatch.setattr(api, "create_verified_backup", create_backup)

    api._verified_pre_upgrade_backup()

    assert captured["engine"] is runtime_engine


def test_create_verified_backup_succeeds_for_a_legacy_pre_alembic_database(
    tmp_path: Path,
) -> None:
    """_verify_sqlite's restore check used to assume every restored database
    has an alembic_version table. A legacy pre-Alembic database genuinely
    has none, so verifying a real backup of exactly that database (not a
    mocked create_verified_backup, as the pre_upgrade_backup tests above
    use) must succeed rather than raise on the missing table."""

    url = f"sqlite+pysqlite:///{tmp_path / 'legacy.sqlite3'}"
    command.upgrade(migrate_module.alembic_config(url), migrate_module.LEGACY_BASELINE_REVISION)
    engine = create_engine(url, future=True)
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE alembic_version"))
        connection.execute(
            text(
                "INSERT INTO households "
                "(id, name, default_locale, default_timezone, push_relay_enabled, created_at) "
                "VALUES (:id, 'Existing household', 'en', 'UTC', 0, :created_at)"
            ),
            {"id": str(UUID(int=1)), "created_at": datetime.now(UTC).isoformat()},
        )

    artifact = create_verified_backup(engine, tmp_path / "legacy.dhbackup", PASSPHRASE)

    assert artifact.schema_revision is None
    assert artifact.restore_verified_at is not None


def test_pre_upgrade_backup_is_skipped_for_a_genuinely_empty_database(
    monkeypatch,
    tmp_path: Path,
) -> None:
    url = f"sqlite+pysqlite:///{tmp_path / 'empty.sqlite3'}"
    migration_engine = create_engine(url, future=True)

    def fail_if_called(*args: object, **kwargs: object) -> BackupArtifact:
        raise AssertionError("a genuinely empty database should not be backed up")

    monkeypatch.setenv("DOSEHEARTH_BACKUP_PASSPHRASE", PASSPHRASE)
    monkeypatch.setattr(api, "get_migration_engine", lambda: migration_engine)
    monkeypatch.setattr(api, "create_verified_backup", fail_if_called)

    api._verified_pre_upgrade_backup()


def test_changing_the_backup_interval_retimes_the_next_run(
    client: TestClient,
    manager: dict[str, str],
    tmp_path: Path,
) -> None:
    """Once backups are enabled, next_run_at is already non-null, so a naive
    "only set it if it was None" guard leaves a changed interval pointing at
    the old deadline -- switching monthly to hourly would leave the next
    backup up to a month away, and hourly to monthly would still fire an
    unexpectedly near-term run."""

    configured = client.post(
        "/api/v1/backups/settings",
        headers=manager,
        json={
            "enabled": True,
            "interval_hours": 24 * 30,
            "retention_count": 3,
            "local_directory": str(tmp_path),
            "encryption_passphrase": PASSPHRASE,
        },
    )
    assert configured.status_code == 200, configured.text
    monthly_next_run = datetime.fromisoformat(configured.json()["next_run_at"])

    updated = client.post(
        "/api/v1/backups/settings",
        headers=manager,
        json={"interval_hours": 1},
    )
    assert updated.status_code == 200, updated.text
    hourly_next_run = datetime.fromisoformat(updated.json()["next_run_at"])

    assert hourly_next_run < monthly_next_run
    assert hourly_next_run <= datetime.now(UTC) + timedelta(hours=1, minutes=1)


def test_backup_kernel_rejects_every_live_state_destination(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    state = tmp_path / "state"
    documents = state / "documents"
    backups = state / "backups"
    documents.mkdir(parents=True)
    backups.mkdir()
    database = state / "dosehearth.sqlite3"
    key_file = state / "master.key"
    engine = create_engine(f"sqlite+pysqlite:///{database}")
    monkeypatch.setenv("DOSEHEARTH_STATE_DIR", str(state))
    monkeypatch.setenv("DOSEHEARTH_DOCUMENT_DIR", str(documents))
    monkeypatch.setenv("DOSEHEARTH_MASTER_KEY_FILE", str(key_file))

    unsafe = (
        database,
        Path(f"{database}-wal"),
        key_file,
        documents / "new.dhbackup",
        state / "not-yet-created" / "new.dhbackup",
    )
    for destination in unsafe:
        with pytest.raises(BackupError) as excinfo:
            _validate_backup_destination(engine, destination.resolve())
        assert excinfo.value.code == "unsafe_destination"

    _validate_backup_destination(engine, (backups / "safe.dhbackup").resolve())
    engine.dispose()


def test_backup_claim_rejects_a_stale_settings_snapshot(
    client: TestClient,
    manager: dict[str, str],
    tmp_path: Path,
) -> None:
    configured = client.post(
        "/api/v1/backups/settings",
        headers=manager,
        json={
            "enabled": True,
            "interval_hours": 12,
            "retention_count": 3,
            "local_directory": str(tmp_path / "backups"),
            "encryption_passphrase": PASSPHRASE,
        },
    )
    assert configured.status_code == 200, configured.text

    with db.session_scope() as session:
        stale = session.scalar(select(BackupSettings))
        assert stale is not None and stale.next_run_at is not None
        session.expunge(stale)
    with db.session_scope() as session:
        current = session.get(BackupSettings, stale.household_id)
        assert current is not None and current.next_run_at is not None
        current.next_run_at += timedelta(minutes=1)

    with db.session_scope() as session, pytest.raises(BackupError) as excinfo:
        run_backup(session, db.get_engine(), stale, kind="manual")
    assert excinfo.value.code == "backup_in_progress"
