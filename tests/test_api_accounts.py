"""Accounts over HTTP: access control, CSRF, IDOR, throttling, audit (Lot 3).

The client uses an https base URL: session cookies are `Secure`, and a
cookie jar does not send them over plain http — just like a browser.
"""
from __future__ import annotations

import sqlite3
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from arpent import store
from arpent.api import __main__ as cli, main, ratelimit
from arpent.appdb import accounts, db
from arpent.appdb.models import AuditLog
from arpent.schemas import Listing, Money

PASSWORD = "correct horse battery"


def make_user(email: str, *, admin: bool = False) -> None:
    with db.session() as s:
        accounts.create_user(s, email, email.split("@")[0].title(), PASSWORD, is_admin=admin)
        s.commit()


def client() -> TestClient:
    return TestClient(main.create_app(), base_url="https://testserver")


def logged_in(email: str, *, admin: bool = False) -> TestClient:
    make_user(email, admin=admin)
    c = client()
    r = c.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    return c


def actions() -> list[str]:
    with db.session() as s:
        return [a.action for a in s.scalars(select(AuditLog).order_by(AuditLog.id))]


SNAP = {"id": "lbc1", "title": "T3 vue mer", "price": 250000, "kind": "for_sale",
        "image": "https://img.leboncoin.fr/a.jpg", "city": "La Ciotat"}
# A favourite nobody has worked on yet: the first stage, nothing written.
UNTRACKED = {"stage": "to_review", "note": "", "visit_at": None, "offer_amount": None,
             "price_now": None, "checked_at": None}


@pytest.mark.parametrize("path", [
    "/api/v1/listings", "/api/v1/listings/x", "/api/v1/listings/parse?text=x",
    "/api/v1/img?u=https://img.leboncoin.fr/a.jpg", "/api/v1/me", "/api/v1/me/favorites",
    "/api/v1/admin/users", "/api/v1/nope", "/api/cells", "/api/risks?lat=1&lng=1", "/legacy",
    "/static/map.js",
])
def test_data_needs_a_session(path):
    r = client().get(path)
    assert r.status_code == 401
    assert r.json() == {"detail": "connexion requise"}
    if path.startswith("/api/"):
        assert r.headers["cache-control"] == "private, no-store"
    # Security headers are on the refusal too (the middleware order matters).
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


@pytest.mark.parametrize("path", ["/healthz", "/api/v1/meta", "/api/openapi.json", "/connexion", "/"])
def test_public_paths(path):
    assert client().get(path).status_code in (200, 503)   # 503 = SPA not built


def test_login_sets_a_locked_down_cookie_and_me_works():
    make_user("a@b.fr")
    c = client()
    r = c.post("/api/v1/auth/login", json={"email": "A@b.fr", "password": PASSWORD})
    assert r.status_code == 200
    me = r.json()
    assert me["email"] == "a@b.fr" and me["csrf_token"] and not me["is_admin"]
    cookie = r.headers["set-cookie"].lower()
    for flag in ("httponly", "secure", "samesite=lax", "path=/"):
        assert flag in cookie
    assert r.headers["cache-control"] == "private, no-store"
    profile = c.get("/api/v1/me")
    assert profile.headers["cache-control"] == "private, no-store"
    assert profile.json()["csrf_token"] == me["csrf_token"]
    assert c.get("/api/v1/listings").status_code != 401


def test_plain_http_dev_mode_drops_secure(monkeypatch):
    monkeypatch.setenv("ARPENT_COOKIE_SECURE", "0")
    make_user("a@b.fr")
    r = TestClient(main.create_app()).post("/api/v1/auth/login", json={"email": "a@b.fr", "password": PASSWORD})
    assert "secure" not in r.headers["set-cookie"].lower()


def test_writes_need_the_csrf_header():
    c = logged_in("a@b.fr")
    token = c.headers.pop("X-CSRF-Token")
    r = c.put("/api/v1/me/favorites/lbc1", json=SNAP)
    assert r.status_code == 403
    assert c.put("/api/v1/me/favorites/lbc1", json=SNAP, headers={"X-CSRF-Token": "forged"}).status_code == 403
    assert c.put("/api/v1/me/favorites/lbc1", json=SNAP, headers={"X-CSRF-Token": token}).status_code == 204


