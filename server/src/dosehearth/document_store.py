"""Encrypted immutable document storage outside the relational database."""

from __future__ import annotations

import hashlib
import os
import secrets
from pathlib import Path
from uuid import UUID

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from dosehearth.secrets import master_key

MAGIC = b"DHDOC1\x00"
ALLOWED_MEDIA_TYPES = frozenset(
    {
        "application/pdf",
        "image/jpeg",
        "image/png",
        "image/heic",
        "image/heif",
        "image/tiff",
        "text/plain",
    }
)


class DocumentStorageError(RuntimeError):
    pass


def document_root() -> Path:
    configured = os.getenv("DOSEHEARTH_DOCUMENT_DIR")
    if configured:
        return Path(configured).expanduser()
    state = os.getenv("DOSEHEARTH_STATE_DIR") or os.getenv("DOSEHEARTH_DATA_DIR")
    if state:
        return Path(state).expanduser() / "documents"
    return Path.home() / ".local/share/dosehearth/documents"


def maximum_document_bytes() -> int:
    megabytes = int(os.getenv("DOSEHEARTH_MAX_DOCUMENT_MB", "25"))
    if megabytes < 1 or megabytes > 250:
        raise DocumentStorageError("DOSEHEARTH_MAX_DOCUMENT_MB must be between 1 and 250")
    return megabytes * 1024 * 1024


def validate_upload(data: bytes, media_type: str) -> None:
    if not data:
        raise DocumentStorageError("document is empty")
    if len(data) > maximum_document_bytes():
        raise DocumentStorageError("document exceeds the configured upload limit")
    if media_type.lower() not in ALLOWED_MEDIA_TYPES:
        raise DocumentStorageError("unsupported document media type")
    signatures = {
        "application/pdf": data.startswith(b"%PDF-"),
        "image/jpeg": data.startswith(b"\xff\xd8\xff"),
        "image/png": data.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/tiff": data.startswith((b"II*\x00", b"MM\x00*")),
    }
    expected = signatures.get(media_type.lower())
    if expected is False:
        raise DocumentStorageError("document bytes do not match the declared media type")


def _document_key(source_master_key: bytes | None = None) -> bytes:
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=b"DoseHearth document storage v1",
    ).derive(source_master_key or master_key())


def _aad(household_id: UUID, document_id: UUID, digest: str) -> bytes:
    return f"{household_id}:{document_id}:{digest}".encode("ascii")


def storage_key(household_id: UUID, document_id: UUID) -> str:
    return f"{household_id}/{document_id}.dhdoc"


def store_document(
    household_id: UUID,
    document_id: UUID,
    data: bytes,
    *,
    digest: str,
) -> str:
    expected = hashlib.sha256(data).hexdigest()
    if not secrets.compare_digest(expected, digest):
        raise DocumentStorageError("document digest does not match its content")
    relative = storage_key(household_id, document_id)
    target = document_root() / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    nonce = secrets.token_bytes(12)
    ciphertext = AESGCM(_document_key()).encrypt(
        nonce, data, _aad(household_id, document_id, digest)
    )
    temporary = target.with_name(f".{target.name}.{secrets.token_hex(8)}.tmp")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(MAGIC + nonce + ciphertext)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return relative


def read_document(
    household_id: UUID,
    document_id: UUID,
    *,
    digest: str,
    relative_key: str,
) -> bytes:
    expected_key = storage_key(household_id, document_id)
    if relative_key != expected_key:
        raise DocumentStorageError("document storage key is invalid")
    target = document_root() / expected_key
    try:
        payload = target.read_bytes()
    except OSError as exc:
        raise DocumentStorageError("document bytes are unavailable") from exc
    if not payload.startswith(MAGIC) or len(payload) <= len(MAGIC) + 12:
        raise DocumentStorageError("document storage envelope is invalid")
    return decrypt_document_envelope(
        payload,
        household_id=household_id,
        document_id=document_id,
        digest=digest,
    )


def decrypt_document_envelope(
    payload: bytes,
    *,
    household_id: UUID,
    document_id: UUID,
    digest: str,
    source_master_key: bytes | None = None,
) -> bytes:
    """Authenticate an archived document against its database identity."""

    if not payload.startswith(MAGIC) or len(payload) <= len(MAGIC) + 12:
        raise DocumentStorageError("document storage envelope is invalid")
    offset = len(MAGIC)
    try:
        clear = AESGCM(_document_key(source_master_key)).decrypt(
            payload[offset : offset + 12],
            payload[offset + 12 :],
            _aad(household_id, document_id, digest),
        )
    except Exception as exc:
        raise DocumentStorageError("document authentication failed") from exc
    if not secrets.compare_digest(hashlib.sha256(clear).hexdigest(), digest):
        raise DocumentStorageError("document digest verification failed")
    return clear


def delete_document(relative_key: str) -> None:
    """Remove an orphan created before a failed database transaction."""

    root = document_root().resolve()
    target = (root / relative_key).resolve()
    if root not in target.parents:
        raise DocumentStorageError("document storage key is invalid")
    target.unlink(missing_ok=True)
