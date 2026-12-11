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


# ---------- the detail line, word by word

@pytest.mark.parametrize(("row", "text"), [
    ({"posted_at": T0, "removed_at": T0 + DAY, "price": 1000, "city": "Annecy"},
     f"Retirée après 1 jour en ligne · dernier prix {alerts.euros(1000)} · Annecy"),
    ({"posted_at": T0, "removed_at": T0 + 2 * DAY}, "Retirée après 2 jours en ligne"),
    ({"first_seen_at": T0, "removed_at": T0 + DAY // 3}, "Retirée après 0 jour en ligne"),
    ({"removed_at": T0, "price": 0, "city": ""}, "Retirée du site"),
    ({"removed_at": T0, "city": "Lyon"}, "Retirée du site · Lyon"),
])
def test_detail(row, text):
    assert favorites.detail(row) == text


def test_detail_is_cut_to_fit():
    assert len(favorites.detail({"removed_at": T0, "city": "x" * 400})) == 300


# ---------- which removals count

def test_the_look_back_edge_and_the_favourite_of_the_same_second(listings):
    uid = _user("a@x.fr")
    edge = T0 - favorites.LOOKBACK_DAYS * DAY
    with sqlite3.connect(listings) as conn:
        conn.execute("UPDATE listings SET removed_at=? WHERE id='old'", (edge,))
        conn.execute("UPDATE listings SET removed_at=? WHERE id='up'", (edge - 1,))
    _fav(uid, "old", edge - 1)       # removed exactly at the edge: told
    _fav(uid, "up", edge - 2)        # a second before it: old news
    _fav(uid, "sold", T0 - DAY)      # favourite of the very second it left: not news
    with db.session() as s:
        assert favorites.notify_gone(s, now=T0) == 1
    assert [(lid, at) for _, _, lid, _, at in _notes()] == [("old", edge)]
    with db.session() as s:
        n = s.scalars(select(Notification)).one()
        assert (n.search_id, n.kind, n.search_name) == (None, "gone", "Favoris")


def test_a_title_is_cut_and_a_missing_one_is_empty(listings):
    uid = _user("a@x.fr")
    with sqlite3.connect(listings) as conn:
        conn.execute("UPDATE listings SET title=?, removed_at=? WHERE id='up'",
                     ("t" * 300, T0 - DAY))
        conn.execute("UPDATE listings SET title=NULL WHERE id='sold'")
    for lid in ("sold", "up"):
        _fav(uid, lid, T0 - 40 * DAY)
    with db.session() as s:
        assert favorites.notify_gone(s, now=T0) == 2
    with db.session() as s:
        titles = {n.listing_id: n.title for n in s.scalars(select(Notification))}
    assert titles == {"sold": "", "up": "t" * 200}


def test_no_removed_favourite_adds_nothing(listings):
    uid = _user("a@x.fr")
    _fav(uid, "up", T0 - 40 * DAY)
    with db.session() as s:
        assert favorites.notify_gone(s, now=T0) == 0
    assert _notes() == []


def test_the_real_clock_when_none_is_given(listings):
    uid = _user("a@x.fr")
    now = int(time.time())
    with sqlite3.connect(listings) as conn:
        conn.execute("UPDATE listings SET removed_at=? WHERE id='sold'", (now - DAY,))
    _fav(uid, "sold", now - 40 * DAY)
    with db.session() as s:
        assert favorites.notify_gone(s) == 1


def test_favourites_are_read_in_chunks(listings, monkeypatch):
    monkeypatch.setattr(favorites, "_CHUNK", 1)
    got = favorites._removed(["old", "sold", "up"], T0 - 40 * DAY)
    assert sorted(got) == ["old", "sold"]
    assert got["sold"]["removed_at"] == T0 - DAY
    assert set(got["sold"]) == {"id", "title", "price", "city", "posted_at",
                                "first_seen_at", "removed_at"}


def test_favourite_ids_are_distinct(listings):
    a, b = _user("a@x.fr"), _user("b@x.fr")
    for uid in (a, b):
        _fav(uid, "up", T0)
    _fav(a, "sold", T0)
    with db.session() as s:
        assert sorted(favorites.favourite_ids(s)) == ["sold", "up"]


def test_only_a_gone_notification_counts_as_told(listings):
    a, b = _user("a@x.fr"), _user("b@x.fr")
    for uid in (a, b):
        _fav(uid, "sold", T0 - 40 * DAY)
    with db.session() as s:
        # A price drop of the same ad, the same second: another piece of news.
        s.add(Notification(user_id=a, kind="price_drop", listing_id="sold",
                           event_at=T0 - DAY, title="t", detail="d", search_name="x"))
        s.commit()
    with db.session() as s:
        assert favorites.notify_gone(s, now=T0) == 2


def test_one_owner_skipped_does_not_stop_the_next(listings):
    a, b, c = _user("a@x.fr"), _user("b@x.fr"), _user("c@x.fr")
    _fav(a, "sold", T0 - 40 * DAY)
    with db.session() as s:
        assert favorites.notify_gone(s, now=T0) == 1      # a is told
    _fav(b, "sold", T0)               # b kept it after it left: skipped
    _fav(c, "sold", T0 - 40 * DAY)    # c is still to be told
    with db.session() as s:
        assert favorites.notify_gone(s, now=T0) == 1
    assert sorted(uid for uid, *_ in _notes()) == sorted([a, c])