def test_logout_revokes_the_session():
    c = logged_in("a@b.fr")
    cookie = c.cookies.get("arpent_session")
    replay = client()
    replay.cookies.set("arpent_session", cookie, domain="testserver.local")
    # The jar does send the copied cookie: the replay is accepted before logout.
    assert replay.get("/api/v1/me").status_code == 200
    assert c.post("/api/v1/auth/logout").status_code == 204
    assert replay.get("/api/v1/me").status_code == 401
    assert actions() == ["login", "logout"]


def test_wrong_password_is_vague_throttled_and_audited():
    make_user("a@b.fr")
    c = client()
    bodies = [{"email": "a@b.fr", "password": "wrong password"}, {"email": "ghost@b.fr", "password": PASSWORD}]
    assert c.post("/api/v1/auth/login", json=bodies[0]).json() == c.post("/api/v1/auth/login", json=bodies[1]).json()
    for _ in range(3):   # 5 failures from this IP in all
        assert c.post("/api/v1/auth/login", json=bodies[0]).status_code == 401
    # Locked out, even with the right password now.
    r = c.post("/api/v1/auth/login", json={"email": "a@b.fr", "password": PASSWORD})
    assert r.status_code == 429
    assert actions().count("login_failed") == 5 and actions()[-1] == "login_throttled"
    ratelimit.LOGIN._hits.clear()
    assert c.post("/api/v1/auth/login", json={"email": "a@b.fr", "password": PASSWORD}).status_code == 200


def test_invites_and_resets_share_the_same_ip_limit(monkeypatch):
    monkeypatch.setattr(ratelimit.REGISTER, "limit", 4)
    c = client()
    body = {"token": "expired", "password": PASSWORD}
    for status in (404, 429):
        assert c.get("/api/v1/auth/invite/expired").status_code == status
        assert c.get("/api/v1/auth/reset/expired").status_code == status
        assert c.post("/api/v1/auth/register", json={**body, "email": "a@b.fr"}).status_code == status
        assert c.post("/api/v1/auth/reset", json=body).status_code == status
    assert c.get("/api/v1/auth/invite/expired").json()["detail"] == "trop de tentatives"
    monkeypatch.setattr("arpent.api.auth.client_ip", lambda request: "192.0.2.2")
    assert c.get("/api/v1/auth/invite/expired").status_code == 404


def test_invite_flow_end_to_end():
    admin = logged_in("admin@b.fr", admin=True)
    r = admin.post("/api/v1/admin/invites", json={"email": "Guest@b.fr", "days": 3})
    assert r.status_code == 201
    token = r.json()["token"]
    assert r.json()["url"].endswith(f"/invitation/{token}")
    guest = client()
    assert guest.get(f"/api/v1/auth/invite/{token}").json()["email"] == "guest@b.fr"
    assert guest.get("/api/v1/auth/invite/nope").status_code == 404
    bad = guest.post("/api/v1/auth/register", json={"token": token, "email": "x@b.fr", "password": PASSWORD})
    assert bad.status_code == 403 and "autre adresse" in bad.json()["detail"]
    ok = guest.post("/api/v1/auth/register", json={"token": token, "email": "guest@b.fr", "name": "Invité",
                                                   "password": PASSWORD})
    assert ok.status_code == 200 and ok.json()["name"] == "Invité"
    assert guest.get("/api/v1/me").status_code == 200          # logged in straight away
    again = client().post("/api/v1/auth/register", json={"token": token, "email": "guest@b.fr", "password": PASSWORD})
    assert again.status_code == 404  # an invite opens one account only
    users = admin.get("/api/v1/admin/users").json()
    assert [u["email"] for u in users] == ["admin@b.fr", "guest@b.fr"]
    assert "password_hash" not in users[0]
    assert actions() == ["login", "invite_created", "register"]


def test_admin_routes_refuse_members():
    c = logged_in("member@b.fr")
    assert c.post("/api/v1/admin/invites", json={}).status_code == 403
    assert c.get("/api/v1/admin/users").status_code == 403


def test_one_user_never_sees_another_users_data():
    alice, bob = logged_in("alice@b.fr"), logged_in("bob@b.fr")
    assert alice.put("/api/v1/me/favorites/lbc1", json=SNAP).status_code == 204
    assert alice.put("/api/v1/me/recent/lbc1", json=SNAP).status_code == 204
    search = alice.post("/api/v1/me/searches", json={"name": "Vue mer", "query": "city=La+Ciotat&q=vue+mer"}).json()
    assert bob.get("/api/v1/me/favorites").json() == []
    assert bob.get("/api/v1/me/recent").json() == []
    assert bob.get("/api/v1/me/searches").json() == []
    # Bob deleting Alice's ids is a no-op, not a deletion.
    assert bob.delete(f"/api/v1/me/searches/{search['id']}").status_code == 204
    assert bob.delete("/api/v1/me/favorites/lbc1").status_code == 204
    assert bob.delete("/api/v1/me/recent").status_code == 204
    assert [s["id"] for s in alice.get("/api/v1/me/searches").json()] == [search["id"]]
    assert alice.get("/api/v1/me/favorites").json() == [{**SNAP, **UNTRACKED}]
    assert len(alice.get("/api/v1/me/recent").json()) == 1


