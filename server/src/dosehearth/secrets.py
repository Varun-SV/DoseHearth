"""Host-owned encryption for stored credentials and document blobs.

DoseHearth relies on full-disk encryption for the live database as a whole,
but credentials and immutable source documents get an additional application
layer. The master key never lives in the database; verified exports place it
only inside the separately passphrase-encrypted backup envelope.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import Text
from sqlalchemy.types import TypeDecorator

_PREFIX = "dh1:"
_AAD = b"DoseHearth stored secret v1"


class MasterKeyError(RuntimeError):
    """The server cannot safely load its application encryption key."""


def _decode_key(value: str) -> bytes:
    candidate = value.strip()
    try:
        padding = "=" * (-len(candidate) % 4)
        decoded = base64.urlsafe_b64decode(candidate + padding)
    except (ValueError, TypeError) as exc:
        raise MasterKeyError("DOSEHEARTH_MASTER_KEY is not valid URL-safe base64") from exc
    if len(decoded) != 32:
        raise MasterKeyError("DOSEHEARTH_MASTER_KEY must decode to exactly 32 bytes")
    return decoded


def decode_master_key(value: str) -> bytes:
    """Validate and decode the canonical key representation from an export."""

    return _decode_key(value)


def _default_key_file() -> Path:
    state = os.getenv("DOSEHEARTH_STATE_DIR") or os.getenv("DOSEHEARTH_DATA_DIR")
    if state:
        return Path(state).expanduser() / "master.key"
    return Path.home() / ".local/share/dosehearth/master.key"


def _read_key_file(path: Path) -> bytes:
    try:
        value = path.read_text(encoding="ascii")
    except OSError as exc:
        raise MasterKeyError(f"could not read DoseHearth master key file: {path}") from exc
    if os.name != "nt":
        mode = path.stat().st_mode & 0o777
        if mode & 0o077:
            raise MasterKeyError(
                f"DoseHearth master key file is accessible by other users: {path}"
            )
    return _decode_key(value)


def _create_development_key(path: Path) -> bytes:
    """Create a persistent key outside production.

    Native installers call this same path during layout initialization.  A
    production container must instead inject a key, which prevents a
    throwaway container filesystem from becoming the only copy of it.
    """

    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(32)
    encoded = base64.urlsafe_b64encode(key).decode("ascii")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    try:
        descriptor = os.open(path, flags, 0o600)
    except FileExistsError:
        return _read_key_file(path)
    try:
        with os.fdopen(descriptor, "w", encoding="ascii") as handle:
            handle.write(encoded + "\n")
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return key


@lru_cache(maxsize=1)
def master_key() -> bytes:
    configured = os.getenv("DOSEHEARTH_MASTER_KEY")
    if configured:
        return _decode_key(configured)

    path = Path(
        os.getenv("DOSEHEARTH_MASTER_KEY_FILE", str(_default_key_file()))
    ).expanduser()
    if path.is_file():
        return _read_key_file(path)

    environment = os.getenv("DOSEHEARTH_ENV", "development").strip().lower()
    if environment == "production":
        raise MasterKeyError(
            "production requires DOSEHEARTH_MASTER_KEY or an existing "
            "DOSEHEARTH_MASTER_KEY_FILE"
        )
    return _create_development_key(path)


def clear_key_cache() -> None:
    """Test and key-rotation hook; normal request code never calls this."""

    master_key.cache_clear()


def ensure_master_key_file(data_dir: Path) -> Path:
    """Create the protected native-install key before the service drops privileges."""

    path = data_dir / "master.key"
    if path.is_file():
        _read_key_file(path)
    else:
        _create_development_key(path)
    return path


def encrypt_secret(value: str) -> str:
    nonce = secrets.token_bytes(12)
    ciphertext = AESGCM(master_key()).encrypt(nonce, value.encode("utf-8"), _AAD)
    return _PREFIX + base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")


def decrypt_secret(value: str) -> str:
    # A plaintext value may exist from a pre-encryption development schema.
    # It remains readable so an operator can rotate it through the UI; every
    # newly bound value is encrypted.  No release migration has real user data.
    if not value.startswith(_PREFIX):
        return value
    try:
        payload = base64.urlsafe_b64decode(value[len(_PREFIX) :])
        clear = AESGCM(master_key()).decrypt(payload[:12], payload[12:], _AAD)
        return clear.decode("utf-8")
    except Exception as exc:
        raise MasterKeyError(
            "a stored DoseHearth secret cannot be decrypted with the configured master key"
        ) from exc


class EncryptedText(TypeDecorator[str]):
    """SQLAlchemy text column whose Python value is always cleartext."""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value: str | None, dialect: Any) -> str | None:
        del dialect
        if value is None:
            return None
        return encrypt_secret(value)

    def process_result_value(self, value: str | None, dialect: Any) -> str | None:
        del dialect
        if value is None:
            return None
        return decrypt_secret(value)


def native_pre_upgrade_passphrase() -> str:
    """Derive a stable local-only key for automatic native upgrade snapshots.

    Native installers must be able to protect an existing database before the
    first schema upgrade even when the household has not configured portable
    backup recovery yet. The derivation is domain-separated from every other
    use of the application master key and is intentionally limited to local
    pre-upgrade rollback snapshots. User-configured backup passphrases remain
    the portable disaster-recovery credential.
    """

    digest = hmac.new(
        master_key(),
        b"DoseHearth native pre-upgrade backup passphrase v1",
        hashlib.sha256,
    ).digest()
    encoded = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return f"dh-native-upgrade-v1-{encoded}"


def encode_master_key(key: bytes) -> str:
    """Return the canonical environment representation for setup tooling."""

    if len(key) != 32:
        raise ValueError("a DoseHearth master key must be 32 bytes")
    return base64.urlsafe_b64encode(key).decode("ascii")
