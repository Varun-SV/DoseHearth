"""Migrations must stay in step with the models.

A household server upgrades itself in place. If a migration ever drifts from
the models, the next release either crashes on boot or silently serves a schema
that cannot hold what the code writes. This compares a migrated database
against one built directly from the models and fails on any difference.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect

from dosehearth import migrate
from dosehearth.db import Base, create_db_engine
from dosehearth.migrate import current_revision, head_revision, upgrade_to_head

IGNORED_TABLES = {"alembic_version"}


def _describe(engine) -> dict[str, dict[str, object]]:
    inspector = inspect(engine)
    described: dict[str, dict[str, object]] = {}
    for table in sorted(inspector.get_table_names()):
        if table in IGNORED_TABLES:
            continue
        described[table] = {
            "columns": {
                column["name"]: {
                    # str() because the migrated and declared types are
                    # different objects that render identically.
                    "type": str(column["type"]),
                    "nullable": bool(column["nullable"]),
                }
                for column in inspector.get_columns(table)
            },
            "primary_key": sorted(inspector.get_pk_constraint(table)["constrained_columns"]),
            "indexes": sorted(
                (index["name"], tuple(index["column_names"]), bool(index["unique"]))
                for index in inspector.get_indexes(table)
            ),
            "unique_constraints": sorted(
                (constraint["name"], tuple(sorted(constraint["column_names"])))
                for constraint in inspector.get_unique_constraints(table)
            ),
            "foreign_keys": sorted(
                (
                    tuple(sorted(key["constrained_columns"])),
                    key["referred_table"],
                    tuple(sorted(key["referred_columns"])),
                )
                for key in inspector.get_foreign_keys(table)
            ),
        }
    return described


@pytest.fixture()
def migrated(tmp_path: Path):
    url = f"sqlite+pysqlite:///{tmp_path / 'migrated.sqlite3'}"
    upgrade_to_head(url)
    engine = create_engine(url)
    yield engine
    engine.dispose()


@pytest.fixture()
def declared(tmp_path: Path):
    engine = create_db_engine(f"sqlite+pysqlite:///{tmp_path / 'declared.sqlite3'}")
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


def test_migrations_produce_the_schema_the_models_declare(migrated, declared) -> None:
    from_migrations = _describe(migrated)
    from_models = _describe(declared)

    assert set(from_migrations) == set(from_models), (
        "tables differ between migrations and models; "
        "generate a revision with `alembic revision --autogenerate`"
    )
    for table in sorted(from_models):
        assert from_migrations[table] == from_models[table], f"schema drift in {table!r}"


def test_every_household_scoped_table_is_migrated(migrated) -> None:
    """The tables carrying household data must all exist after a migration."""

    tables = set(inspect(migrated).get_table_names())
    for expected in (
        "households",
        "accounts",
        "memberships",
        "auth_sessions",
        "login_attempts",
        "profiles",
        "medications",
        "regimens",
        "stock_lots",
        "dose_events",
        "inventory_transactions",
        "audit_events",
    ):
        assert expected in tables, expected


def test_upgrade_is_idempotent(tmp_path: Path) -> None:
    url = f"sqlite+pysqlite:///{tmp_path / 'twice.sqlite3'}"
    upgrade_to_head(url)
    upgrade_to_head(url)
    engine = create_engine(url)
    try:
        assert current_revision(engine) == head_revision()
    finally:
        engine.dispose()


def test_there_is_exactly_one_head(tmp_path: Path) -> None:
    """Two heads mean two contributors branched the migration history, and an
    upgrade would pick one arbitrarily."""

    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(migrate.alembic_config("sqlite://"))
    assert len(script.get_heads()) == 1, script.get_heads()


def test_migrations_ship_inside_the_package() -> None:
    """The native single-file build and the wheel both need these files; if
    they live outside the package they are silently missing at runtime."""

    assert (migrate.MIGRATIONS_DIR / "env.py").is_file()
    assert list((migrate.MIGRATIONS_DIR / "versions").glob("*.py"))
