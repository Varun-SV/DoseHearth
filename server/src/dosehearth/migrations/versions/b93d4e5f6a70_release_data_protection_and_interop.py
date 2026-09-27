"""release data protection, verified backups, documents, sharing, and RLS

Revision ID: b93d4e5f6a70
Revises: a82f51c7d300
Create Date: 2026-08-21 21:30:00.000000
"""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

import dosehearth.db

revision: str = "b93d4e5f6a70"
down_revision: str | None = "a82f51c7d300"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DIRECTORY_TABLES = {
    "alembic_version",
    "login_attempts",
    "session_token_directory",
    "share_token_directory",
    "tenant_directory",
}
_ROLE_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_$-]{0,62}$")


def _backfill_tenants() -> None:
    connection = op.get_bind()
    households = sa.table(
        "households",
        sa.column("id", sa.Uuid()),
        sa.column("name", sa.Text()),
        sa.column("slug", sa.String()),
        sa.column("created_at", dosehearth.db.UtcDateTime()),
    )
    memberships = sa.table(
        "memberships",
        sa.column("household_id", sa.Uuid()),
        sa.column("account_id", sa.Uuid()),
    )
    accounts = sa.table(
        "accounts",
        sa.column("id", sa.Uuid()),
        sa.column("household_id", sa.Uuid()),
    )
    tenant_directory = sa.table(
        "tenant_directory",
        sa.column("household_id", sa.Uuid()),
        sa.column("slug", sa.String()),
        sa.column("created_at", dosehearth.db.UtcDateTime()),
    )

    household_rows = list(
        connection.execute(
            sa.select(households.c.id, households.c.name, households.c.created_at)
        ).mappings()
    )
    household_ids = [row["id"] for row in household_rows]
    for row in household_rows:
        base = re.sub(r"[^a-z0-9]+", "-", str(row["name"]).strip().lower()).strip("-")
        if len(base) < 3:
            base = "home"
        suffix = str(row["id"]).replace("-", "")[:8]
        slug = f"{base[:54].rstrip('-')}-{suffix}"
        connection.execute(
            households.update().where(households.c.id == row["id"]).values(slug=slug)
        )
        connection.execute(
            tenant_directory.insert().values(
                household_id=row["id"],
                slug=slug,
                created_at=row["created_at"] or datetime.now(UTC),
            )
        )

    account_ids = list(connection.scalars(sa.select(accounts.c.id)))
    for account_id in account_ids:
        owned_households = list(
            connection.scalars(
                sa.select(memberships.c.household_id)
                .where(memberships.c.account_id == account_id)
                .distinct()
            )
        )
        if len(owned_households) > 1:
            raise RuntimeError(
                "cannot migrate an account that belongs to multiple households; "
                "split the account before upgrading"
            )
        if owned_households:
            household_id = owned_households[0]
        elif len(household_ids) == 1:
            household_id = household_ids[0]
        else:
            raise RuntimeError(
                "cannot determine the household for an account without a membership"
            )
        connection.execute(
            accounts.update()
            .where(accounts.c.id == account_id)
            .values(household_id=household_id)
        )


def _backfill_session_directory() -> None:
    connection = op.get_bind()
    auth_sessions = sa.table(
        "auth_sessions",
        sa.column("id", sa.Uuid()),
        sa.column("household_id", sa.Uuid()),
        sa.column("token_hash", sa.String()),
        sa.column("expires_at", dosehearth.db.UtcDateTime()),
    )
    directory = sa.table(
        "session_token_directory",
        sa.column("token_hash", sa.String()),
        sa.column("household_id", sa.Uuid()),
        sa.column("auth_session_id", sa.Uuid()),
        sa.column("expires_at", dosehearth.db.UtcDateTime()),
    )
    for row in connection.execute(sa.select(auth_sessions)).mappings():
        connection.execute(
            directory.insert().values(
                token_hash=row["token_hash"],
                household_id=row["household_id"],
                auth_session_id=row["id"],
                expires_at=row["expires_at"],
            )
        )


