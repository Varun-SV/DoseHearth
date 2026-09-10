"""Encrypted installation backups with disposable restore verification."""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import os
import secrets
import shutil
import sqlite3
import struct
import subprocess
import tarfile
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote, urlsplit
from uuid import UUID, uuid4

import httpx
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ProgrammingError

from dosehearth import __version__
from dosehearth.document_store import (
    DocumentStorageError,
    decrypt_document_envelope,
    document_root,
    storage_key,
)
from dosehearth.migrate import current_revision
from dosehearth.secrets import MasterKeyError, decode_master_key, encode_master_key, master_key

MAGIC = b"DHBACKUP2\n"
HEADER_LIMIT = 64 * 1024
CHUNK_SIZE = 1024 * 1024


class BackupError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class BackupArtifact:
    path: Path
    sha256: str
    size_bytes: int
    schema_revision: str | None
    restore_verified_at: datetime


def _derive(passphrase: str, salt: bytes) -> bytes:
    if len(passphrase) < 16:
        raise BackupError("weak_passphrase", "backup passphrase must be at least 16 characters")
    return Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(passphrase.encode("utf-8"))


def _header(salt: bytes, nonce: bytes) -> bytes:
    return json.dumps(
        {
            "format": 2,
            "cipher": "AES-256-GCM",
            "kdf": "scrypt",
            "n": 2**15,
            "r": 8,
            "p": 1,
            "salt": base64.urlsafe_b64encode(salt).decode("ascii"),
            "nonce": base64.urlsafe_b64encode(nonce).decode("ascii"),
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def encrypt_file(source: Path, target: Path, passphrase: str) -> None:
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(12)
    header = _header(salt, nonce)
    prefix = MAGIC + struct.pack(">I", len(header)) + header
    encryptor = Cipher(algorithms.AES(_derive(passphrase, salt)), modes.GCM(nonce)).encryptor()
    encryptor.authenticate_additional_data(prefix)
    temporary = target.with_name(f".{target.name}.{secrets.token_hex(8)}.tmp")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with source.open("rb") as clear, os.fdopen(descriptor, "wb") as sealed:
            sealed.write(prefix)
            while chunk := clear.read(CHUNK_SIZE):
                sealed.write(encryptor.update(chunk))
            sealed.write(encryptor.finalize())
            sealed.write(encryptor.tag)
            sealed.flush()
            os.fsync(sealed.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def decrypt_file(source: Path, target: Path, passphrase: str) -> None:
    size = source.stat().st_size
    with source.open("rb") as sealed:
        if sealed.read(len(MAGIC)) != MAGIC:
            raise BackupError("invalid_format", "file is not a DoseHearth backup")
        encoded_length = sealed.read(4)
        if len(encoded_length) != 4:
            raise BackupError("invalid_format", "backup header is truncated")
        header_length = struct.unpack(">I", encoded_length)[0]
        if header_length < 1 or header_length > HEADER_LIMIT:
            raise BackupError("invalid_format", "backup header length is invalid")
        header = sealed.read(header_length)
        try:
            parsed = json.loads(header)
            salt = base64.urlsafe_b64decode(parsed["salt"])
            nonce = base64.urlsafe_b64decode(parsed["nonce"])
        except (ValueError, KeyError, TypeError) as exc:
            raise BackupError("invalid_format", "backup encryption header is invalid") from exc
        if parsed.get("format") != 2 or parsed.get("cipher") != "AES-256-GCM":
            raise BackupError("unsupported_format", "backup encryption format is unsupported")
        prefix_length = len(MAGIC) + 4 + header_length
        ciphertext_length = size - prefix_length - 16
        if ciphertext_length < 1:
            raise BackupError("invalid_format", "backup ciphertext is truncated")
        sealed.seek(size - 16)
        tag = sealed.read(16)
        sealed.seek(prefix_length)
        decryptor = Cipher(
            algorithms.AES(_derive(passphrase, salt)), modes.GCM(nonce, tag)
        ).decryptor()
        decryptor.authenticate_additional_data(MAGIC + encoded_length + header)
        temporary = target.with_name(f".{target.name}.{secrets.token_hex(8)}.tmp")
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            remaining = ciphertext_length
            with os.fdopen(descriptor, "wb") as clear:
                while remaining:
                    chunk = sealed.read(min(CHUNK_SIZE, remaining))
                    if not chunk:
                        raise BackupError("invalid_format", "backup ciphertext is truncated")
                    remaining -= len(chunk)
                    clear.write(decryptor.update(chunk))
                try:
                    clear.write(decryptor.finalize())
                except Exception as exc:
                    raise BackupError(
                        "authentication_failed",
                        "backup passphrase or authentication tag is invalid",
                    ) from exc
                clear.flush()
                os.fsync(clear.fileno())
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)


def _sqlite_snapshot(engine: Engine, target: Path) -> None:
    raw = engine.raw_connection()
    try:
        source = raw.driver_connection
        if not isinstance(source, sqlite3.Connection):
            raise BackupError("database_error", "SQLite driver connection is unavailable")
        destination = sqlite3.connect(target)
        try:
            source.backup(destination)
            result = destination.execute("PRAGMA integrity_check").fetchone()
            if result is None or result[0] != "ok":
                raise BackupError("database_integrity", "SQLite snapshot failed integrity_check")
        finally:
            destination.close()
    finally:
        raw.close()


def _pg_environment(url: URL) -> dict[str, str]:
    environment = os.environ.copy()
    if url.host:
        environment["PGHOST"] = url.host
    if url.port:
        environment["PGPORT"] = str(url.port)
    if url.username:
        environment["PGUSER"] = url.username
    if url.password:
        environment["PGPASSWORD"] = url.password
    if url.database:
        environment["PGDATABASE"] = url.database
    environment["PGCONNECT_TIMEOUT"] = "15"
    return environment


def _run(command: list[str], *, environment: dict[str, str], timeout: int = 900) -> None:
    try:
        subprocess.run(
            command,
            check=True,
            capture_output=True,
            env=environment,
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise BackupError(
            "tool_unavailable", f"required database tool is missing: {command[0]}"
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise BackupError("database_timeout", f"database tool timed out: {command[0]}") from exc
    except subprocess.CalledProcessError as exc:
        raise BackupError(
            "database_command_failed",
            f"database backup/restore command failed: {command[0]} exit {exc.returncode}",
        ) from exc


def _table_counts(connection) -> dict[str, int]:
    table_names = sorted(
        name for name in inspect(connection).get_table_names() if name != "alembic_version"
    )
    quote_identifier = connection.dialect.identifier_preparer.quote
    return {
        table_name: int(
            connection.execute(
                text(f"SELECT count(*) FROM {quote_identifier(table_name)}")
            ).scalar_one()
        )
        for table_name in table_names
    }


def _document_storage_keys(connection) -> set[str]:
    if "documents" not in inspect(connection).get_table_names():
        return set()
    return {str(row[0]) for row in connection.execute(text("SELECT storage_key FROM documents"))}


def _sqlite_snapshot_counts(path: Path) -> tuple[dict[str, int], set[str]]:
    engine = create_engine(f"sqlite+pysqlite:///{path}")
    try:
        with engine.connect() as connection:
            return _table_counts(connection), _document_storage_keys(connection)
    finally:
        engine.dispose()


def _postgres_snapshot(engine: Engine, target: Path) -> tuple[dict[str, int], set[str]]:
    del engine
    configured = os.getenv("DOSEHEARTH_BACKUP_DATABASE_URL", "").strip()
    if not configured:
        raise BackupError(
            "backup_configuration",
            "PostgreSQL backups require DOSEHEARTH_BACKUP_DATABASE_URL with a read-all backup role",
        )
    url = make_url(configured)
    snapshot_engine = create_engine(
        url,
        pool_pre_ping=True,
        isolation_level="REPEATABLE READ",
    )
    try:
        with snapshot_engine.connect() as connection:
            transaction = connection.begin()
            try:
                connection.execute(text("SET TRANSACTION READ ONLY"))
                connection.execute(text("SET LOCAL row_security = off"))
                snapshot_id = connection.execute(text("SELECT pg_export_snapshot()")).scalar_one()
                _run(
                    [
                        "pg_dump",
                        "--format=custom",
                        "--compress=6",
                        "--no-owner",
                        "--no-acl",
                        "--snapshot",
                        str(snapshot_id),
                        "--file",
                        str(target),
                    ],
                    environment=_pg_environment(url),
                )
                return _table_counts(connection), _document_storage_keys(connection)
            finally:
                transaction.rollback()
    except BackupError:
        raise
    except Exception as exc:
        raise BackupError(
            "backup_verification_query",
            "could not create a consistent PostgreSQL backup snapshot",
        ) from exc
    finally:
        snapshot_engine.dispose()


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def _add_file(archive: tarfile.TarFile, path: Path, name: str) -> dict[str, Any]:
    archive.add(path, arcname=name, recursive=False)
    return {"path": name, "sha256": _hash(path), "size_bytes": path.stat().st_size}


def _payload(engine: Engine, target: Path) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="dosehearth-snapshot-") as temporary:
        root = Path(temporary)
        dialect = engine.dialect.name
        if dialect == "sqlite":
            database_name = "database.sqlite3"
            _sqlite_snapshot(engine, root / database_name)
            database_counts, document_storage_keys = _sqlite_snapshot_counts(root / database_name)
        elif dialect == "postgresql":
            database_name = "database.dump"
            database_counts, document_storage_keys = _postgres_snapshot(
                engine, root / database_name
            )
        else:
            raise BackupError("unsupported_database", f"unsupported database: {dialect}")

        revision = current_revision(engine)
        manifest: dict[str, Any] = {
            "format": 2,
            "product": "DoseHearth",
            "product_version": __version__,
            "created_at": datetime.now(UTC).isoformat(),
            "scope": "installation",
            "database": {"dialect": dialect, "path": database_name},
            "schema_revision": revision,
            "database_counts": database_counts,
            "files": [],
        }
        with tarfile.open(target, "w:gz", format=tarfile.PAX_FORMAT) as archive:
            manifest["files"].append(_add_file(archive, root / database_name, database_name))
            documents = document_root()
            if documents.is_dir():
                # Select companion files by the storage_key rows the database
                # snapshot above actually captured, not by re-scanning the
                # live directory afterward: a document upload that commits
                # in between would add a file with no row in this snapshot,
                # leaving the archive's file set inconsistent with its own
                # embedded database.
                for relative in sorted(document_storage_keys):
                    path = documents.joinpath(*PurePosixPath(relative).parts)
                    if path.is_symlink() or not path.is_file():
                        continue
                    name = f"documents/{relative}"
                    manifest["files"].append(_add_file(archive, path, name))

            key_bytes = (encode_master_key(master_key()) + "\n").encode("ascii")
            key_info = tarfile.TarInfo("master.key")
            key_info.size = len(key_bytes)
            key_info.mode = 0o600
            key_info.mtime = int(datetime.now(UTC).timestamp())
            archive.addfile(key_info, io.BytesIO(key_bytes))
            manifest["files"].append(
                {
                    "path": "master.key",
                    "sha256": hashlib.sha256(key_bytes).hexdigest(),
                    "size_bytes": len(key_bytes),
                }
            )
            manifest_bytes = json.dumps(
                manifest, sort_keys=True, indent=2, ensure_ascii=False
            ).encode("utf-8")
            info = tarfile.TarInfo("manifest.json")
            info.size = len(manifest_bytes)
            info.mode = 0o600
            info.mtime = int(datetime.now(UTC).timestamp())
            archive.addfile(info, io.BytesIO(manifest_bytes))
    return manifest


def _safe_extract(archive: tarfile.TarFile, destination: Path) -> None:
    for member in archive.getmembers():
        path = PurePosixPath(member.name)
        if path.is_absolute() or ".." in path.parts or member.issym() or member.islnk():
            raise BackupError("invalid_archive", "backup contains an unsafe archive member")
        if not (member.isfile() or member.isdir()):
            raise BackupError("invalid_archive", "backup contains an unsupported archive member")
    archive.extractall(destination, filter="data")


def _verify_manifest(root: Path) -> dict[str, Any]:
    try:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BackupError("invalid_manifest", "backup manifest is missing or invalid") from exc
    if manifest.get("format") != 2 or manifest.get("product") != "DoseHearth":
        raise BackupError("unsupported_format", "backup manifest format is unsupported")
    entries = manifest.get("files")
    if not isinstance(entries, list):
        raise BackupError("invalid_manifest", "backup file manifest is invalid")
    listed: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            raise BackupError("invalid_manifest", "backup file manifest is invalid")
        relative = PurePosixPath(entry["path"])
        if relative.is_absolute() or ".." in relative.parts:
            raise BackupError("invalid_manifest", "backup file path is unsafe")
        normalized = relative.as_posix()
        if normalized in listed:
            raise BackupError("invalid_manifest", "backup file manifest contains duplicates")
        listed.add(normalized)
        path = root.joinpath(*relative.parts)
        if not path.is_file() or _hash(path) != entry.get("sha256"):
            raise BackupError("digest_mismatch", f"backup file failed verification: {relative}")
        if path.stat().st_size != entry.get("size_bytes"):
            raise BackupError("size_mismatch", f"backup file size is invalid: {relative}")
    database = manifest.get("database")
    if not isinstance(database, dict) or not isinstance(database.get("path"), str):
        raise BackupError("invalid_manifest", "backup database manifest is invalid")
    required = {database["path"], "master.key"}
    if not required <= listed:
        raise BackupError("invalid_manifest", "backup is missing a required recovery file")
    actual = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file() and path.name != "manifest.json"
    }
    if actual != listed:
        raise BackupError("invalid_manifest", "backup archive and file manifest differ")
    return manifest


def _verify_document_companions(
    root: Path,
    rows: list[dict[str, Any]],
) -> None:
    try:
        source_master_key = decode_master_key((root / "master.key").read_text(encoding="ascii"))
    except (OSError, UnicodeError, MasterKeyError) as exc:
        raise BackupError("invalid_master_key", "backup master key is invalid") from exc

    documents = root / "documents"
    expected_files: set[str] = set()
    for row in rows:
        try:
            household_id = UUID(str(row["household_id"]))
            document_id = UUID(str(row["id"]))
            digest = str(row["sha256"])
            relative = str(row["storage_key"])
        except (KeyError, TypeError, ValueError) as exc:
            raise BackupError("document_metadata", "restored document metadata is invalid") from exc
        if relative != storage_key(household_id, document_id):
            raise BackupError("document_metadata", "restored document storage key is invalid")
        expected_files.add(relative)
        path = documents.joinpath(*PurePosixPath(relative).parts)
        try:
            payload = path.read_bytes()
            decrypt_document_envelope(
                payload,
                household_id=household_id,
                document_id=document_id,
                digest=digest,
                source_master_key=source_master_key,
            )
        except (OSError, DocumentStorageError) as exc:
            raise BackupError(
                "document_restore_verification",
                f"restored document failed authentication: {relative}",
            ) from exc

    actual_files = (
        {
            path.relative_to(documents).as_posix()
            for path in documents.rglob("*.dhdoc")
            if path.is_file()
        }
        if documents.is_dir()
        else set()
    )
    if actual_files != expected_files:
        raise BackupError(
            "document_restore_verification",
            "restored document files do not match the database index",
        )


def _verify_sqlite(
    path: Path,
    expected_revision: str | None,
    expected_counts: dict[str, int],
) -> list[dict[str, Any]]:
    database = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    database.row_factory = sqlite3.Row
    try:
        integrity = database.execute("PRAGMA integrity_check").fetchone()
        if integrity is None or integrity[0] != "ok":
            raise BackupError(
                "restore_integrity", "restored SQLite database failed integrity_check"
            )
        try:
            row = database.execute("SELECT version_num FROM alembic_version").fetchone()
            revision = row[0] if row else None
        except sqlite3.OperationalError:
            # A legacy pre-Alembic database has no alembic_version table at
            # all. current_revision() already treats that as revision None
            # via Alembic's own MigrationContext, so verifying a backup of
            # exactly that database must agree rather than raising and
            # aborting a legitimate backup of it.
            revision = None
        if revision != expected_revision:
            raise BackupError(
                "schema_mismatch", "restored database revision does not match manifest"
            )
        for table_name, expected in expected_counts.items():
            if not table_name.replace("_", "").isalnum():
                raise BackupError("invalid_manifest", "backup table name is invalid")
            actual = database.execute(f'SELECT COUNT(*) FROM "{table_name}"').fetchone()
            if actual is None or int(actual[0]) != expected:
                raise BackupError(
                    "restore_count_mismatch",
                    f"restored row count does not match manifest for {table_name}",
                )
        table_names = {
            row[0]
            for row in database.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        if "documents" not in table_names:
            return []
        return [
            dict(row)
            for row in database.execute(
                "SELECT id, household_id, sha256, storage_key FROM documents"
            ).fetchall()
        ]
    except sqlite3.Error as exc:
        raise BackupError(
            "restore_query_failed", "restored SQLite database is not readable"
        ) from exc
    finally:
        database.close()


def _admin_url(engine: Engine) -> URL:
    configured = os.getenv("DOSEHEARTH_BACKUP_ADMIN_DATABASE_URL")
    if configured:
        return make_url(configured)
    if engine.dialect.name == "postgresql":
        raise BackupError(
            "backup_configuration",
            "PostgreSQL restore verification requires "
            "DOSEHEARTH_BACKUP_ADMIN_DATABASE_URL with disposable-database authority",
        )
    return engine.url


def _verify_postgres(
    path: Path,
    expected_revision: str | None,
    expected_counts: dict[str, int],
    engine: Engine,
    content_root: Path,
) -> None:
    admin = _admin_url(engine)
    temporary_name = f"dosehearth_restore_verify_{uuid4().hex}"
    maintenance = admin.set(database="postgres")
    maintenance_engine = create_engine(maintenance, isolation_level="AUTOCOMMIT")
    try:
        with maintenance_engine.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{temporary_name}"'))
        restore_url = admin.set(database=temporary_name)
        environment = _pg_environment(restore_url)
        _run(
            [
                "pg_restore",
                "--no-owner",
                "--no-acl",
                "--exit-on-error",
                "--dbname",
                temporary_name,
                str(path),
            ],
            environment=environment,
        )
        disposable = create_engine(restore_url, pool_pre_ping=True)
        try:
            with disposable.connect() as connection:
                try:
                    revision = connection.execute(
                        text("SELECT version_num FROM alembic_version")
                    ).scalar()
                except ProgrammingError:
                    # Same reasoning as the SQLite path: a legacy
                    # pre-Alembic database has no alembic_version relation
                    # at all, and current_revision() already treats that as
                    # revision None.
                    connection.rollback()
                    revision = None
                if revision != expected_revision:
                    raise BackupError(
                        "schema_mismatch", "restored database revision does not match manifest"
                    )
                connection.execute(text("SET LOCAL row_security = off"))
                quote_identifier = disposable.dialect.identifier_preparer.quote
                for table_name, expected in expected_counts.items():
                    if not table_name.replace("_", "").isalnum():
                        raise BackupError("invalid_manifest", "backup table name is invalid")
                    actual = connection.execute(
                        text(f"SELECT count(*) FROM {quote_identifier(table_name)}")
                    ).scalar_one()
                    if int(actual) != expected:
                        raise BackupError(
                            "restore_count_mismatch",
                            f"restored row count does not match manifest for {table_name}",
                        )
                document_rows = (
                    list(
                        connection.execute(
                            text("SELECT id, household_id, sha256, storage_key FROM documents")
                        ).mappings()
                    )
                    if "documents" in inspect(connection).get_table_names()
                    else []
                )
                _verify_document_companions(content_root, [dict(row) for row in document_rows])
        finally:
            disposable.dispose()
    except BackupError:
        raise
    except Exception as exc:
        raise BackupError(
            "restore_verification_failed",
            "PostgreSQL disposable restore verification failed; check the backup admin role",
        ) from exc
    finally:
        try:
            with maintenance_engine.connect() as connection:
                connection.execute(
                    text(
                        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                        "WHERE datname = :name AND pid <> pg_backend_pid()"
                    ),
                    {"name": temporary_name},
                )
                connection.execute(text(f'DROP DATABASE IF EXISTS "{temporary_name}"'))
        finally:
            maintenance_engine.dispose()


@contextmanager
def opened_backup(source: Path, passphrase: str) -> Iterator[tuple[Path, dict[str, Any]]]:
    with tempfile.TemporaryDirectory(prefix="dosehearth-restore-") as temporary:
        root = Path(temporary)
        payload = root / "payload.tar.gz"
        decrypt_file(source, payload, passphrase)
        extracted = root / "content"
        extracted.mkdir()
        try:
            with tarfile.open(payload, "r:gz") as archive:
                _safe_extract(archive, extracted)
        except (tarfile.TarError, OSError) as exc:
            raise BackupError("invalid_archive", "backup payload is not a valid archive") from exc
        manifest = _verify_manifest(extracted)
        yield extracted, manifest


def verify_backup(source: Path, passphrase: str, engine: Engine) -> datetime:
    with opened_backup(source, passphrase) as (root, manifest):
        database = manifest.get("database", {})
        expected_counts = _database_counts(manifest)
        path = root / str(database.get("path", ""))
        if database.get("dialect") == "sqlite":
            document_rows = _verify_sqlite(path, manifest.get("schema_revision"), expected_counts)
            _verify_document_companions(root, document_rows)
        elif database.get("dialect") == "postgresql":
            _verify_postgres(
                path,
                manifest.get("schema_revision"),
                expected_counts,
                engine,
                root,
            )
        else:
            raise BackupError("unsupported_database", "backup database type is unsupported")
    return datetime.now(UTC)


def _database_counts(manifest: dict[str, Any]) -> dict[str, int]:
    raw_counts = manifest.get("database_counts")
    if not isinstance(raw_counts, dict) or not all(
        isinstance(key, str) and isinstance(value, int) and value >= 0
        for key, value in raw_counts.items()
    ):
        raise BackupError("invalid_manifest", "backup database counts are invalid")
    return dict(raw_counts)


def _validate_backup_destination(engine: Engine, destination: Path) -> None:
    from dosehearth.secrets import _default_key_file

    protected = {Path(os.getenv("DOSEHEARTH_MASTER_KEY_FILE", str(_default_key_file()))).resolve()}
    if engine.dialect.name == "sqlite" and engine.url.database not in (None, "", ":memory:"):
        database = Path(engine.url.database).resolve()
        protected.update(
            Path(str(database) + suffix) for suffix in ("", "-wal", "-shm", "-journal")
        )
    state = os.getenv("DOSEHEARTH_STATE_DIR") or os.getenv("DOSEHEARTH_DATA_DIR")
    overlaps_state = False
    if state:
        state_root = Path(state).expanduser().resolve()
        overlaps_state = destination.is_relative_to(state_root) and not destination.is_relative_to(
            state_root / "backups"
        )
    if (
        destination in protected
        or destination.is_relative_to(document_root().resolve())
        or overlaps_state
    ):
        raise BackupError("unsafe_destination", "backup output overlaps live installation state")


def create_verified_backup(
    engine: Engine,
    destination: Path,
    passphrase: str,
) -> BackupArtifact:
    destination = destination.expanduser().resolve()
    _validate_backup_destination(engine, destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="dosehearth-backup-") as temporary:
        payload = Path(temporary) / "payload.tar.gz"
        manifest = _payload(engine, payload)
        encrypt_file(payload, destination, passphrase)
    verified = verify_backup(destination, passphrase, engine)
    return BackupArtifact(
        path=destination,
        sha256=_hash(destination),
        size_bytes=destination.stat().st_size,
        schema_revision=manifest.get("schema_revision"),
        restore_verified_at=verified,
    )


def backup_filename(moment: datetime | None = None) -> str:
    timestamp = (moment or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
    return f"DoseHearth-{timestamp}-{secrets.token_hex(4)}.dhbackup"


def apply_retention(directory: Path, keep: int) -> list[Path]:
    if keep < 1:
        raise BackupError("invalid_retention", "backup retention must keep at least one file")
    candidates = sorted(
        (item for item in directory.glob("DoseHearth-*.dhbackup") if item.is_file()),
        key=lambda item: (item.stat().st_mtime_ns, item.name),
        reverse=True,
    )
    removed: list[Path] = []
    for item in candidates[keep:]:
        item.unlink()
        removed.append(item)
    return removed


def upload_webdav(
    artifact: BackupArtifact,
    *,
    base_url: str,
    username: str | None,
    password: str | None,
) -> None:
    url = f"{base_url.rstrip('/')}/{quote(artifact.path.name)}"
    if urlsplit(url).scheme != "https":
        raise BackupError("insecure_destination", "WebDAV backup destination must use HTTPS")
    auth = (username, password or "") if username else None
    try:
        with (
            artifact.path.open("rb") as source,
            httpx.Client(timeout=httpx.Timeout(300), follow_redirects=False) as client,
        ):
            response = client.put(
                url,
                content=source,
                auth=auth,
                headers={"Content-Type": "application/vnd.dosehearth.backup"},
            )
    except (OSError, httpx.HTTPError) as exc:
        raise BackupError("webdav_failed", "WebDAV backup upload failed") from exc
    if response.is_redirect or not 200 <= response.status_code < 300:
        raise BackupError(
            "webdav_failed", f"WebDAV backup upload returned HTTP {response.status_code}"
        )


def _sign(key: bytes, value: str) -> bytes:
    return hmac.new(key, value.encode("utf-8"), hashlib.sha256).digest()


def upload_s3(
    artifact: BackupArtifact,
    *,
    endpoint: str,
    bucket: str,
    prefix: str,
    region: str,
    access_key: str,
    secret_key: str,
) -> None:
    parsed = urlsplit(endpoint.rstrip("/"))
    if parsed.scheme != "https" or not parsed.netloc:
        raise BackupError("insecure_destination", "S3 endpoint must be an HTTPS URL")
    object_key = "/".join(part for part in (prefix.strip("/"), artifact.path.name) if part)
    base_path = quote(parsed.path.rstrip("/"), safe="/~-_.")
    canonical_uri = f"{base_path}/{quote(bucket, safe='')}/{quote(object_key, safe='/~-_.')}"
    url = f"{parsed.scheme}://{parsed.netloc}{canonical_uri}"
    moment = datetime.now(UTC)
    amz_date = moment.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = moment.strftime("%Y%m%d")
    payload_hash = artifact.sha256
    canonical_headers = (
        f"host:{parsed.netloc}\nx-amz-content-sha256:{payload_hash}\nx-amz-date:{amz_date}\n"
    )
    signed_headers = "host;x-amz-content-sha256;x-amz-date"
    canonical_request = (
        f"PUT\n{canonical_uri}\n\n{canonical_headers}\n{signed_headers}\n{payload_hash}"
    )
    scope = f"{date_stamp}/{region}/s3/aws4_request"
    string_to_sign = (
        "AWS4-HMAC-SHA256\n"
        f"{amz_date}\n{scope}\n{hashlib.sha256(canonical_request.encode()).hexdigest()}"
    )
    date_key = _sign(("AWS4" + secret_key).encode(), date_stamp)
    region_key = _sign(date_key, region)
    service_key = _sign(region_key, "s3")
    signing_key = _sign(service_key, "aws4_request")
    signature = hmac.new(signing_key, string_to_sign.encode(), hashlib.sha256).hexdigest()
    authorization = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    try:
        with (
            artifact.path.open("rb") as source,
            httpx.Client(timeout=httpx.Timeout(300), follow_redirects=False) as client,
        ):
            response = client.put(
                url,
                content=source,
                headers={
                    "Authorization": authorization,
                    "Content-Type": "application/vnd.dosehearth.backup",
                    "Content-Length": str(artifact.size_bytes),
                    "x-amz-content-sha256": payload_hash,
                    "x-amz-date": amz_date,
                },
            )
    except (OSError, httpx.HTTPError) as exc:
        raise BackupError("s3_failed", "S3-compatible backup upload failed") from exc
    if response.is_redirect or not 200 <= response.status_code < 300:
        raise BackupError(
            "s3_failed", f"S3-compatible backup upload returned HTTP {response.status_code}"
        )


def restore_sqlite_backup(
    source: Path,
    passphrase: str,
    *,
    target_database: Path,
    target_documents: Path,
    target_master_key: Path,
) -> Path:
    """Offline, atomic SQLite restore; caller is responsible for stopping service."""

    with opened_backup(source, passphrase) as (root, manifest):
        database = manifest.get("database", {})
        if database.get("dialect") != "sqlite":
            raise BackupError("database_mismatch", "backup does not contain SQLite data")
        restored_database = root / str(database.get("path"))
        expected_counts = _database_counts(manifest)
        document_rows = _verify_sqlite(
            restored_database, manifest.get("schema_revision"), expected_counts
        )
        _verify_document_companions(root, document_rows)
        suffix = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(4)
        recovery = target_database.with_suffix(target_database.suffix + f".before-restore-{suffix}")
        target_database.parent.mkdir(parents=True, exist_ok=True)
        temporary_db = target_database.with_name(
            f".{target_database.name}.{secrets.token_hex(8)}.restore.tmp"
        )
        shutil.copy2(restored_database, temporary_db)
        restored_documents = root / "documents"
        target_documents.parent.mkdir(parents=True, exist_ok=True)
        temporary_documents = target_documents.with_name(
            f".{target_documents.name}.{secrets.token_hex(8)}.restore.tmp"
        )
        temporary_documents.mkdir()
        if restored_documents.is_dir():
            for path in restored_documents.rglob("*.dhdoc"):
                relative = path.relative_to(restored_documents)
                destination = temporary_documents / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, destination)
        key_source = root / "master.key"
        target_master_key.parent.mkdir(parents=True, exist_ok=True)
        temporary_key = target_master_key.with_name(
            f".{target_master_key.name}.{secrets.token_hex(8)}.restore.tmp"
        )
        shutil.copy2(key_source, temporary_key)
        if os.name != "nt":
            temporary_key.chmod(0o600)

        recovery_documents = target_documents.with_name(
            f"{target_documents.name}.before-restore-{suffix}"
        )
        recovery_key = target_master_key.with_name(
            f"{target_master_key.name}.before-restore-{suffix}"
        )
        # A SQLite database in WAL mode is a three-file unit while it is
        # open. Even during an operator-declared offline restore, sidecars
        # can remain after a crash or unclean stop. Leaving an old -wal next
        # to the restored main file can replay pages from the installation
        # being replaced; keep every legacy sidecar with the recovery copy
        # before the new database becomes visible. The rollback journal is
        # included for the same reason when journal_mode was changed.
        sidecar_recoveries = [
            (
                Path(f"{target_database}{sidecar_suffix}"),
                Path(f"{recovery}{sidecar_suffix}"),
            )
            for sidecar_suffix in ("-wal", "-shm", "-journal")
        ]
        moved_sidecars: list[tuple[Path, Path]] = []
        moved_database = moved_documents = moved_key = False
        installed_database = installed_documents = installed_key = False
        try:
            if target_database.exists():
                os.replace(target_database, recovery)
                moved_database = True
            for live_sidecar, recovery_sidecar in sidecar_recoveries:
                if live_sidecar.exists():
                    os.replace(live_sidecar, recovery_sidecar)
                    moved_sidecars.append((live_sidecar, recovery_sidecar))
            if target_documents.exists():
                os.replace(target_documents, recovery_documents)
                moved_documents = True
            if target_master_key.exists():
                os.replace(target_master_key, recovery_key)
                moved_key = True
            os.replace(temporary_documents, target_documents)
            installed_documents = True
            os.replace(temporary_key, target_master_key)
            installed_key = True
            # The database is the activation point and is swapped last, only
            # after its matching encrypted files and master key are in place.
            os.replace(temporary_db, target_database)
            installed_database = True
        except Exception:
            if installed_database and target_database.exists():
                target_database.unlink()
            if moved_database and recovery.exists():
                os.replace(recovery, target_database)
            for live_sidecar, recovery_sidecar in reversed(moved_sidecars):
                if live_sidecar.exists():
                    live_sidecar.unlink()
                if recovery_sidecar.exists():
                    os.replace(recovery_sidecar, live_sidecar)
            if installed_key and target_master_key.exists():
                target_master_key.unlink()
            if moved_key and recovery_key.exists():
                os.replace(recovery_key, target_master_key)
            if installed_documents and target_documents.exists():
                shutil.rmtree(target_documents)
            if moved_documents and recovery_documents.exists():
                os.replace(recovery_documents, target_documents)
            raise
        finally:
            temporary_db.unlink(missing_ok=True)
            temporary_key.unlink(missing_ok=True)
            if temporary_documents.exists():
                shutil.rmtree(temporary_documents)
    return recovery
