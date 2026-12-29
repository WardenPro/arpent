"""A person's own password and sessions, the admin's reset link, and the
idle expiry: lot 12b of the plan (docs/PLAN-WEB.md)."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from arpent.api import __main__ as cli, ratelimit
from arpent.appdb import accounts, db
from arpent.appdb.models import UserSession, now

from .test_api_accounts import PASSWORD, actions, client, logged_in, make_user

NEW = "a brand new passphrase"


def _login(email: str, password: str = PASSWORD):
    c = client()
    r = c.post("/api/v1/auth/login", json={"email": email, "password": password})
    if r.status_code == 200:
        c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    return c, r.status_code


def test_changing_the_password_ends_every_other_session():
    laptop = logged_in("a@b.fr")
    phone, _ = _login("a@b.fr")
    r = laptop.post("/api/v1/me/password", json={"current_password": PASSWORD, "new_password": NEW})
    assert r.status_code == 204
    assert laptop.get("/api/v1/me").status_code == 200   # the one that changed it stays
    assert phone.get("/api/v1/me").status_code == 401    # the other one is out
    assert _login("a@b.fr")[1] == 401 and _login("a@b.fr", NEW)[1] == 200
    assert "password_changed" in actions()


def test_a_session_left_open_is_not_enough_to_change_the_password():
    c = logged_in("a@b.fr")
    body = {"current_password": "not the password", "new_password": NEW}
    for _ in range(5):
        assert c.post("/api/v1/me/password", json=body).status_code == 403
    # Guessed at login pace: the sixth try is refused even with the right one.
    right = {"current_password": PASSWORD, "new_password": NEW}
    assert c.post("/api/v1/me/password", json=right).status_code == 429
    assert actions().count("password_change_failed") == 5
    ratelimit.LOGIN._hits.clear()
    assert c.post("/api/v1/me/password", json={**right, "new_password": "short"}).status_code == 400
    assert c.post("/api/v1/me/password", json=right).status_code == 204


def test_the_password_change_needs_the_csrf_header():
    c = logged_in("a@b.fr")
    del c.headers["X-CSRF-Token"]
    body = {"current_password": PASSWORD, "new_password": NEW}
    assert c.post("/api/v1/me/password", json=body).status_code == 403
    assert _login("a@b.fr")[1] == 200   # unchanged


def test_sessions_are_listed_and_revoked_by_their_owner_only():
    laptop = logged_in("a@b.fr")
    phone, _ = _login("a@b.fr")
    other = logged_in("z@b.fr")
    listed = laptop.get("/api/v1/me/sessions").json()
    assert len(listed) == 2 and [s["current"] for s in listed].count(True) == 1
    with db.session() as s:
        stored = set(s.scalars(select(UserSession.id)))
    assert not stored & {x["id"] for x in listed}   # never the stored key
    theirs = next(x["id"] for x in listed if not x["current"])
    # Someone else's session is not found, not revoked.
    assert other.delete(f"/api/v1/me/sessions/{theirs}").status_code == 404
    assert phone.get("/api/v1/me").status_code == 200
    assert laptop.delete(f"/api/v1/me/sessions/{theirs}").status_code == 204
    assert phone.get("/api/v1/me").status_code == 401
    assert len(laptop.get("/api/v1/me/sessions").json()) == 1
    assert "session_revoked" in actions()


def test_a_session_idle_for_a_week_ends():
    c = logged_in("a@b.fr")
    with db.session() as s:
        row = s.scalars(select(UserSession)).one()
        row.last_seen_at = now() - accounts.IDLE_DAYS * 86400 - 1
        s.commit()
    assert c.get("/api/v1/me").status_code == 401
    with db.session() as s:
        assert s.scalars(select(UserSession)).first() is None


def _reset_link(admin, email: str) -> str:
    users = admin.get("/api/v1/admin/users").json()
    target = next(u["id"] for u in users if u["email"] == email)
    r = admin.post(f"/api/v1/admin/users/{target}/reset-link")
    assert r.status_code == 201, r.text
    assert "/reinitialiser/" in r.json()["url"]
    return r.json()["url"].rsplit("/", 1)[1]


def test_reset_link_sets_a_password_and_signs_out_everywhere():
    admin = logged_in("admin@b.fr", admin=True)
    old_session = logged_in("lost@b.fr")
    token = _reset_link(admin, "lost@b.fr")
    visitor = client()
    assert visitor.get(f"/api/v1/auth/reset/{token}").json()["email"] == "lost@b.fr"
    assert visitor.post("/api/v1/auth/reset", json={"token": token, "password": "short"}).status_code == 400
    r = visitor.post("/api/v1/auth/reset", json={"token": token, "password": NEW})
    assert r.status_code == 200 and r.json()["email"] == "lost@b.fr"
    assert visitor.get("/api/v1/me").status_code == 200        # signed in with the new one
    assert old_session.get("/api/v1/me").status_code == 401    # the old session is gone
    assert _login("lost@b.fr", NEW)[1] == 200
    # Single use.
    assert client().post("/api/v1/auth/reset", json={"token": token, "password": NEW}).status_code == 404
    assert {"reset_link_created", "password_reset"} <= set(actions())


def test_a_new_reset_link_cancels_the_previous_one():
    admin = logged_in("admin@b.fr", admin=True)
    make_user("lost@b.fr")
    first = _reset_link(admin, "lost@b.fr")
    second = _reset_link(admin, "lost@b.fr")
    assert client().get(f"/api/v1/auth/reset/{first}").status_code == 404
    assert client().get(f"/api/v1/auth/reset/{second}").status_code == 200


def test_reset_links_are_for_admins_and_active_accounts():
    member = logged_in("m@b.fr")
    admin = logged_in("admin@b.fr", admin=True)
    target = next(u["id"] for u in admin.get("/api/v1/admin/users").json() if u["email"] == "m@b.fr")
    assert member.post(f"/api/v1/admin/users/{target}/reset-link").status_code == 403
    assert admin.patch(f"/api/v1/admin/users/{target}", json={"disabled": True}).status_code == 200
    assert admin.post(f"/api/v1/admin/users/{target}/reset-link").status_code == 400
    assert admin.post(f"/api/v1/admin/users/{'0' * 32}/reset-link").status_code == 404


def test_an_unknown_or_expired_reset_link_is_404():
    make_user("lost@b.fr")
    with db.session() as s:
        user = s.scalars(select(accounts.User)).one()
        token, reset = accounts.create_reset(s, None, user)
        reset.expires_at = now() - 1
        s.commit()
    assert client().get(f"/api/v1/auth/reset/{token}").status_code == 404
    assert client().get("/api/v1/auth/reset/nope").status_code == 404


def test_cli_reset_link_for_the_locked_out_admin(monkeypatch, capsys):
    monkeypatch.setenv("ARPENT_PUBLIC_URL", "https://arpent.example")
    make_user("root@b.fr", admin=True)
    cli.main(["reset-link", "--email", "Root@b.fr"])
    url = capsys.readouterr().out.strip()
    assert url.startswith("https://arpent.example/reinitialiser/")
    assert client().get(f"/api/v1/auth/reset/{url.rsplit('/', 1)[1]}").status_code == 200
    with pytest.raises(SystemExit, match="aucun compte"):
        cli.main(["reset-link", "--email", "ghost@b.fr"])


@pytest.mark.parametrize(("flag", "env", "workers"), [
    (None, None, 1), (None, "", 1), (None, " 1 ", 1), (None, "4", 4), (2, None, 2), (3, "8", 3),
    (1, "8", 1)])
def test_the_number_of_workers_comes_from_the_flag_then_the_environment(monkeypatch, flag, env, workers):
    if env is None:
        monkeypatch.delenv("WEB_CONCURRENCY", raising=False)
    else:
        monkeypatch.setenv("WEB_CONCURRENCY", env)
    assert cli.workers_wanted(flag) == workers


@pytest.mark.parametrize(("flag", "env", "shown"), [
    (None, "auto", "'auto'"), (None, "0", "'0'"), (None, "-2", "'-2'"), (None, "1.5", "'1.5'"),
    (0, None, "'0'"), (-1, "4", "'-1'")])
def test_a_number_of_workers_that_is_not_one_stops_the_start(monkeypatch, flag, env, shown):
    if env is None:
        monkeypatch.delenv("WEB_CONCURRENCY", raising=False)
    else:
        monkeypatch.setenv("WEB_CONCURRENCY", env)
    with pytest.raises(SystemExit, match=f"nombre de workers invalide : {shown} "):
        cli.workers_wanted(flag)


def test_one_worker_needs_no_redis():
    assert cli.workers_problem(1) is None


@pytest.mark.parametrize("workers", [2, 4])
def test_several_workers_are_refused_without_redis(monkeypatch, workers):
    problem = cli.workers_problem(workers)
    assert problem is not None
    assert problem.startswith(f"{workers} workers demandés sans ARPENT_REDIS_URL")
    assert f"multipliées par {workers}" in problem and "docs/EXPLOITATION.md" in problem
    served = []
    monkeypatch.setattr(cli.uvicorn, "run", lambda app, **kw: served.append(kw))
    with pytest.raises(SystemExit, match="workers demandés sans ARPENT_REDIS_URL"):
        cli.main(["--port", "8099", "--workers", str(workers)])
    monkeypatch.setenv("WEB_CONCURRENCY", str(workers))
    with pytest.raises(SystemExit, match="workers demandés sans ARPENT_REDIS_URL"):
        cli.main(["--port", "8099"])
    assert served == []  # refused before the port opens


def test_several_workers_are_allowed_with_redis(shared_store, monkeypatch):
    assert cli.workers_problem(4) is None
    served = {}
    monkeypatch.setattr(cli.uvicorn, "run", lambda app, **kw: served.update(kw, app=app))
    cli.main(["--port", "8099", "--workers", "4"])
    assert served["workers"] == 4
    # Each worker builds the application itself, with its own logging.
    assert (served["app"], served["factory"]) == ("arpent.api.__main__:worker_app", True)


def test_one_worker_is_asked_of_uvicorn_whatever_its_own_default(monkeypatch):
    served = {}
    monkeypatch.setattr(cli.uvicorn, "run", lambda app, **kw: served.update(kw))
    cli.main(["--port", "8099"])
    assert served["workers"] == 1


@pytest.mark.parametrize("workers", [1, 4])
def test_a_redis_that_is_down_stops_the_start_whatever_the_workers(shared_store, monkeypatch, workers):
    shared_store.down()
    problem = cli.workers_problem(workers)
    assert problem is not None and "Redis ne répond pas (ConnectionError)" in problem
    served = []
    monkeypatch.setattr(cli.uvicorn, "run", lambda app, **kw: served.append(kw))
    with pytest.raises(SystemExit, match="Redis ne répond pas"):
        cli.main(["--port", "8099", "--workers", str(workers)])
    assert served == []


def test_a_worker_sets_up_its_own_logging(monkeypatch):
    from arpent import logs
    from arpent.api import main as site

    calls = []
    monkeypatch.setattr(logs, "setup", lambda: calls.append("setup"))
    assert cli.worker_app() is site.app
    assert calls == ["setup"]
