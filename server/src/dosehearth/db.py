"""Database engine, session management, and portable column types.

DoseHearth runs on two storage profiles from the same ORM definitions:

* SQLite for a single household, embedded in the native server package.
* PostgreSQL for multi-household and care-organization installations.

SQLite has no timezone-aware timestamp type and no exact decimal type. Both
gaps matter here: the scheduling engine refuses naive datetimes, and rounding a
medication quantity through a float is not acceptable. The type decorators
below close those gaps so domain code sees the same Python values on either
backend.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from importlib import import_module
from pathlib import Path
from typing import Any

from sqlalchemy import DateTime, Engine, Numeric, String, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.types import TypeDecorator

DEFAULT_SQLITE_PATH = Path(
    os.getenv("DOSEHEARTH_STATE_DIR", str(Path.home() / ".local/share/dosehearth"))
) / "dosehearth.sqlite3"


class Base(DeclarativeBase):
    pass


class UtcDateTime(TypeDecorator[datetime]):
    """A timestamp that is always timezone-aware UTC in Python.

    PostgreSQL keeps the offset itself. SQLite returns naive values, so the
    result processor reattaches UTC rather than letting a naive datetime reach
    the scheduling engine, which rejects them.
    """

    impl = DateTime
    cache_ok = True

    def load_dialect_impl(self, dialect: Any) -> Any:
        return dialect.type_descriptor(DateTime(timezone=True))

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("naive datetimes cannot be persisted; supply a timezone")
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class ExactDecimal(TypeDecorator[Decimal]):
    """An exact decimal quantity.

    PostgreSQL ``numeric`` is already exact. SQLite would store the value as a
    float, so it is stored as text there and parsed back into ``Decimal``. Dose
    and stock quantities must not drift.
    """

    impl = Numeric
    cache_ok = True

    def load_dialect_impl(self, dialect: Any) -> Any:
        if dialect.name == "sqlite":
            return dialect.type_descriptor(String(64))
        return dialect.type_descriptor(Numeric(precision=20, scale=6, asdecimal=True))

    def process_bind_param(self, value: Decimal | int | str | None, dialect: Any) -> Any:
        if value is None:
            return None
        as_decimal = value if isinstance(value, Decimal) else Decimal(str(value))
        if dialect.name == "sqlite":
            return format(as_decimal, "f")
        return as_decimal

    def process_result_value(self, value: Any, dialect: Any) -> Decimal | None:
        if value is None:
            return None
        return value if isinstance(value, Decimal) else Decimal(str(value))


def database_url() -> str:
    configured = os.getenv("DOSEHEARTH_DATABASE_URL", "").strip()
    if configured:
        return configured
    DEFAULT_SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite+pysqlite:///{DEFAULT_SQLITE_PATH}"


def create_db_engine(url: str | None = None) -> Engine:
    # Keep ``Base.metadata`` complete even in one-shot tools and isolated
    # migration tests that do not import the FastAPI router graph first.
    import_module("dosehearth.models")
    import_module("dosehearth.access_models")
    resolved = url or database_url()
    connect_args: dict[str, Any] = {}
    if resolved.startswith("sqlite"):
        # The API is threaded; SQLite connections are pooled per-thread safely
        # only when this check is relaxed and writes are serialized by WAL.
        connect_args["check_same_thread"] = False
    engine = create_engine(resolved, connect_args=connect_args, future=True, pool_pre_ping=True)
    if engine.dialect.name == "sqlite":
        _configure_sqlite(engine)
    return engine


def _configure_sqlite(engine: Engine) -> None:
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        # Foreign keys are off by default in SQLite; household isolation and
        # cascade deletes depend on them.
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.close()


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def get_engine() -> Engine:
    global _engine, _session_factory
    if _engine is None:
        _engine = create_db_engine()
        _session_factory = sessionmaker(bind=_engine, expire_on_commit=False, future=True)
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    get_engine()
    assert _session_factory is not None
    return _session_factory


def configure(engine: Engine) -> None:
    """Bind the process to a specific engine. Used by the tests and by the
    native launcher, which resolves its own storage path."""

    global _engine, _session_factory
    _engine = engine
    _session_factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)


@contextmanager
def session_scope() -> Iterator[Session]:
    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_db() -> Iterator[Session]:
    """FastAPI dependency yielding a request-scoped session."""

    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
