"""Alembic environment for the DoseHearth household server.

The database URL comes from the application's own resolver, so migrations and
the running server can never disagree about which database they are talking to,
and no credential is written into alembic.ini.
"""

from __future__ import annotations

from alembic import context
from sqlalchemy import engine_from_config, pool

from dosehearth import access_models, models  # noqa: F401  (registers every mapper)
from dosehearth.db import Base, database_url

config = context.config
target_metadata = Base.metadata


def _url() -> str:
    """Resolve the database to migrate, most explicit source first.

    `-x url=...` is the command-line override. A url set on the Config is what
    `dosehearth.migrate` passes in programmatically, and must not be discarded
    here or a caller-supplied database is silently ignored in favour of the
    ambient one. Otherwise fall back to the application's own resolver.
    """

    explicit = context.get_x_argument(as_dictionary=True).get("url")
    if explicit:
        return explicit
    configured = config.get_main_option("sqlalchemy.url")
    if configured:
        return configured
    return database_url()


def run_migrations_offline() -> None:
    context.configure(
        url=_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        # SQLite cannot ALTER most things in place; batch mode rewrites the
        # table instead, so one revision works on both storage profiles.
        render_as_batch=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def _configure_and_run(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_as_batch=connection.dialect.name == "sqlite",
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # dosehearth.migrate passes a live connection for an in-process engine
    # (config.attributes["connection"]) rather than a URL whenever one is
    # available. Reconnecting by URL instead would open a second, unrelated
    # database for any engine that is not addressable that way — in
    # particular SQLite's `:memory:`, where every fresh connection is its own
    # empty database unless it is the exact connection already in use.
    shared_connection = config.attributes.get("connection", None)
    if shared_connection is not None:
        _configure_and_run(shared_connection)
        return

    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = _url()
    connectable = engine_from_config(section, prefix="sqlalchemy.", poolclass=pool.NullPool)

    with connectable.connect() as connection:
        _configure_and_run(connection)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
