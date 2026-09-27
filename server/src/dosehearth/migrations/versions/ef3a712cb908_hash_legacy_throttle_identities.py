"""Hash readable identities already stored in the sign-in throttle.

Revision ID: ef3a712cb908
Revises: d91e8b5f7a20
"""

from __future__ import annotations

import hashlib
import hmac
import re

import sqlalchemy as sa
from alembic import op

from dosehearth.secrets import master_key

revision = "ef3a712cb908"
down_revision = "d91e8b5f7a20"
branch_labels = None
depends_on = None

_DIGEST = re.compile(r"^[0-9a-f]{64}$")


def _identity_key(kind: str, value: str, scope: str) -> str:
    payload = f"DoseHearth throttle v1\0{kind}\0{scope}\0{value}".encode()
    return hmac.new(master_key(), payload, hashlib.sha256).hexdigest()


def upgrade() -> None:
    attempts = sa.table(
        "login_attempts",
        sa.column("id", sa.Uuid()),
        sa.column("login_name", sa.String()),
        sa.column("client_ip", sa.String()),
    )
    connection = op.get_bind()
    rows = connection.execute(
        sa.select(attempts.c.id, attempts.c.login_name, attempts.c.client_ip)
    ).mappings().all()
    for row in rows:
        login_name = str(row["login_name"])
        client_ip = str(row["client_ip"]) if row["client_ip"] is not None else None
        # Builds containing the privacy fix could have been exercised before
        # this follow-up migration was installed. Preserve their already-
        # hashed rows rather than hashing those digests a second time.
        hashed_login = (
            login_name
            if _DIGEST.fullmatch(login_name)
            else _identity_key("login", login_name, "single-household")
        )
        hashed_ip = (
            client_ip
            if client_ip is None or _DIGEST.fullmatch(client_ip)
            else _identity_key("address", client_ip, "installation")
        )
        if hashed_login != login_name or hashed_ip != client_ip:
            connection.execute(
                attempts.update()
                .where(attempts.c.id == row["id"])
                .values(login_name=hashed_login, client_ip=hashed_ip)
            )


def downgrade() -> None:
    # Keyed digests are deliberately non-reversible. Older application code
    # can retain and prune these rows safely; it merely will not match them.
    pass
