"""« Annonce retirée » : a removed ad, told to whoever kept it in their favourites."""
from __future__ import annotations

import asyncio
import sqlite3
import time

import pytest
from sqlalchemy import select

from arpent import liveness, store
from arpent.appdb import accounts, db
from arpent.appdb.models import Favorite, Notification
from arpent.schemas import Listing, Money
from arpent.worker import __main__ as worker_main, alerts, favorites, push

T0 = 1_800_000_000
DAY = 86400


@pytest.fixture
def listings(tmp_path, monkeypatch):
    path = tmp_path / "listings.db"
    monkeypatch.setattr(store, "_DEFAULT_PATH", path)
    store.upsert_listings([
        (Listing(site="leboncoin", id=i, url=f"https://www.leboncoin.fr/ad/{i}",
                 title=f"Maison {i}", price=Money(amount=320_000),
                 posted_at="2026-01-01 10:00:00"),
         {"kind": "for_sale"})
        for i in ("sold", "up", "old")
    ], path=path)
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE listings SET city='Annecy', posted_at=?", (T0 - 34 * DAY,))
        conn.execute("UPDATE listings SET removed_at=? WHERE id='sold'", (T0 - DAY,))
        # Removed long ago: outside the look-back, already old news.
        conn.execute("UPDATE listings SET removed_at=? WHERE id='old'", (T0 - 30 * DAY,))
    return path


def _user(email: str) -> str:
    with db.session() as s:
        user = accounts.create_user(s, email, "Camille", "correct horse battery")
        s.commit()
        return user.id


def _fav(user_id: str, listing_id: str, at: int) -> None:
    with db.session() as s:
        s.add(Favorite(user_id=user_id, listing_id=listing_id, snapshot="{}", created_at=at))
        s.commit()


def _notes() -> list[tuple[str, str, str, str, int]]:
    with db.session() as s:
        return [(n.user_id, n.kind, n.listing_id, n.search_name, n.event_at)
                for n in s.scalars(select(Notification).order_by(Notification.user_id))]


def test_each_owner_is_told_once(listings):
    a, b = _user("a@x.fr"), _user("b@x.fr")
    for uid in (a, b):
        for lid in ("sold", "up", "old"):
            _fav(uid, lid, T0 - 40 * DAY)
    with db.session() as s:
        assert favorites.notify_gone(s, now=T0) == 2
    with db.session() as s:
        assert favorites.notify_gone(s, now=T0 + 3600) == 0  # a second look adds nothing
    assert sorted(_notes()) == sorted([
        (a, "gone", "sold", "Favoris", T0 - DAY), (b, "gone", "sold", "Favoris", T0 - DAY)])
    with db.session() as s:
        n = s.scalars(select(Notification)).first()
        assert n is not None
        assert n.title == "Maison sold"
        assert n.detail == ("Retirée après 33 jours en ligne · dernier prix "
                            f"{alerts.euros(320_000)} · Annecy")


def test_a_favourite_added_after_the_removal_is_not_news(listings):
    uid = _user("a@x.fr")
    _fav(uid, "sold", T0 - 3600)
    with db.session() as s:
        assert favorites.notify_gone(s, now=T0) == 0


def test_no_favourite_no_query(listings):
    with db.session() as s:
        assert favorites.notify_gone(s, now=T0) == 0


def test_the_push_names_the_kind():
    n = Notification(id=1, user_id="u", kind="gone", listing_id="sold", event_at=T0,
                     title="Maison", detail="Retirée après 3 jours en ligne",
                     search_name="Favoris")
    assert push.message([n])["title"] == "Annonce retirée · Favoris"


def test_the_worker_checks_the_favourites_first_then_notifies(listings, monkeypatch):
    uid = _user("a@x.fr")
    _fav(uid, "up", T0 - 40 * DAY)
    _fav(uid, "sold", T0 - 40 * DAY)
    seen: dict[str, object] = {}

    async def fake_run(limit=None, *, priority=(), **kw):
        seen["priority"] = sorted(priority)
        return liveness.Pass()

    monkeypatch.setattr(liveness, "run_once", fake_run)
    # The worker reads the clock: removed yesterday, as of now.
    with sqlite3.connect(listings) as conn:
        conn.execute("UPDATE listings SET removed_at=? WHERE id='sold'",
                     (int(time.time()) - DAY,))
    asyncio.run(worker_main.liveness_tick())
    assert seen["priority"] == ["sold", "up"]
    assert [(k, lid) for _, k, lid, _, _ in _notes()] == [("gone", "sold")]


def test_the_worker_skips_it_all_when_turned_off(listings, monkeypatch):
    monkeypatch.setenv("ARPENT_LIVENESS_BATCH", "0")

    async def boom(*a, **kw):
        raise AssertionError("not called")

    monkeypatch.setattr(liveness, "run_once", boom)
    assert asyncio.run(worker_main.liveness_tick()).checked == 0
