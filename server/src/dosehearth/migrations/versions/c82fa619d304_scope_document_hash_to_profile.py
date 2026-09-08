"""Scope duplicate documents to their owning profile.

Revision ID: c82fa619d304
Revises: b49d78fc19c3
"""

import sqlalchemy as sa
from alembic import op

revision = "c82fa619d304"
down_revision = "b49d78fc19c3"
branch_labels = None
depends_on = None


def _replace_constraint(old: str, new: str, columns: list[str]) -> None:
    connection = op.get_bind()

    def replace() -> None:
        with op.batch_alter_table("documents") as batch:
            batch.drop_constraint(old, type_="unique")
            batch.create_unique_constraint(new, columns)

    if connection.dialect.name != "sqlite":
        replace()
        return

    # SQLite must rebuild this parent table. Disable FK enforcement outside
    # a transaction so DROP TABLE cannot cascade into OCR/review records, and
    # keep the rebuild atomic before restoring the connection's prior setting.
    with op.get_context().autocommit_block():
        foreign_keys = connection.exec_driver_sql("PRAGMA foreign_keys").scalar()
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        connection.exec_driver_sql("BEGIN")
        try:
            replace()
            connection.exec_driver_sql("COMMIT")
        except Exception:
            connection.exec_driver_sql("ROLLBACK")
            raise
        finally:
            connection.exec_driver_sql(f"PRAGMA foreign_keys={int(bool(foreign_keys))}")


def upgrade() -> None:
    _replace_constraint(
        "documents_household_hash_key", "documents_profile_hash_key",
        ["household_id", "profile_id", "sha256"],
    )


def downgrade() -> None:
    duplicate = op.get_bind().execute(sa.text(
        "SELECT 1 FROM documents GROUP BY household_id, sha256 HAVING COUNT(*) > 1 LIMIT 1"
    )).first()
    if duplicate is not None:
        raise RuntimeError(
            "Cannot downgrade: identical documents belong to different profiles. "
            "The older schema cannot preserve those records."
        )
    _replace_constraint(
        "documents_profile_hash_key", "documents_household_hash_key", ["household_id", "sha256"],
    )