def test_a_favourite_says_its_price_now_and_when_it_was_read(tmp_path, monkeypatch, caplog):
    c = logged_in("a@b.fr")
    c.put("/api/v1/me/favorites/lbc1", json={**SNAP, "price": 300_000})
    path = tmp_path / "listings.db"
    monkeypatch.setattr(store, "_DEFAULT_PATH", path)
    store.upsert_listings([(Listing(site="leboncoin", id="lbc1", url="https://x/1", title="M",
                                    price=Money(amount=285_000)), {"kind": "for_sale"})], path=path)
    (fav,) = c.get("/api/v1/me/favorites").json()
    assert (fav["price"], fav["price_now"]) == (300_000, 285_000)
    assert fav["checked_at"] == pytest.approx(time.time(), abs=60)

    c.put("/api/v1/me/favorites/lbc2", json={**SNAP, "id": "lbc2", "price": 200_000})
    store.upsert_listings([(Listing(site="leboncoin", id="lbc2", url="https://x/2", title="M",
                                    price=Money(amount=190_000)), {"kind": "for_sale"})], path=path)
    assert {f["price"]: f["price_now"] for f in c.get("/api/v1/me/favorites").json()} == {
        300_000: 285_000, 200_000: 190_000}
    c.delete("/api/v1/me/favorites/lbc2")

    def locked(ids):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr("arpent.api.routers.me.prices_now", locked)
    (fav,) = c.get("/api/v1/me/favorites").json()
    assert (fav["price"], fav["price_now"], fav["checked_at"]) == (300_000, None, None)
    assert "favorites: prices not read: OperationalError" in [r.getMessage() for r in caplog.records]


def test_the_favourites_mail_is_each_persons_own_choice():
    alice, bob = logged_in("alice@b.fr"), logged_in("bob@b.fr")
    assert alice.get("/api/v1/me/alerts").json() == {"favorites_email": False}
    assert alice.put("/api/v1/me/alerts", json={"favorites_email": True}).json() == {"favorites_email": True}
    assert alice.get("/api/v1/me/alerts").json() == {"favorites_email": True}
    assert bob.get("/api/v1/me/alerts").json() == {"favorites_email": False}
    assert alice.put("/api/v1/me/alerts", json={}).status_code == 422


def test_favorites_upsert_validate_and_cap(monkeypatch):
    c = logged_in("a@b.fr")
    assert c.put("/api/v1/me/favorites/other", json=SNAP).status_code == 400
    assert c.put("/api/v1/me/favorites/lbc1", json={**SNAP, "image": "javascript:x"}).status_code == 422
    assert c.put("/api/v1/me/favorites/lbc1", json=SNAP).status_code == 204
    assert c.put("/api/v1/me/favorites/lbc1", json={**SNAP, "price": 1}).status_code == 204
    assert c.get("/api/v1/me/favorites").json()[0]["price"] == 1
    monkeypatch.setattr("arpent.api.routers.me.MAX_FAVORITES", 1)
    assert c.put("/api/v1/me/favorites/lbc2", json={**SNAP, "id": "lbc2"}).status_code == 409
    assert c.delete("/api/v1/me/favorites/lbc1").status_code == 204
    assert c.get("/api/v1/me/favorites").json() == []


