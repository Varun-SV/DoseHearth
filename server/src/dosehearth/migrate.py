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
from sqlalchemy import Engine

from dosehearth.db import database_url, get_engine

LOGGER = logging.getLogger("dosehearth.migrate")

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


def alembic_config(url: str | None = None) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.set_main_option("sqlalchemy.url", url or database_url())
    return config


def current_revision(engine: Engine) -> str | None:
    with engine.connect() as connection:
        return MigrationContext.configure(connection).get_current_revision()


def head_revision() -> str | None:
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


def upgrade_to_head(url: str | None = None) -> None:
    """Bring the database to the latest revision."""

    resolved = url or database_url()
    command.upgrade(alembic_config(resolved), "head")


def stamp_head(url: str | None = None) -> None:
    """Record the current schema as up to date without running migrations.

    Used once when adopting Alembic on a database created by an earlier build
    that called `create_all`, where the tables already match the first revision.
    """

    resolved = url or database_url()
    command.stamp(alembic_config(resolved), "head")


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

    LOGGER.info("migrating database schema from %s to %s", before or "empty", head)
    upgrade_to_head()
    after = current_revision(target)
    LOGGER.info("database schema is now at %s", after)
    return after
