"""Password hashing and session-token primitives.

Uses ``hashlib.scrypt`` from the standard library rather than adding a hashing
dependency. scrypt is memory-hard and is an appropriate password KDF; the
parameters below follow the interactive-login profile from RFC 7914.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

# n=2**15, r=8, p=1 costs roughly 32 MiB per verification, which is a
# reasonable ceiling for a household server that may run on a small NAS or
# single-board computer.
_SCRYPT_N = 2**15
_SCRYPT_R = 8
_SCRYPT_P = 1
_SALT_BYTES = 16
_KEY_BYTES = 32
_TOKEN_BYTES = 32

_PREFIX = "scrypt"


def hash_password(password: str) -> str:
    """Return an encoded ``scrypt$n$r$p$salt$key`` digest."""

    if not password:
        raise ValueError("password cannot be empty")
    salt = secrets.token_bytes(_SALT_BYTES)
    key = _derive(password, salt, _SCRYPT_N, _SCRYPT_R, _SCRYPT_P)
    return "$".join(
        [_PREFIX, str(_SCRYPT_N), str(_SCRYPT_R), str(_SCRYPT_P), salt.hex(), key.hex()]
    )


def verify_password(password: str, encoded: str) -> bool:
    """Constant-time verification. Returns False for malformed digests rather
    than raising, so a corrupt row cannot be distinguished by timing or by an
    error response."""

    try:
        prefix, n_raw, r_raw, p_raw, salt_hex, key_hex = encoded.split("$")
        if prefix != _PREFIX:
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(key_hex)
        candidate = _derive(password, salt, int(n_raw), int(r_raw), int(p_raw))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(candidate, expected)


def _derive(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=n,
        r=r,
        p=p,
        dklen=_KEY_BYTES,
        maxmem=_maxmem(n, r, p),
    )


def _maxmem(n: int, r: int, p: int) -> int:
    # CPython enforces an OpenSSL memory ceiling that defaults below what these
    # parameters need; compute it explicitly with headroom.
    return 128 * n * r * p + (1 << 21)


def generate_session_token() -> str:
    """A URL-safe opaque token. Never stored; only its hash is persisted."""

    return secrets.token_urlsafe(_TOKEN_BYTES)


def hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
