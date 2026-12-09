"""App database: migrations and the account service (mcp_scraper/appdb)."""
from __future__ import annotations

import os

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, select

from mcp_scraper.appdb import accounts, db
from mcp_scraper.appdb.models import AuditLog, Base, Favorite, Invite, User, UserSession

TABLES = {"users", "sessions", "invites", "favorites", "recent_views", "saved_searches", "audit_log"}

# The `integration` CI job points this at a Postgres service; locally the
# Postgres half is skipped rather than faked.
POSTGRES = os.getenv("LBC_TEST_POSTGRES_URL")
URLS = ["sqlite", pytest.param("postgres", marks=pytest.mark.skipif(not POSTGRES, reason="no LBC_TEST_POSTGRES_URL"))]


def _url(kind: str, tmp_path) -> str:
    return POSTGRES if kind == "postgres" else f"sqlite:///{tmp_path / 'm.db'}"


@pytest.mark.parametrize("kind", URLS)
def test_migrations_up_down_up(kind, tmp_path):
    url = _url(kind, tmp_path)
    cfg = db.alembic_config(url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    eng = create_engine(url)
    assert TABLES <= set(inspect(eng).get_table_names())
    command.downgrade(cfg, "base")
    assert not TABLES & set(inspect(eng).get_table_names())
    command.upgrade(cfg, "head")
    eng.dispose()


@pytest.mark.parametrize("kind", URLS)
def test_models_and_migrations_agree(kind, tmp_path):
    """`alembic check`: a model change without its migration fails here."""
    url = _url(kind, tmp_path)
    db.upgrade(url)
    eng = create_engine(url)
    with eng.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    eng.dispose()
    assert diff == []


@pytest.fixture
def s():
    with db.session() as session:
        yield session


def test_users_are_normalised_and_unique(s):
    user = accounts.create_user(s, "  Alice@Example.FR ", "", "correct horse battery")
    assert user.email == "alice@example.fr"
    assert user.name == "alice"
    assert user.password_hash.startswith("$argon2id$")
    with pytest.raises(accounts.AccountError, match="existe déjà"):
        accounts.create_user(s, "alice@example.fr", "A", "correct horse battery")
    for bad in ("", "nope", "@x.fr", "x@"):
        with pytest.raises(accounts.AccountError):
            accounts.create_user(s, bad, "x", "correct horse battery")
    with pytest.raises(accounts.AccountError, match="entre 10"):
        accounts.create_user(s, "bob@example.fr", "Bob", "short")


def test_authenticate(s):
    user = accounts.create_user(s, "a@b.fr", "A", "correct horse battery")
    assert accounts.authenticate(s, "A@B.FR", "correct horse battery") is user
    assert accounts.authenticate(s, "a@b.fr", "wrong password!!") is None
    assert accounts.authenticate(s, "ghost@b.fr", "correct horse battery") is None
    assert accounts.authenticate(s, "not an email", "x") is None
    user.disabled = True
    assert accounts.authenticate(s, "a@b.fr", "correct horse battery") is None


def test_sessions_are_stored_hashed_expire_and_close(s, monkeypatch):
    user = accounts.create_user(s, "a@b.fr", "A", "correct horse battery")
    new = accounts.open_session(s, user, "UA " * 200)
    s.commit()
    row = s.scalar(select(UserSession))
    assert row.id != new.token and row.id == accounts.digest(new.token)
    assert len(row.user_agent) == 200
    found = accounts.resolve_session(s, new.token)
    assert found and found[1].id == user.id
    assert accounts.csrf_ok(found[0], new.csrf_token)
    assert not accounts.csrf_ok(found[0], "forged")
    assert not accounts.csrf_ok(found[0], None)
    assert accounts.resolve_session(s, "unknown") is None
    assert accounts.resolve_session(s, "x" * 101) is None
    # Touched at most every TOUCH_EVERY_S, then expired and purged.
    t0 = row.last_seen_at
    monkeypatch.setattr("mcp_scraper.appdb.accounts.now", lambda: t0 + accounts.TOUCH_EVERY_S + 1)
    accounts.resolve_session(s, new.token)
    assert s.get(UserSession, row.id).last_seen_at == t0 + accounts.TOUCH_EVERY_S + 1
    monkeypatch.setattr("mcp_scraper.appdb.accounts.now", lambda: row.expires_at + 1)
    assert accounts.resolve_session(s, new.token) is None
    assert s.scalar(select(UserSession)) is None


def test_disabled_user_loses_live_sessions(s):
    user = accounts.create_user(s, "a@b.fr", "A", "correct horse battery")
    new = accounts.open_session(s, user)
    user.disabled = True
    s.commit()
    assert accounts.resolve_session(s, new.token) is None


def test_invites_are_single_use_bound_and_expiring(s, monkeypatch):
    admin = accounts.create_user(s, "admin@b.fr", "Admin", "correct horse battery", is_admin=True)
    token, invite = accounts.create_invite(s, admin, "Guest@B.fr")
    s.commit()
    assert invite.id == accounts.digest(token) and invite.email == "guest@b.fr"
    with pytest.raises(accounts.AccountError, match="autre adresse"):
        accounts.accept_invite(s, token, "other@b.fr", "O", "correct horse battery")
    user = accounts.accept_invite(s, token, "guest@b.fr", "Guest", "correct horse battery")
    assert s.get(Invite, invite.id).used_by == user.id
    with pytest.raises(accounts.AccountError, match="invalide"):
        accounts.accept_invite(s, token, "guest2@b.fr", "G", "correct horse battery")
    open_token, _ = accounts.create_invite(s, None, days=1)
    s.commit()
    assert accounts.pending_invite(s, open_token) is not None
    assert accounts.pending_invite(s, "") is None
    monkeypatch.setattr("mcp_scraper.appdb.accounts.now", lambda: 10**12)
    assert accounts.pending_invite(s, open_token) is None


def test_deleting_a_user_cascades(s):
    user = accounts.create_user(s, "a@b.fr", "A", "correct horse battery")
    s.add(Favorite(user_id=user.id, listing_id="x", snapshot="{}"))
    accounts.audit(s, "login", user_id=user.id, ip="1.2.3.4", why="test")
    s.commit()
    s.delete(user)
    s.commit()
    assert s.scalar(select(Favorite)) is None
    # The audit trail outlives the account it describes.
    assert s.scalar(select(AuditLog)).detail == '{"why": "test"}'
    assert s.scalar(select(User)) is None
