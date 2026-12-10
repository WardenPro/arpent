"""Engine, sessions and migrations of the app database."""
from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from .. import paths

try:
    import fcntl
except ImportError:  # pragma: no cover — Windows: one process at a time, as before
    fcntl = None  # type: ignore[assignment]

MIGRATIONS = Path(__file__).parent / "migrations"

_engines: dict[str, Engine] = {}
_lock = threading.Lock()


def database_url() -> str:
    default = paths.data_home() / "app.db"
    return os.getenv("ARPENT_APP_DB_URL") or f"sqlite:///{default}"


def _sqlite_pragmas(dbapi_conn: object, _record: object) -> None:
    cur = dbapi_conn.cursor()  # type: ignore[attr-defined]
    # Off by default in SQLite: without it ON DELETE CASCADE does nothing and
    # deleting a user would leave their favourites behind.
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA journal_mode=WAL")
    cur.close()


def alembic_config(url: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


def upgrade(url: str | None = None, revision: str = "head") -> None:
    url = url or database_url()
    with _migration_lock(url):
        command.upgrade(alembic_config(url), revision)


def _sqlite_file(url: str) -> Path | None:
    if not url.startswith("sqlite:///"):
        return None
    name = url.removeprefix("sqlite:///").split("?", 1)[0]
    return None if name in ("", ":memory:") else Path(name)


@contextmanager
def _migration_lock(url: str) -> Iterator[None]:
    """One process at a time migrates a SQLite file. On a fresh volume the
    worker, the API and `arpent-api create-admin` all reach `engine()` within
    a second: two migrations of the same file fail on « table … already
    exists », and the CLI's admin was never created (compose smoke on main)."""
    path = _sqlite_file(url)
    if path is None or fcntl is None:
        yield
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".migrate.lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def engine(url: str | None = None) -> Engine:
    """The engine for `url`, created — and migrated to head — on first use.

    Migrating here rather than in a startup hook means every entry point (the
    API, the CLI, a test client that never runs the lifespan) sees the same
    schema, and a fresh install needs no separate « migrate » step.
    """
    url = url or database_url()
    with _lock:
        if url not in _engines:
            if url.startswith("sqlite:///"):
                Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
            upgrade(url)
            eng = create_engine(url, pool_pre_ping=True)
            if eng.dialect.name == "sqlite":
                event.listen(eng, "connect", _sqlite_pragmas)
            _engines[url] = eng
        return _engines[url]


def session() -> Session:
    return sessionmaker(engine(), expire_on_commit=False)()


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request, committed by the handler."""
    db = session()
    try:
        yield db
    finally:
        db.close()


def dispose_all() -> None:
    """Tests: forget every engine (each test gets its own database file)."""
    with _lock:
        for eng in _engines.values():
            eng.dispose()
        _engines.clear()
