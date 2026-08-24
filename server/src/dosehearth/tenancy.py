"""PostgreSQL multi-household deployment and RLS startup verification."""

from __future__ import annotations

import os

from sqlalchemy import Engine, text

DIRECTORY_TABLES = frozenset(
    {
        "tenant_directory",
        "session_token_directory",
        "share_token_directory",
        "login_attempts",
        "alembic_version",
    }
)


def deployment_mode() -> str:
    mode = os.getenv("DOSEHEARTH_DEPLOYMENT_MODE", "single_household")
    if mode not in {"single_household", "multi_household"}:
        raise RuntimeError("DOSEHEARTH_DEPLOYMENT_MODE must be single_household or multi_household")
    return mode


def _postgres_role(engine: Engine) -> tuple[str, bool, bool]:
    with engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT current_user, r.rolsuper, r.rolbypassrls "
                "FROM pg_roles r WHERE r.rolname = current_user"
            )
        ).one()
    return str(row[0]), bool(row[1]), bool(row[2])


def verify_runtime_tenant_isolation(runtime_engine: Engine, migration_engine: Engine) -> None:
    """Fail startup unless the selected storage profile is actually enforceable."""

    mode = deployment_mode()
    if mode == "single_household":
        return
    if runtime_engine.dialect.name != "postgresql":
        raise RuntimeError("multi_household mode requires PostgreSQL; SQLite is single-household")
    if migration_engine.dialect.name != "postgresql":
        raise RuntimeError("multi_household migration connection must use PostgreSQL")

    runtime_role, is_superuser, bypasses_rls = _postgres_role(runtime_engine)
    migration_role, _, _ = _postgres_role(migration_engine)
    expected_runtime_role = os.getenv("DOSEHEARTH_RUNTIME_DATABASE_ROLE", "").strip()
    if expected_runtime_role and runtime_role != expected_runtime_role:
        raise RuntimeError(
            "runtime database connection role does not match "
            "DOSEHEARTH_RUNTIME_DATABASE_ROLE"
        )
    if runtime_role == migration_role:
        raise RuntimeError(
            "multi_household mode requires different runtime and migration database roles"
        )
    if is_superuser or bypasses_rls:
        raise RuntimeError(
            "the DoseHearth runtime database role must be NOSUPERUSER and NOBYPASSRLS"
        )

    with runtime_engine.connect() as connection:
        owned = (
            connection.execute(
                text(
                    "SELECT c.relname FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = current_schema() AND c.relkind = 'r' "
                    "AND pg_get_userbyid(c.relowner) = current_user "
                    "AND c.relname NOT IN ('alembic_version')"
                )
            )
            .scalars()
            .all()
        )
        if owned:
            raise RuntimeError(
                "the runtime role owns application tables and could disable tenant isolation: "
                + ", ".join(sorted(str(item) for item in owned))
            )
        missing = (
            connection.execute(
                text(
                    "SELECT c.relname FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = current_schema() AND c.relkind = 'r' "
                    "AND (c.relname = 'households' OR EXISTS ("
                    "  SELECT 1 FROM information_schema.columns x "
                    "  WHERE x.table_schema = n.nspname AND x.table_name = c.relname "
                    "  AND x.column_name = 'household_id'"
                    ")) AND c.relname <> ALL(:directory_tables) "
                    "AND (NOT c.relrowsecurity OR NOT c.relforcerowsecurity OR NOT EXISTS ("
                    "  SELECT 1 FROM pg_policies p WHERE p.schemaname = n.nspname "
                    "  AND p.tablename = c.relname AND p.policyname = 'household_isolation'"
                    "))"
                ),
                {"directory_tables": sorted(DIRECTORY_TABLES)},
            )
            .scalars()
            .all()
        )
        if missing:
            raise RuntimeError(
                "PostgreSQL tenant policies are absent or not forced for: "
                + ", ".join(sorted(str(item) for item in missing))
            )

        # A missing tenant context must see no protected rows. This catches a
        # permissive policy even when its name and table flags look correct.
        visible_without_context = connection.execute(
            text("SELECT count(*) FROM households")
        ).scalar_one()
        if int(visible_without_context) != 0:
            raise RuntimeError("runtime role can read household rows without a tenant context")