def _upgrade_profile_grants() -> None:
    connection = op.get_bind()
    grants = sa.table(
        "profile_access_grants",
        sa.column("id", sa.Uuid()),
        sa.column("account_id", sa.Uuid()),
        sa.column("actions", sa.JSON()),
        sa.column("record_categories", sa.JSON()),
        sa.column("valid_from", dosehearth.db.UtcDateTime()),
    )
    memberships = sa.table(
        "memberships",
        sa.column("account_id", sa.Uuid()),
        sa.column("role", sa.String()),
    )
    now = datetime.now(UTC)
    for row in connection.execute(sa.select(grants.c.id, grants.c.account_id)).mappings():
        role = connection.scalar(
            sa.select(memberships.c.role).where(memberships.c.account_id == row["account_id"])
        )
        actions = ["view_schedule", "view_inventory", "view_documents"]
        if role == "caregiver":
            actions.insert(1, "log_dose")
        connection.execute(
            grants.update()
            .where(grants.c.id == row["id"])
            .values(
                actions=actions,
                record_categories=["medications", "doses", "inventory", "documents"],
                valid_from=now,
            )
        )


def _postgres_rls() -> None:
    connection = op.get_bind()
    if connection.dialect.name != "postgresql":
        return

    runtime_role = os.getenv("DOSEHEARTH_RUNTIME_DATABASE_ROLE", "").strip()
    backup_role = os.getenv("DOSEHEARTH_BACKUP_DATABASE_ROLE", "").strip()
    deployment_mode = os.getenv("DOSEHEARTH_DEPLOYMENT_MODE", "single_household")
    for variable, role in (
        ("DOSEHEARTH_RUNTIME_DATABASE_ROLE", runtime_role),
        ("DOSEHEARTH_BACKUP_DATABASE_ROLE", backup_role),
    ):
        if role and not _ROLE_PATTERN.fullmatch(role):
            raise RuntimeError(f"{variable} is not a valid PostgreSQL role")
    if deployment_mode == "multi_household" and not runtime_role:
        raise RuntimeError(
            "multi-household migration requires DOSEHEARTH_RUNTIME_DATABASE_ROLE"
        )

    inspector = sa.inspect(connection)
    table_names = inspector.get_table_names()
    scoped_tables: list[tuple[str, str]] = []
    for table_name in table_names:
        if table_name in _DIRECTORY_TABLES:
            continue
        columns = {column["name"] for column in inspector.get_columns(table_name)}
        if table_name == "households":
            scoped_tables.append((table_name, "id"))
        elif "household_id" in columns:
            scoped_tables.append((table_name, "household_id"))

    preparer = connection.dialect.identifier_preparer
    for table_name, tenant_column in scoped_tables:
        quoted_table = preparer.quote(table_name)
        quoted_column = preparer.quote(tenant_column)
        predicate = (
            f"{quoted_column} = "
            "NULLIF(current_setting('app.household_id', true), '')::uuid"
        )
        op.execute(sa.text(f"ALTER TABLE {quoted_table} ENABLE ROW LEVEL SECURITY"))
        op.execute(sa.text(f"DROP POLICY IF EXISTS household_isolation ON {quoted_table}"))
        op.execute(
            sa.text(
                f"CREATE POLICY household_isolation ON {quoted_table} "
                f"USING ({predicate}) WITH CHECK ({predicate})"
            )
        )
        if runtime_role:
            op.execute(sa.text(f"ALTER TABLE {quoted_table} FORCE ROW LEVEL SECURITY"))

    if runtime_role:
        quoted_role = preparer.quote(runtime_role)
        op.execute(sa.text(f"GRANT USAGE ON SCHEMA public TO {quoted_role}"))
        op.execute(
            sa.text(
                "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES "
                f"IN SCHEMA public TO {quoted_role}"
            )
        )
        op.execute(
            sa.text(
                "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public "
                f"TO {quoted_role}"
            )
        )
        op.execute(
            sa.text(
                "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
                "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES "
                f"TO {quoted_role}"
            )
        )
        op.execute(
            sa.text(
                "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
                f"GRANT USAGE, SELECT ON SEQUENCES TO {quoted_role}"
            )
        )
    if backup_role:
        quoted_backup_role = preparer.quote(backup_role)
        op.execute(sa.text(f"GRANT USAGE ON SCHEMA public TO {quoted_backup_role}"))
        op.execute(
            sa.text(
                f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {quoted_backup_role}"
            )
        )
        op.execute(
            sa.text(
                "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES "
                f"TO {quoted_backup_role}"
            )
        )


