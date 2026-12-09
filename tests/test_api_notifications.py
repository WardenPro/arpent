"""/api/v1/notifications and the alert switches of a saved search (lot 9)."""
from __future__ import annotations

import time

from mcp_scraper.appdb import db
from mcp_scraper.appdb.models import Notification, SavedSearch

from .test_api_chats import app_with, login


def _note(user_id, listing, *, kind="new_listing", read=False, at=1):
    with db.session() as s:
        n = Notification(user_id=user_id, kind=kind, listing_id=listing, event_at=at,
                         title=f"Annonce {listing}", detail="150 000 €", search_name="Nancy",
                         read_at=1 if read else None, created_at=at)
        s.add(n)
        s.commit()
        return n.id


def _uid(c):
    return c.get("/api/v1/me").json()["id"]


def test_switching_alerts_on_starts_from_now():
    app, _ = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    sid = c.post("/api/v1/me/searches", json={"name": "Nancy", "query": "city=Nancy"}).json()["id"]
    assert c.get("/api/v1/me/searches").json()[0]["alert_new"] is False
    before = int(time.time())
    r = c.patch(f"/api/v1/me/searches/{sid}", json={"alert_new": True, "alert_email": True})
    assert r.status_code == 200
    assert (r.json()["alert_new"], r.json()["alert_price_drop"], r.json()["alert_email"]) == (
        True, False, True)
    with db.session() as s:
        mark = s.get(SavedSearch, sid).checked_at
    assert mark >= before
    # Turning a second kind on keeps the watermark where the worker left it.
    c.patch(f"/api/v1/me/searches/{sid}", json={"alert_price_drop": True})
    with db.session() as s:
        assert s.get(SavedSearch, sid).checked_at == mark
    bob = login(app, "b@x.fr")
    assert bob.patch(f"/api/v1/me/searches/{sid}", json={"alert_new": False}).status_code == 404


def test_list_unread_and_mark_read_are_per_person():
    app, _ = app_with([{"text": "ok"}])
    alice, bob = login(app, "a@x.fr"), login(app, "b@x.fr")
    a1 = _note(_uid(alice), "x1", at=10)
    a2 = _note(_uid(alice), "x2", kind="price_drop", at=20)
    _note(_uid(alice), "x3", read=True, at=5)
    b1 = _note(_uid(bob), "y1", at=30)

    body = alice.get("/api/v1/notifications").json()
    assert body["unread"] == 2
    assert [(n["listing_id"], n["read"]) for n in body["items"]] == [
        ("x2", False), ("x1", False), ("x3", True)]
    only = alice.get("/api/v1/notifications", params={"unread_only": True}).json()
    assert [n["id"] for n in only["items"]] == [a2, a1]

    # Bob's id in Alice's request changes nothing for Bob.
    r = alice.post("/api/v1/notifications/read", json={"ids": [a1, b1]})
    assert r.json()["unread"] == 1
    assert bob.get("/api/v1/notifications").json()["unread"] == 1
    assert alice.post("/api/v1/notifications/read", json={}).json()["unread"] == 0
    assert bob.get("/api/v1/notifications").json()["items"][0]["read"] is False
