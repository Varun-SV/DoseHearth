"""Small encrypted subscription store with durable per-client rate limits."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


class RelayRateLimited(RuntimeError):
    pass


def _now_text() -> str:
    return datetime.now(UTC).isoformat()


class RelayStore:
    def __init__(self, path: Path, master_key: bytes, *, requests_per_minute: int = 120):
        if len(master_key) != 32:
            raise ValueError("relay master key must contain exactly 32 bytes")
        if not 1 <= requests_per_minute <= 10_000:
            raise ValueError("relay rate limit must be between 1 and 10000")
        self.path = path
        self.requests_per_minute = requests_per_minute
        self._encryption_key = self._derive(master_key, b"DoseHearth relay tokens v1")
        self._digest_key = self._derive(master_key, b"DoseHearth relay token indexes v1")
        path.parent.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            path.parent.chmod(0o700)
        self._initialize()

    @staticmethod
    def _derive(master_key: bytes, info: bytes) -> bytes:
        return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(master_key)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=FULL")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS subscriptions (
                    handle TEXT PRIMARY KEY,
                    client_id TEXT NOT NULL,
                    platform TEXT NOT NULL CHECK(platform IN ('android', 'ios')),
                    token_digest TEXT NOT NULL,
                    nonce BLOB NOT NULL,
                    ciphertext BLOB NOT NULL,
                    created_at TEXT NOT NULL,
                    last_used_at TEXT NOT NULL,
                    UNIQUE(client_id, platform, token_digest)
                );
                CREATE INDEX IF NOT EXISTS subscriptions_last_used_idx
                    ON subscriptions(last_used_at);
                CREATE TABLE IF NOT EXISTS request_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    client_id TEXT NOT NULL,
                    occurred_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS request_events_client_time_idx
                    ON request_events(client_id, occurred_at);
                """
            )
        if os.name != "nt":
            self.path.chmod(0o600)

    def check_rate_limit(self, client_id: str, *, now: datetime | None = None) -> None:
        moment = now or datetime.now(UTC)
        cutoff = (moment - timedelta(minutes=1)).isoformat()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute("DELETE FROM request_events WHERE occurred_at < ?", (cutoff,))
                count = connection.execute(
                    "SELECT count(*) FROM request_events WHERE client_id = ?",
                    (client_id,),
                ).fetchone()[0]
                if int(count) >= self.requests_per_minute:
                    raise RelayRateLimited("relay request rate exceeded")
                connection.execute(
                    "INSERT INTO request_events(client_id, occurred_at) VALUES (?, ?)",
                    (client_id, moment.isoformat()),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    def _token_digest(self, platform: str, provider_token: str) -> str:
        return hmac.new(
            self._digest_key,
            f"{platform}\0{provider_token}".encode(),
            hashlib.sha256,
        ).hexdigest()

    @staticmethod
    def _aad(handle: str, client_id: str, platform: str) -> bytes:
        return f"{handle}:{client_id}:{platform}".encode("ascii")

    def register(self, client_id: str, platform: str, provider_token: str) -> str:
        digest = self._token_digest(platform, provider_token)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT handle FROM subscriptions "
                "WHERE client_id = ? AND platform = ? AND token_digest = ?",
                (client_id, platform, digest),
            ).fetchone()
            if existing is not None:
                connection.execute(
                    "UPDATE subscriptions SET last_used_at = ? WHERE handle = ?",
                    (_now_text(), existing["handle"]),
                )
                return str(existing["handle"])

            handle = secrets.token_urlsafe(32)
            nonce = secrets.token_bytes(12)
            ciphertext = AESGCM(self._encryption_key).encrypt(
                nonce,
                provider_token.encode(),
                self._aad(handle, client_id, platform),
            )
            now = _now_text()
            connection.execute(
                "INSERT INTO subscriptions(handle, client_id, platform, token_digest, nonce, "
                "ciphertext, created_at, last_used_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (handle, client_id, platform, digest, nonce, ciphertext, now, now),
            )
            return handle

    def provider(self, client_id: str, handle: str) -> tuple[str, str] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT platform, nonce, ciphertext FROM subscriptions "
                "WHERE handle = ? AND client_id = ?",
                (handle, client_id),
            ).fetchone()
            if row is None:
                return None
            platform = str(row["platform"])
            try:
                token = (
                    AESGCM(self._encryption_key)
                    .decrypt(
                        bytes(row["nonce"]),
                        bytes(row["ciphertext"]),
                        self._aad(handle, client_id, platform),
                    )
                    .decode()
                )
            except Exception as exc:
                raise RuntimeError("stored provider token authentication failed") from exc
            connection.execute(
                "UPDATE subscriptions SET last_used_at = ? WHERE handle = ?",
                (_now_text(), handle),
            )
            return platform, token

    def unregister(self, client_id: str, handle: str) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM subscriptions WHERE handle = ? AND client_id = ?",
                (handle, client_id),
            )
            return cursor.rowcount == 1

    def prune(self, *, older_than: datetime) -> int:
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM subscriptions WHERE last_used_at < ?",
                (older_than.astimezone(UTC).isoformat(),),
            )
            return cursor.rowcount