def test_a_favourite_is_tracked_field_by_field():
    c = logged_in("a@b.fr")
    c.put("/api/v1/me/favorites/lbc1", json=SNAP)
    url = "/api/v1/me/favorites/lbc1"
    assert c.patch(url, json={"stage": "visit"}).json() == {**SNAP, **UNTRACKED, "stage": "visit"}
    note = "Rappeler l'agence :\n- charges ?\n- toiture  "
    tracked = {**UNTRACKED, "stage": "visit", "note": note, "visit_at": 1_800_000_000,
               "offer_amount": 240_000}
    r = c.patch(url, json={k: tracked[k] for k in ("note", "visit_at", "offer_amount")})
    assert r.status_code == 200 and r.json() == {**SNAP, **tracked}   # as typed, spaces included
    # An empty patch, or a null stage or note, changes nothing…
    assert c.patch(url, json={}).json() == {**SNAP, **tracked}
    assert c.patch(url, json={"stage": None, "note": None}).json() == {**SNAP, **tracked}
    # …pressing the heart again elsewhere only refreshes the snapshot…
    assert c.put(url, json={**SNAP, "price": 1}).status_code == 204
    assert c.get("/api/v1/me/favorites").json() == [{**SNAP, "price": 1, **tracked}]
    # …and null clears a date or an amount, an empty text the note.
    cleared = c.patch(url, json={"visit_at": None}).json()
    assert cleared["visit_at"] is None and cleared["offer_amount"] == 240_000
    assert c.patch(url, json={"offer_amount": None, "note": ""}).json() == {
        **SNAP, "price": 1, **UNTRACKED, "stage": "visit"}
    # Removed then kept again: a new start.
    assert c.delete(url).status_code == 204
    assert c.patch(url, json={"stage": "offer"}).status_code == 404
    c.put(url, json=SNAP)
    assert c.get("/api/v1/me/favorites").json() == [{**SNAP, **UNTRACKED}]


@pytest.mark.parametrize("body,status", [
    ({"note": "x" * 4000}, 200),
    ({"note": "x" * 4001}, 422),
    ({"note": "a\x00b"}, 200),
    ({"stage": "bought"}, 422),
    ({"visit_at": 0}, 200),
    ({"visit_at": -1}, 422),
    ({"visit_at": 2_147_483_647}, 200),
    ({"visit_at": 2_147_483_648}, 422),
    ({"offer_amount": 1}, 200),
    ({"offer_amount": 0}, 422),
    ({"offer_amount": 1_000_000_000}, 200),
    ({"offer_amount": 1_000_000_001}, 422),
])
def test_tracking_limits_are_the_servers(body, status):
    c = logged_in("a@b.fr")
    c.put("/api/v1/me/favorites/lbc1", json=SNAP)
    r = c.patch("/api/v1/me/favorites/lbc1", json=body)
    assert r.status_code == status
    kept = {**UNTRACKED, **body} if status == 200 else UNTRACKED
    kept["note"] = kept["note"].replace("\x00", "")
    assert c.get("/api/v1/me/favorites").json() == [{**SNAP, **kept}]


def test_another_users_favourite_is_not_found_and_not_touched():
    alice, bob = logged_in("alice@b.fr"), logged_in("bob@b.fr")
    url = "/api/v1/me/favorites/lbc1"
    alice.put(url, json=SNAP)
    alice.patch(url, json={"note": "à moi", "stage": "offer"})
    r = bob.patch(url, json={"note": "à Bob", "stage": "discarded"})
    assert r.status_code == 404 and "à moi" not in r.text
    # Bob keeping the same ad has his own tracking, and does not see hers.
    bob.put(url, json=SNAP)
    assert bob.get("/api/v1/me/favorites").json() == [{**SNAP, **UNTRACKED}]
    bob.patch(url, json={"note": "à Bob"})
    mine = alice.get("/api/v1/me/favorites").json()
    assert [(f["note"], f["stage"]) for f in mine] == [("à moi", "offer")]
    token = alice.headers.pop("X-CSRF-Token")
    assert alice.patch(url, json={"note": "forgée"}).status_code == 403
    alice.headers["X-CSRF-Token"] = token


def test_a_note_is_never_logged(caplog):
    caplog.set_level("DEBUG")
    c = logged_in("a@b.fr")
    c.put("/api/v1/me/favorites/lbc1", json=SNAP)
    secret = "salaire-4242"
    assert c.patch("/api/v1/me/favorites/lbc1", json={"note": secret}).status_code == 200
    assert c.patch("/api/v1/me/favorites/lbc1", json={"note": secret * 1000}).status_code == 422
    assert c.patch("/api/v1/me/favorites/autre", json={"note": secret}).status_code == 404
    assert secret not in caplog.text
    with db.session() as s:
        assert not [a for a in s.scalars(select(AuditLog)) if secret in (a.detail or "")]