def upgrade() -> None:
    with op.batch_alter_table("households") as batch_op:
        batch_op.add_column(sa.Column("slug", sa.String(length=64), nullable=True))
    with op.batch_alter_table("accounts") as batch_op:
        batch_op.add_column(sa.Column("household_id", sa.Uuid(), nullable=True))
    with op.batch_alter_table("auth_sessions") as batch_op:
        batch_op.add_column(sa.Column("csrf_token_hash", sa.String(length=64), nullable=True))

    op.create_table(
        "tenant_directory",
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.String(length=64), nullable=False),
        sa.Column("created_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("household_id"),
        sa.UniqueConstraint("slug", name="tenant_directory_slug_key"),
    )
    _backfill_tenants()

    with op.batch_alter_table("households") as batch_op:
        batch_op.alter_column("slug", existing_type=sa.String(length=64), nullable=False)
        batch_op.create_unique_constraint("households_slug_key", ["slug"])

    account_unique_name: str | None = None
    for constraint in sa.inspect(op.get_bind()).get_unique_constraints("accounts"):
        if constraint.get("column_names") == ["login_name"]:
            account_unique_name = constraint.get("name")
            break
    naming_convention = {"uq": "uq_%(table_name)s_%(column_0_name)s"}
    with op.batch_alter_table("accounts", naming_convention=naming_convention) as batch_op:
        batch_op.alter_column("household_id", existing_type=sa.Uuid(), nullable=False)
        batch_op.create_foreign_key(
            "accounts_household_fkey",
            "households",
            ["household_id"],
            ["id"],
            ondelete="CASCADE",
        )
        batch_op.create_index("accounts_household_idx", ["household_id"])
        batch_op.create_unique_constraint(
            "accounts_household_login_name_key", ["household_id", "login_name"]
        )
        batch_op.drop_constraint(
            account_unique_name or "uq_accounts_login_name", type_="unique"
        )

    op.create_table(
        "session_token_directory",
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("auth_session_id", sa.Uuid(), nullable=False),
        sa.Column("expires_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("token_hash"),
        sa.UniqueConstraint(
            "auth_session_id", name="session_token_directory_auth_session_key"
        ),
    )
    _backfill_session_directory()

    with op.batch_alter_table("profile_access_grants") as batch_op:
        batch_op.add_column(sa.Column("actions", sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column("record_categories", sa.JSON(), nullable=True))
        batch_op.add_column(
            sa.Column("valid_from", dosehearth.db.UtcDateTime(), nullable=True)
        )
        batch_op.add_column(
            sa.Column("expires_at", dosehearth.db.UtcDateTime(), nullable=True)
        )
        batch_op.add_column(sa.Column("created_by", sa.Uuid(), nullable=True))
        batch_op.add_column(sa.Column("revoked_at", dosehearth.db.UtcDateTime(), nullable=True))
    _upgrade_profile_grants()
    with op.batch_alter_table("profile_access_grants") as batch_op:
        batch_op.alter_column("actions", existing_type=sa.JSON(), nullable=False)
        batch_op.alter_column("record_categories", existing_type=sa.JSON(), nullable=False)
        batch_op.alter_column(
            "valid_from", existing_type=dosehearth.db.UtcDateTime(), nullable=False
        )
        batch_op.create_foreign_key(
            "profile_access_grants_created_by_fkey",
            "accounts",
            ["created_by"],
            ["id"],
        )

    op.create_table(
        "documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("document_type", sa.String(length=48), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("media_type", sa.String(length=120), nullable=False),
        sa.Column("locale", sa.String(length=32), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("storage_key", sa.String(length=255), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.CheckConstraint(
            "document_type IN ('prescription', 'packaging_label', "
            "'discharge_instruction', 'lab_report', 'general_record', 'other')",
            name="documents_type_check",
        ),
        sa.CheckConstraint(
            "status IN ('uploaded', 'processing', 'needs_review', 'reviewed', "
            "'rejected', 'failed')",
            name="documents_status_check",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["accounts.id"]),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_id"], ["profiles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("household_id", "sha256", name="documents_household_hash_key"),
        sa.UniqueConstraint("storage_key", name="documents_storage_key_key"),
    )
    op.create_index(
        "documents_household_profile_idx", "documents", ["household_id", "profile_id"]
    )

    op.create_table(
        "ocr_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("engine", sa.String(length=64), nullable=False),
        sa.Column("engine_version", sa.String(length=120), nullable=False),
        sa.Column("model_id", sa.String(length=512), nullable=True),
        sa.Column("locale", sa.String(length=32), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("raw_text", sa.Text(), nullable=True),
        sa.Column("provenance", sa.JSON(), nullable=False),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("started_at", dosehearth.db.UtcDateTime(), nullable=True),
        sa.Column("completed_at", dosehearth.db.UtcDateTime(), nullable=True),
        sa.Column("created_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'succeeded', 'failed')",
            name="ocr_runs_status_check",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"], ["documents.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ocr_runs_household_document_idx", "ocr_runs", ["household_id", "document_id"]
    )

    op.create_table(
        "prescription_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("source_sha256", sa.String(length=64), nullable=False),
        sa.Column("reviewed_fields", sa.JSON(), nullable=False),
        sa.Column("approved_by", sa.Uuid(), nullable=True),
        sa.Column("approved_at", dosehearth.db.UtcDateTime(), nullable=True),
        sa.Column("activated_at", dosehearth.db.UtcDateTime(), nullable=True),
        sa.Column("created_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.CheckConstraint(
            "status IN ('draft', 'approved', 'activated', 'rejected')",
            name="prescription_versions_status_check",
        ),
        sa.ForeignKeyConstraint(["approved_by"], ["accounts.id"]),
        sa.ForeignKeyConstraint(
            ["document_id"], ["documents.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_id"], ["profiles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "household_id",
            "profile_id",
            "version_number",
            name="prescription_versions_profile_version_key",
        ),
    )
    op.create_index(
        "prescription_versions_household_profile_idx",
        "prescription_versions",
        ["household_id", "profile_id"],
    )

    with op.batch_alter_table("regimens") as batch_op:
        batch_op.add_column(sa.Column("prescription_version_id", sa.Uuid(), nullable=True))
        batch_op.create_foreign_key(
            "regimens_prescription_version_fkey",
            "prescription_versions",
            ["prescription_version_id"],
            ["id"],
        )

    op.create_table(
        "extracted_fields",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("ocr_run_id", sa.Uuid(), nullable=False),
        sa.Column("field_key", sa.String(length=120), nullable=False),
        sa.Column("raw_text", sa.Text(), nullable=False),
        sa.Column("candidate", sa.JSON(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("bounding_box", sa.JSON(), nullable=True),
        sa.Column("confidence", dosehearth.db.ExactDecimal(), nullable=True),
        sa.Column("model_id", sa.String(length=512), nullable=True),
        sa.Column("model_version", sa.String(length=120), nullable=True),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("review_status", sa.String(length=24), nullable=False),
        sa.Column("reviewed_value", sa.JSON(), nullable=True),
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", dosehearth.db.UtcDateTime(), nullable=True),
        sa.Column("created_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.CheckConstraint(
            "review_status IN ('pending', 'confirmed', 'corrected', 'rejected')",
            name="extracted_fields_review_status_check",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"], ["documents.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["ocr_run_id"], ["ocr_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["reviewed_by"], ["accounts.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "extracted_fields_household_document_idx",
        "extracted_fields",
        ["household_id", "document_id"],
    )

    op.create_table(
        "backup_settings",
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("interval_hours", sa.Integer(), nullable=False),
        sa.Column("retention_count", sa.Integer(), nullable=False),
        sa.Column("local_directory", sa.Text(), nullable=True),
        sa.Column("encryption_passphrase", sa.Text(), nullable=True),
        sa.Column("webdav_enabled", sa.Boolean(), nullable=False),
        sa.Column("webdav_url", sa.Text(), nullable=True),
        sa.Column("webdav_username", sa.Text(), nullable=True),
        sa.Column("webdav_password", sa.Text(), nullable=True),
        sa.Column("s3_enabled", sa.Boolean(), nullable=False),
        sa.Column("s3_endpoint", sa.Text(), nullable=True),
        sa.Column("s3_bucket", sa.String(length=255), nullable=True),
        sa.Column("s3_prefix", sa.String(length=512), nullable=False),
        sa.Column("s3_region", sa.String(length=64), nullable=False),
        sa.Column("s3_access_key", sa.Text(), nullable=True),
        sa.Column("s3_secret_key", sa.Text(), nullable=True),
        sa.Column("next_run_at", dosehearth.db.UtcDateTime(), nullable=True),
        sa.Column("last_run_at", dosehearth.db.UtcDateTime(), nullable=True),
        sa.Column("updated_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("household_id"),
    )

    op.create_table(
        "backup_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("backup_name", sa.String(length=255), nullable=True),
        sa.Column("local_path", sa.Text(), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=True),
        sa.Column("schema_revision", sa.String(length=64), nullable=True),
        sa.Column("destinations", sa.JSON(), nullable=False),
        sa.Column("restore_verified_at", dosehearth.db.UtcDateTime(), nullable=True),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("started_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.Column("completed_at", dosehearth.db.UtcDateTime(), nullable=True),
        sa.CheckConstraint(
            "kind IN ('manual', 'scheduled', 'pre_upgrade', 'restore_verification')",
            name="backup_runs_kind_check",
        ),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'failed')",
            name="backup_runs_status_check",
        ),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "backup_runs_household_started_idx", "backup_runs", ["household_id", "started_at"]
    )

    op.create_table(
        "operational_alerts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("summary", sa.String(length=500), nullable=False),
        sa.Column("source_type", sa.String(length=64), nullable=True),
        sa.Column("source_id", sa.Uuid(), nullable=True),
        sa.Column("acknowledged_by", sa.Uuid(), nullable=True),
        sa.Column("acknowledged_at", dosehearth.db.UtcDateTime(), nullable=True),
        sa.Column("resolved_at", dosehearth.db.UtcDateTime(), nullable=True),
        sa.Column("created_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.Column("updated_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.CheckConstraint(
            "status IN ('open', 'acknowledged', 'resolved')",
            name="operational_alerts_status_check",
        ),
        sa.ForeignKeyConstraint(["acknowledged_by"], ["accounts.id"]),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "operational_alerts_household_status_idx",
        "operational_alerts",
        ["household_id", "status"],
    )

    op.create_table(
        "share_grants",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("categories", sa.JSON(), nullable=False),
        sa.Column("projection", sa.JSON(), nullable=False),
        sa.Column("expires_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.Column("revoked_at", dosehearth.db.UtcDateTime(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.Column("last_accessed_at", dosehearth.db.UtcDateTime(), nullable=True),
        sa.CheckConstraint(
            "status IN ('active', 'revoked', 'expired')",
            name="share_grants_status_check",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["accounts.id"]),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_id"], ["profiles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash", name="share_grants_token_hash_key"),
    )
    op.create_index(
        "share_grants_household_profile_idx",
        "share_grants",
        ["household_id", "profile_id"],
    )
    op.create_table(
        "share_token_directory",
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("share_grant_id", sa.Uuid(), nullable=False),
        sa.Column("expires_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("token_hash"),
        sa.UniqueConstraint("share_grant_id", name="share_token_directory_grant_key"),
    )

    op.create_table(
        "interop_imports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("adapter", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("source_payload", sa.Text(), nullable=False),
        sa.Column("proposed_fields", sa.JSON(), nullable=False),
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", dosehearth.db.UtcDateTime(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", dosehearth.db.UtcDateTime(), nullable=False),
        sa.CheckConstraint(
            "status IN ('needs_review', 'reviewed', 'activated', 'rejected')",
            name="interop_imports_status_check",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["accounts.id"]),
        sa.ForeignKeyConstraint(["household_id"], ["households.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_id"], ["profiles.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["reviewed_by"], ["accounts.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "interop_imports_household_profile_idx",
        "interop_imports",
        ["household_id", "profile_id"],
    )

    _postgres_rls()


def _drop_postgres_rls() -> None:
    connection = op.get_bind()
    if connection.dialect.name != "postgresql":
        return
    preparer = connection.dialect.identifier_preparer
    for table_name in sa.inspect(connection).get_table_names():
        if table_name in _DIRECTORY_TABLES:
            continue
        columns = {
            column["name"] for column in sa.inspect(connection).get_columns(table_name)
        }
        if table_name != "households" and "household_id" not in columns:
            continue
        quoted = preparer.quote(table_name)
        op.execute(sa.text(f"DROP POLICY IF EXISTS household_isolation ON {quoted}"))
        op.execute(sa.text(f"ALTER TABLE {quoted} DISABLE ROW LEVEL SECURITY"))


def downgrade() -> None:
    _drop_postgres_rls()
    op.drop_index("interop_imports_household_profile_idx", table_name="interop_imports")
    op.drop_table("interop_imports")
    op.drop_table("share_token_directory")
    op.drop_index("share_grants_household_profile_idx", table_name="share_grants")
    op.drop_table("share_grants")
    op.drop_index(
        "operational_alerts_household_status_idx", table_name="operational_alerts"
    )
    op.drop_table("operational_alerts")
    op.drop_index("backup_runs_household_started_idx", table_name="backup_runs")
    op.drop_table("backup_runs")
    op.drop_table("backup_settings")
    op.drop_index(
        "extracted_fields_household_document_idx", table_name="extracted_fields"
    )
    op.drop_table("extracted_fields")
    with op.batch_alter_table("regimens") as batch_op:
        batch_op.drop_constraint("regimens_prescription_version_fkey", type_="foreignkey")
        batch_op.drop_column("prescription_version_id")
    op.drop_index(
        "prescription_versions_household_profile_idx",
        table_name="prescription_versions",
    )
    op.drop_table("prescription_versions")
    op.drop_index("ocr_runs_household_document_idx", table_name="ocr_runs")
    op.drop_table("ocr_runs")
    op.drop_index("documents_household_profile_idx", table_name="documents")
    op.drop_table("documents")
    with op.batch_alter_table("profile_access_grants") as batch_op:
        batch_op.drop_constraint(
            "profile_access_grants_created_by_fkey", type_="foreignkey"
        )
        batch_op.drop_column("revoked_at")
        batch_op.drop_column("created_by")
        batch_op.drop_column("expires_at")
        batch_op.drop_column("valid_from")
        batch_op.drop_column("record_categories")
        batch_op.drop_column("actions")
    op.drop_table("session_token_directory")
    naming_convention = {"uq": "uq_%(table_name)s_%(column_0_name)s"}
    with op.batch_alter_table("accounts", naming_convention=naming_convention) as batch_op:
        batch_op.create_unique_constraint("uq_accounts_login_name", ["login_name"])
        batch_op.drop_constraint("accounts_household_login_name_key", type_="unique")
        batch_op.drop_index("accounts_household_idx")
        batch_op.drop_constraint("accounts_household_fkey", type_="foreignkey")
        batch_op.drop_column("household_id")
    op.drop_table("tenant_directory")
    with op.batch_alter_table("auth_sessions") as batch_op:
        batch_op.drop_column("csrf_token_hash")
    with op.batch_alter_table("households") as batch_op:
        batch_op.drop_constraint("households_slug_key", type_="unique")
        batch_op.drop_column("slug")
