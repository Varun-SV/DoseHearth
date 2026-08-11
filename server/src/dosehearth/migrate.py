"""Schema migration for the household server.

A household server has no database administrator. It has to bring its own
schema up to date when it starts, on both storage profiles, without anyone
running a command — and without ever silently dropping a medication record to
do it.

Migrations live inside the package so they travel in the wheel, the container
image, and the single-file native executable alike.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, Engine, inspect

from dosehearth.db import database_url, get_engine

LOGGER = logging.getLogger("dosehearth.migrate")

# The revision matching the schema every pre-Alembic install already has,
# built by Base.metadata.create_all() before this migration history existed.
# A database with those tables but no alembic_version row is adopted at this
# revision, then upgraded normally, rather than replayed from an empty base.
LEGACY_BASELINE_REVISION = "173f0a1d426b"

def _migrations_dir() -> Path:
    """Locate the migration scripts in a source tree or a frozen build.

    Under PyInstaller the package is unpacked beside the executable's temporary
    root, so resolve that first rather than trusting __file__ alone.
    """

    bundle_root = getattr(sys, "_MEIPASS", None)
    if bundle_root:
        bundled = Path(bundle_root) / "dosehearth" / "migrations"
        if (bundled / "env.py").is_file():
            return bundled
    return Path(__file__).resolve().parent / "migrations"


MIGRATIONS_DIR = _migrations_dir()


def alembic_config(url: str | None = None, connection: Connection | None = None) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    if connection is not None:
        # Migrating by URL means env.py opens its own connection, which is a
        # different database from the caller's for anything not addressable
        # that way — SQLite's `:memory:` above all, where every fresh
        # connection is its own empty database. Passing the live connection
        # through (the documented Alembic pattern for in-process use) makes
        # env.py reuse it instead of reconnecting; sqlalchemy.url is unused
        # in that path, so it is left unset.
        config.attributes["connection"] = connection
        return config
    # set_main_option stores this through ConfigParser, which treats `%` as
    # its interpolation character; a URL-encoded credential (e.g. `%40` in a
    # PostgreSQL password) raises there unless escaped as a literal `%%`.
    resolved = url or database_url()
    config.set_main_option("sqlalchemy.url", resolved.replace("%", "%%"))
    return config


def current_revision(engine: Engine) -> str | None:
    with engine.connect() as connection:
        return MigrationContext.configure(connection).get_current_revision()


def head_revision() -> str | None:
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


def upgrade_to_head(url: str | None = None, connection: Connection | None = None) -> None:
    """Bring the database to the latest revision."""

    resolved = None if connection is not None else (url or database_url())
    command.upgrade(alembic_config(resolved, connection), "head")


def stamp(
    revision: str, url: str | None = None, connection: Connection | None = None
) -> None:
    """Record a database as being at `revision` without running migrations."""

    resolved = None if connection is not None else (url or database_url())
    command.stamp(alembic_config(resolved, connection), revision)


def stamp_head(url: str | None = None) -> None:
    """Record the current schema as up to date without running migrations.

    Used once when adopting Alembic on a database created by an earlier build
    that called `create_all`, where the tables already match the first revision.
    """

    stamp("head", url)


def _is_legacy_database(engine: Engine) -> bool:
    """True for a database `create_all()` built before Alembic existed.

    Its tables predate the migration history, so replaying the first
    revision against it would try to create tables that already exist.
    Every pre-Alembic schema has this table, so its presence is enough.
    """

    return inspect(engine).has_table("households")


def ensure_current(engine: Engine | None = None) -> str | None:
    """Migrate on startup, and say what happened.

    Returns the revision the database ended on. Raising here is deliberate: a
    server that cannot establish its schema must refuse to start rather than
    serve requests against a half-built database.
    """

    target = engine or get_engine()
    before = current_revision(target)
    head = head_revision()
    if before == head:
        LOGGER.debug("database schema is current at %s", head)
        return before

    # A shared connection, not a URL, is what makes this migrate the engine
    # it was actually given rather than whatever DOSEHEARTH_DATABASE_URL
    # resolves to — see alembic_config()'s connection parameter.
    with target.connect() as connection:
        if before is None and _is_legacy_database(target):
            LOGGER.info(
                "adopting alembic on a pre-migration database; stamping baseline revision %s",
                LEGACY_BASELINE_REVISION,
            )
            stamp(LEGACY_BASELINE_REVISION, connection=connection)
            before = LEGACY_BASELINE_REVISION

        LOGGER.info("migrating database schema from %s to %s", before or "empty", head)
        upgrade_to_head(connection=connection)
        connection.commit()

    after = current_revision(target)
    LOGGER.info("database schema is now at %s", after)
    return after