def test_recent_views_keep_the_newest(monkeypatch):
    c = logged_in("a@b.fr")
    t = iter(range(1_000, 2_000))
    monkeypatch.setattr("arpent.api.routers.me.now", lambda: next(t))
    monkeypatch.setattr("arpent.appdb.models.now", lambda: next(t))
    for i in range(55):
        assert c.put(f"/api/v1/me/recent/a{i}", json={**SNAP, "id": f"a{i}"}).status_code == 204
    c.put("/api/v1/me/recent/a3", json={**SNAP, "id": "a3"})     # seen again: back on top
    shown = [r["id"] for r in c.get("/api/v1/me/recent").json()]
    assert len(shown) == 20 and shown[:2] == ["a3", "a54"]
    with db.session() as s:
        from arpent.appdb.models import RecentView
        kept = {r.listing_id for r in s.scalars(select(RecentView))}
    assert len(kept) == 50 and "a3" in kept and "a4" not in kept
    assert c.delete("/api/v1/me/recent").status_code == 204
    assert c.get("/api/v1/me/recent").json() == []


@pytest.mark.parametrize("query,status", [
    ("city=La+Ciotat&q=vue+mer&vue=carte", 201),
    ("", 201),
    ("evil=1", 400),
    ("price_max=-5", 400),
    ("city=a&city=b", 400),
])
def test_saved_searches_must_be_runnable(query, status):
    c = logged_in("a@b.fr")
    assert c.post("/api/v1/me/searches", json={"name": "x", "query": query}).status_code == status


def test_saved_searches_cap(monkeypatch):
    c = logged_in("a@b.fr")
    monkeypatch.setattr("arpent.api.routers.me.MAX_SEARCHES", 1)
    assert c.post("/api/v1/me/searches", json={"name": "a", "query": ""}).status_code == 201
    assert c.post("/api/v1/me/searches", json={"name": "b", "query": ""}).status_code == 409


def test_cli_creates_the_admin_and_invites(monkeypatch, capsys):
    monkeypatch.setenv("ARPENT_ADMIN_PASSWORD", PASSWORD)
    monkeypatch.setenv("ARPENT_PUBLIC_URL", "https://arpent.example/")
    cli.main(["create-admin", "--email", "Root@b.fr", "--name", "Root"])
    assert "root@b.fr" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="existe déjà"):
        cli.main(["create-admin", "--email", "root@b.fr"])
    cli.main(["invite", "--email", "friend@b.fr", "--days", "2"])
    url = capsys.readouterr().out.strip()
    assert url.startswith("https://arpent.example/invitation/")
    with pytest.raises(SystemExit, match="invalide"):
        cli.main(["invite", "--email", "nope"])
    assert client().get(f"/api/v1/auth/invite/{url.rsplit('/', 1)[1]}").json()["email"] == "friend@b.fr"
    assert actions() == ["admin_created", "invite_created"]


def _fail_login(c: TestClient, email: str, ip: str) -> int:
    body = {"email": email, "password": "wrong password"}
    return c.post("/api/v1/auth/login", json=body, headers={"X-Forwarded-For": ip}).status_code


def _audited_ips() -> list[str | None]:
    with db.session() as s:
        return [a.ip for a in s.scalars(select(AuditLog).order_by(AuditLog.id))]


def test_behind_a_trusted_proxy_each_visitor_has_its_own_address(monkeypatch):
    # The test client's peer plays the reverse proxy (Caddy in deploy/).
    monkeypatch.setenv("ARPENT_TRUSTED_PROXIES", "testclient")
    make_user("a@b.fr")
    c = client()
    for n in range(5):   # a stranger hammering other addresses from one IP
        assert _fail_login(c, f"ghost{n}@b.fr", "203.0.113.9") == 401
    assert _fail_login(c, "ghost9@b.fr", "203.0.113.9") == 429
    # …does not lock out someone else coming through the same proxy.
    r = c.post("/api/v1/auth/login", json={"email": "a@b.fr", "password": PASSWORD},
               headers={"X-Forwarded-For": "198.51.100.4"})
    assert r.status_code == 200
    assert _audited_ips()[-1] == "198.51.100.4"


def test_x_forwarded_for_from_an_untrusted_peer_is_ignored():
    # Default trust is loopback only: the test client is not a proxy, so a
    # forged header can neither dodge the rate limit nor fake the audit log.
    make_user("a@b.fr")
    c = client()
    for n in range(5):
        assert _fail_login(c, "a@b.fr", f"203.0.113.{n}") == 401
    assert _fail_login(c, "zz@b.fr", "198.51.100.77") == 429
    assert "203.0.113.0" not in _audited_ips()
