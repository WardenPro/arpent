"""The dev demo opens signed in (e2e/autologin.py, `e2e/server.py --auto-login`):
the URL handed over at the end of a task lands on its screen, not on the
login page, and an account the browser chose itself is left alone."""
from __future__ import annotations

import importlib.util
from pathlib import Path

from fastapi.testclient import TestClient

from arpent.api import auth, main
from arpent.appdb import accounts, db

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("autologin", ROOT / "e2e" / "autologin.py")
assert _spec and _spec.loader
autologin = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(autologin)

DEMO = "demo@arpent.test"
FRIEND = "ami@arpent.test"
PASSWORD = "correct horse battery"


def _users() -> None:
    with db.session() as s:
        accounts.create_user(s, DEMO, "Camille", PASSWORD, is_admin=True)
        accounts.create_user(s, FRIEND, "Ami", PASSWORD)
        s.commit()


def browser(app: object) -> TestClient:
    """A browser with no cookie, over https (the session cookie is Secure)."""
    return TestClient(app, base_url="https://testserver")  # type: ignore[arg-type]


def test_a_browser_without_a_session_is_signed_in_as_the_demo() -> None:
    _users()
    app = autologin.AutoLogin(main.create_app(), DEMO)
    with browser(app) as tab:  # the context runs the lifespan through the middleware
        first = tab.get("/api/v1/me")
        assert first.status_code == 200, first.text
        assert first.json()["email"] == DEMO
        assert first.json()["csrf_token"]
        assert f"{auth.COOKIE}=" in first.headers["set-cookie"]
        # The cookie came back: the browser's own session, nothing set again.
        again = tab.get("/api/v1/me")
        assert again.json()["email"] == DEMO
        assert "set-cookie" not in again.headers
        # Writes pass the CSRF lock with the token /me gave.
        tab.headers["X-CSRF-Token"] = first.json()["csrf_token"]
        assert tab.post("/api/v1/auth/logout").status_code == 204


def test_every_browser_shares_one_demo_session() -> None:
    _users()
    app = autologin.AutoLogin(main.create_app(), DEMO)
    one, two = browser(app), browser(app)
    one.get("/api/v1/me")
    two.get("/api/v1/me")
    assert one.cookies[auth.COOKIE] == two.cookies[auth.COOKIE]


def test_a_cookie_from_an_earlier_run_is_replaced() -> None:
    """The demo restarts on a new throwaway database: yesterday's cookie is dead."""
    _users()
    tab = browser(autologin.AutoLogin(main.create_app(), DEMO))
    tab.cookies.set(auth.COOKIE, "stale-token", domain="testserver.local")
    r = tab.get("/api/v1/me")
    assert r.status_code == 200
    assert r.json()["email"] == DEMO
    assert tab.cookies[auth.COOKIE] != "stale-token"


def test_another_account_signed_in_by_the_browser_is_left_alone() -> None:
    _users()
    tab = browser(autologin.AutoLogin(main.create_app(), DEMO))
    r = tab.post("/api/v1/auth/login", json={"email": FRIEND, "password": PASSWORD})
    assert r.status_code == 200, r.text
    # The login's own cookie won over the demo's on that very answer.
    assert tab.get("/api/v1/me").json()["email"] == FRIEND


def test_after_a_sign_out_the_next_page_signs_in_again() -> None:
    _users()
    tab = browser(autologin.AutoLogin(main.create_app(), DEMO))
    me = tab.get("/api/v1/me").json()
    before = tab.cookies[auth.COOKIE]
    tab.headers["X-CSRF-Token"] = me["csrf_token"]
    assert tab.post("/api/v1/auth/logout").status_code == 204
    after = tab.get("/api/v1/me")
    assert after.json()["email"] == DEMO
    assert tab.cookies[auth.COOKIE] != before


def test_without_the_middleware_the_demo_still_asks_to_sign_in() -> None:
    """What Playwright starts (no --auto-login): its signed-out specs need it."""
    _users()
    assert browser(main.create_app()).get("/api/v1/me").status_code == 401
