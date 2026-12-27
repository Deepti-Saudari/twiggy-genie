"""SQLAlchemy 2.x database engine, declarative Base, and session management.

Supports SQLite locally (with strict ``PRAGMA foreign_keys=ON`` enforcement
on every connection) and PostgreSQL in production via ``DATABASE_URL``.
"""

from __future__ import annotations

from collections.abc import Generator, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any

from sqlalchemy import Engine, MetaData, create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.config import get_settings

NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Shared declarative base for all Twiggy Genie ORM models."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def utcnow() -> datetime:
    """Return the current UTC timestamp (timezone-aware)."""
    return datetime.now(timezone.utc)


def _enable_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
    """Enforce foreign keys and a sensible busy timeout on SQLite connections."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
    finally:
        cursor.close()


def build_engine(database_url: str, *, echo: bool = False) -> Engine:
    """Create a configured SQLAlchemy Engine for SQLite or PostgreSQL."""
    url = make_url(database_url)
    backend_name = url.get_backend_name()

    if backend_name == "sqlite":
        engine_kwargs: dict[str, Any] = {
            "echo": echo,
            "future": True,
            "connect_args": {"check_same_thread": False},
        }
        # Keep a single shared connection for pure in-memory SQLite databases.
        if url.database in (None, "", ":memory:"):
            engine_kwargs["poolclass"] = StaticPool
        engine = create_engine(database_url, **engine_kwargs)
        event.listen(engine, "connect", _enable_sqlite_pragmas)
        return engine

    return create_engine(
        database_url,
        echo=echo,
        future=True,
        pool_pre_ping=True,
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a session factory bound to the given engine."""
    return sessionmaker(
        bind=engine,
        class_=Session,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    """Return the default application engine constructed from Settings."""
    settings = get_settings()
    return build_engine(settings.database_url, echo=settings.sql_echo)


@lru_cache(maxsize=1)
def get_session_factory() -> sessionmaker[Session]:
    """Return the default application session factory."""
    return create_session_factory(get_engine())


def init_db(engine: Engine | None = None) -> None:
    """Non-destructively create missing database tables from ORM metadata.

    Never drops existing tables or data.
    """
    # Import models here so all declarative tables are registered on Base.metadata.
    import backend.app.models  # noqa: F401

    target_engine = engine if engine is not None else get_engine()
    Base.metadata.create_all(bind=target_engine)


def ensure_canonical_allergens(engine: Engine | None = None) -> int:
    """Insert any of the seven canonical allergen codes that are missing.

    User profiles are validated against the ``allergens`` table. Before this,
    only the dataset import filled that table, so on a fresh, unseeded database
    every allergen (even "dairy") was rejected as unknown at registration.

    Insert-only and idempotent: existing rows are never updated or deleted, no
    other table is touched, and unknown codes are still rejected by validation.
    Returns the number of rows inserted.
    """
    # Imported lazily: seed.py imports this module.
    from sqlalchemy import select
    from sqlalchemy.exc import IntegrityError

    from backend.app.models import Allergen
    from backend.app.seed import CANONICAL_ALLERGENS

    target_engine = engine if engine is not None else get_engine()
    with Session(target_engine) as session:
        existing = set(session.scalars(select(Allergen.code)).all())
        missing = [code for code in CANONICAL_ALLERGENS if code not in existing]
        if not missing:
            return 0
        session.add_all(
            Allergen(code=code, display_name=CANONICAL_ALLERGENS[code]) for code in missing
        )
        try:
            session.commit()
        except IntegrityError:
            # Another worker inserted them concurrently; the rows now exist.
            session.rollback()
            return 0
        return len(missing)


def get_db() -> Generator[Session, None, None]:
    """FastAPI-compatible dependency yielding a managed database session.

    Rolls back uncommitted changes on unhandled exceptions and always closes
    the session cleanly.
    """
    session = get_session_factory()()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@contextmanager
def session_scope(
    session_factory: sessionmaker[Session] | None = None,
) -> Iterator[Session]:
    """Context manager providing an atomic transactional database session.

    Commits automatically when the block exits cleanly; rolls back on any
    exception and re-raises it.
    """
    factory = session_factory if session_factory is not None else get_session_factory()
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
