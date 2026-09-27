"""Migrations must stay in step with the models.

A household server upgrades itself in place. If a migration ever drifts from
the models, the next release either crashes on boot or silently serves a schema
that cannot hold what the code writes. This compares a migrated database
against one built directly from the models and fails on any difference.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from sqlalchemy import create_engine, inspect, text

from dosehearth import migrate, throttle
from dosehearth.db import Base, create_db_engine
from dosehearth.migrate import current_revision, ensure_current, head_revision, upgrade_to_head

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
        "ai_settings",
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


def test_document_scope_migration_preserves_references_and_refuses_lossy_downgrade() -> None:
    engine = create_db_engine("sqlite://")
    metadata = sa.MetaData()
    documents = sa.Table(
        "documents",
        metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("household_id", sa.Integer, nullable=False),
        sa.Column("profile_id", sa.Integer, nullable=False),
        sa.Column("sha256", sa.String, nullable=False),
        sa.UniqueConstraint("household_id", "sha256", name="documents_household_hash_key"),
    )
    references = sa.Table(
        "document_references",
        metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("document_id", sa.ForeignKey("documents.id", ondelete="CASCADE")),
    )
    metadata.create_all(engine)
    with engine.connect() as connection:
        config = migrate.alembic_config(connection=connection)
        command.stamp(config, "b49d78fc19c3")
        connection.execute(
            documents.insert().values(
                id=1,
                household_id=1,
                profile_id=1,
                sha256="same-document",
            )
        )
        connection.execute(references.insert().values(id=1, document_id=1))
        connection.commit()
        command.upgrade(config, "c82fa619d304")
        connection.commit()
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        assert connection.execute(sa.select(references.c.document_id)).all() == [(1,)]
        connection.execute(
            documents.insert().values(
                id=2,
                household_id=1,
                profile_id=2,
                sha256="same-document",
            )
        )
        connection.commit()
        with pytest.raises(sa.exc.IntegrityError), connection.begin_nested():
            connection.execute(
                documents.insert().values(
                    id=3,
                    household_id=1,
                    profile_id=2,
                    sha256="same-document",
                )
            )
        connection.commit()
        with pytest.raises(RuntimeError, match="Cannot downgrade"):
            command.downgrade(config, "b49d78fc19c3")
        connection.rollback()
        assert connection.execute(sa.select(documents.c.id).order_by(documents.c.id)).all() == [
            (1,),
            (2,),
        ]
        connection.execute(documents.delete().where(documents.c.id == 2))
        connection.commit()
        command.downgrade(config, "b49d78fc19c3")
        connection.commit()
        assert connection.execute(sa.select(references.c.document_id)).all() == [(1,)]
        assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
    engine.dispose()


def test_push_session_migration_disables_unattributed_legacy_handles(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'push-session.sqlite3'}")
    with engine.connect() as connection:
        config = migrate.alembic_config(connection=connection)
        command.upgrade(config, "c82fa619d304")
        connection.execute(
            text(
                "INSERT INTO push_subscriptions "
                "(id, household_id, account_id, device_id, platform, opaque_handle, enabled, "
                "created_at, updated_at) VALUES "
                "(:id, :household_id, :account_id, :device_id, 'ios', :handle, 1, :now, :now)"
            ),
            {
                "id": "11111111111111111111111111111111",
                "household_id": "22222222222222222222222222222222",
                "account_id": "33333333333333333333333333333333",
                "device_id": "44444444444444444444444444444444",
                "handle": "legacy-opaque-subscription-handle",
                "now": "2026-01-01T00:00:00+00:00",
            },
        )
        connection.commit()

        command.upgrade(config, "head")
        connection.commit()
        migrated = connection.execute(
            text("SELECT auth_session_id, enabled FROM push_subscriptions")
        ).one()
        assert migrated.auth_session_id is None
        assert migrated.enabled == 0

        command.downgrade(config, "c82fa619d304")
        connection.commit()
        columns = {item["name"] for item in inspect(connection).get_columns("push_subscriptions")}
        assert "auth_session_id" not in columns
    engine.dispose()


def test_throttle_identity_migration_preserves_lockout_keys_without_readable_pii(
    tmp_path: Path,
) -> None:
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'throttle-pii.sqlite3'}")
    with engine.connect() as connection:
        config = migrate.alembic_config(connection=connection)
        command.upgrade(config, "d91e8b5f7a20")
        for index in range(3):
            connection.execute(
                text(
                    "INSERT INTO login_attempts "
                    "(id, login_name, client_ip, successful, occurred_at) VALUES "
                    "(:id, 'manager', '203.0.113.8', 0, :occurred_at)"
                ),
                {
                    "id": f"{index + 1:032x}",
                    "occurred_at": "2026-09-10T12:00:00+00:00",
                },
            )
        connection.commit()

        command.upgrade(config, "head")
        connection.commit()
        migrated = connection.execute(
            text("SELECT DISTINCT login_name, client_ip FROM login_attempts")
        ).one()

        assert migrated.login_name == throttle._identity_key(
            "login", "manager", "single-household"
        )
        assert migrated.client_ip == throttle._identity_key("address", "203.0.113.8")
        assert "manager" not in migrated.login_name
        assert "203.0.113.8" not in migrated.client_ip


def test_a_url_encoded_credential_does_not_break_config(tmp_path: Path) -> None:
    """`%` is ConfigParser's interpolation character; a URL-encoded password
    (`%40` for `@`, say) must not reach it unescaped, or building the config
    raises before any migration runs on an otherwise valid database URL.
    ConfigParser reverses the `%%` escaping on read, so the round-trip
    returns the original URL rather than the escaped form stored inside it.
    """

    url = f"sqlite+pysqlite:///{tmp_path / 'percent.sqlite3'}?password=fake%40pass"
    config = migrate.alembic_config(url)  # raises before this fix
    assert config.get_main_option("sqlalchemy.url") == url


def test_a_pre_alembic_database_is_adopted_not_replayed(tmp_path: Path) -> None:
    """A database built by the old create_all() startup path has the original
    twelve tables but no alembic_version row. Replaying the first revision
    against it would try to CREATE TABLE accounts a second time and fail,
    leaving an existing household unable to start after upgrading."""

    url = f"sqlite+pysqlite:///{tmp_path / 'legacy.sqlite3'}"
    engine = create_db_engine(url)
    try:
        # Build exactly the schema a pre-Alembic create_all() produced (the
        # baseline revision) and then remove Alembic's own bookkeeping table,
        # since a database create_all() built never had one in the first
        # place — that absence is what marks it as legacy.
        command.upgrade(migrate.alembic_config(url), migrate.LEGACY_BASELINE_REVISION)
        with engine.begin() as connection:
            connection.execute(text("DROP TABLE alembic_version"))
        assert current_revision(engine) is None

        result = ensure_current(engine)

        assert result == head_revision()
        assert current_revision(engine) == head_revision()
        inspector = inspect(engine)
        accounts_columns = {c["name"] for c in inspector.get_columns("accounts")}
        assert "password_reset_required" in accounts_columns
        assert "login_attempts" in inspector.get_table_names()
    finally:
        engine.dispose()


def test_a_partial_legacy_schema_fails_closed(tmp_path: Path) -> None:
    """An interrupted create_all() on an old install could leave some but not
    all of the pre-Alembic tables. Guessing which state it's in risks
    silently starting against a database missing tables the code writes to;
    refusing is the only safe option."""

    url = f"sqlite+pysqlite:///{tmp_path / 'partial.sqlite3'}"
    engine = create_db_engine(url)
    try:
        Base.metadata.tables["households"].create(engine)
        Base.metadata.tables["accounts"].create(engine)
        assert current_revision(engine) is None

        with pytest.raises(RuntimeError, match="interrupted"):
            ensure_current(engine)
    finally:
        engine.dispose()


def test_verify_current_accepts_a_database_already_at_head(tmp_path: Path) -> None:
    url = f"sqlite+pysqlite:///{tmp_path / 'verified.sqlite3'}"
    engine = create_db_engine(url)
    try:
        ensure_current(engine)
        assert migrate.verify_current(engine) == head_revision()
    finally:
        engine.dispose()


def test_verify_current_refuses_a_stale_database(tmp_path: Path) -> None:
    """DOSEHEARTH_AUTO_MIGRATE=false must disable the upgrade, not the
    check — otherwise a stale database starts serving requests that fail on
    missing tables or columns instead of the server refusing to start."""

    url = f"sqlite+pysqlite:///{tmp_path / 'stale.sqlite3'}"
    engine = create_db_engine(url)
    try:
        with pytest.raises(RuntimeError, match="not head"):
            migrate.verify_current(engine)
    finally:
        engine.dispose()


def test_ensure_current_migrates_the_engine_it_is_given(tmp_path: Path) -> None:
    """A caller-supplied engine must be the one that gets migrated, not
    whatever DOSEHEARTH_DATABASE_URL happens to resolve to ambiently."""

    url = f"sqlite+pysqlite:///{tmp_path / 'selected.sqlite3'}"
    engine = create_db_engine(url)
    try:
        ensure_current(engine)
        assert current_revision(engine) == head_revision()
    finally:
        engine.dispose()


def test_migrations_ship_inside_the_package() -> None:
    """The native single-file build and the wheel both need these files; if
    they live outside the package they are silently missing at runtime."""

    assert (migrate.MIGRATIONS_DIR / "env.py").is_file()
    assert list((migrate.MIGRATIONS_DIR / "versions").glob("*.py"))
