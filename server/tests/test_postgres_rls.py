from __future__ import annotations

import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from dosehearth.migrate import ensure_current
from dosehearth.tenancy import verify_runtime_tenant_isolation

RUNTIME_URL = os.getenv("DOSEHEARTH_TEST_RUNTIME_DATABASE_URL", "")
MIGRATION_URL = os.getenv("DOSEHEARTH_TEST_MIGRATION_DATABASE_URL", "")

pytestmark = pytest.mark.skipif(
    not (RUNTIME_URL and MIGRATION_URL),
    reason="PostgreSQL RLS test roles are not configured",
)


def _insert_tenant(connection, household_id, slug: str) -> None:
    connection.execute(
        text(
            "INSERT INTO households "
            "(id, slug, name, default_locale, default_timezone, push_relay_enabled, created_at) "
            "VALUES (:id, :slug, :name, 'en', 'UTC', false, :created_at)"
        ),
        {
            "id": household_id,
            "slug": slug,
            "name": slug.title(),
            "created_at": datetime.now(UTC),
        },
    )
    connection.execute(
        text(
            "INSERT INTO tenant_directory (household_id, slug, created_at) "
            "VALUES (:id, :slug, :created_at)"
        ),
        {"id": household_id, "slug": slug, "created_at": datetime.now(UTC)},
    )


def test_postgres_runtime_role_is_forced_through_tenant_rls() -> None:
    runtime = create_engine(RUNTIME_URL, pool_pre_ping=True)
    migration = create_engine(MIGRATION_URL, pool_pre_ping=True)
    first = uuid4()
    second = uuid4()
    try:
        ensure_current(migration)
        with migration.begin() as connection:
            _insert_tenant(connection, first, f"first-{first.hex[:8]}")
            _insert_tenant(connection, second, f"second-{second.hex[:8]}")

        verify_runtime_tenant_isolation(runtime, migration)
        with runtime.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM households")).scalar_one() == 0
            assert (
                connection.execute(text("SELECT count(*) FROM tenant_directory")).scalar_one()
                == 2
            )

        with runtime.begin() as connection:
            connection.execute(
                text("SELECT set_config('app.household_id', :tenant, true)"),
                {"tenant": str(first)},
            )
            visible = connection.execute(text("SELECT id FROM households")).scalars().all()
            assert visible == [first]
            assert (
                connection.execute(
                    text("SELECT count(*) FROM households WHERE id = :other"),
                    {"other": second},
                ).scalar_one()
                == 0
            )

        with pytest.raises(DBAPIError), runtime.begin() as connection:
            connection.execute(
                text("SELECT set_config('app.household_id', :tenant, true)"),
                {"tenant": str(first)},
            )
            connection.execute(
                text(
                    "INSERT INTO households "
                    "(id, slug, name, default_locale, default_timezone, "
                    "push_relay_enabled, created_at) "
                    "VALUES (:id, :slug, 'Blocked', 'en', 'UTC', false, :created_at)"
                ),
                {
                    "id": uuid4(),
                    "slug": f"blocked-{uuid4().hex[:8]}",
                    "created_at": datetime.now(UTC),
                },
            )

        with runtime.connect() as connection:
            role = connection.execute(
                text(
                    "SELECT rolsuper, rolbypassrls FROM pg_roles "
                    "WHERE rolname = current_user"
                )
            ).one()
            assert role == (False, False)
    finally:
        with migration.begin() as connection:
            connection.execute(
                text("DELETE FROM tenant_directory WHERE household_id IN (:first, :second)"),
                {"first": first, "second": second},
            )
            connection.execute(
                text("DELETE FROM households WHERE id IN (:first, :second)"),
                {"first": first, "second": second},
            )
        runtime.dispose()
        migration.dispose()
