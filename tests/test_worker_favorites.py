"""« Annonce retirée » : a removed ad, told to whoever kept it in their favourites."""
from __future__ import annotations

import asyncio
import sqlite3
import time

import pytest
from sqlalchemy import select

from arpent import liveness, store
from arpent.appdb import accounts, db
from arpent.appdb.models import Favorite, Notification, SavedSearch, User
from arpent.schemas import Listing, Money
from arpent.worker import __main__ as worker_main, alerts, favorites, mail, push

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


def test_the_worker_takes_the_ads_without_a_photo_off_the_site(listings, monkeypatch, caplog):
    _fav(_user("a@x.fr"), "up", T0 - 40 * DAY)
    with sqlite3.connect(listings) as conn:
        conn.execute("UPDATE listings SET removed_at=NULL, last_seen_at=?",
                     (int(time.time()) - 30 * DAY,))

    async def fake_run(limit=None, *, priority=(), **kw):
        return liveness.Pass()

    monkeypatch.setattr(liveness, "run_once", fake_run)
    with caplog.at_level("INFO", "arpent.worker"):
        asyncio.run(worker_main.liveness_tick())
        asyncio.run(worker_main.liveness_tick())
    with sqlite3.connect(listings) as conn:
        on = [i for i, in conn.execute("SELECT id FROM listings WHERE removed_at IS NULL")]
    assert on == ["up"]  # someone's favourite
    assert _notes() == []
    assert [r.getMessage() for r in caplog.records] == [
        "liveness: 2 ad(s) without a photo taken off the site, kept as data"]


def test_the_worker_skips_it_all_when_turned_off(listings, monkeypatch):
    monkeypatch.setenv("ARPENT_LIVENESS_BATCH", "0")
    monkeypatch.setattr(liveness, "retire_without_photos", None)  # calling it would fail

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


# ---------- « Baisse de prix »

def _move(path, listing_id, *levels):
    """The ad's price levels, (when, price), the last one its price today."""
    with sqlite3.connect(path) as conn:
        conn.execute("DELETE FROM price_history WHERE listing_id=?", (listing_id,))
        conn.executemany("INSERT INTO price_history (listing_id, observed_at, price) VALUES (?,?,?)",
                         [(listing_id, at, price) for at, price in levels])
        conn.execute("UPDATE listings SET price=? WHERE id=?", (levels[-1][1], listing_id))


def _told(now=T0):
    with db.session() as s:
        return favorites.notify_drops(s, now=now)


def test_a_favourite_that_got_cheaper_is_told_once_to_each_owner(listings):
    a, b = _user("a@x.fr"), _user("b@x.fr")
    _move(listings, "up", (T0 - 40 * DAY, 320_000), (T0 - DAY, 304_000))
    for uid in (a, b):
        _fav(uid, "up", T0 - 10 * DAY)
    assert _told() == 2
    assert _told(T0 + 3600) == 0
    assert sorted(_notes()) == sorted((u, "price_drop", "up", "Favoris", T0 - DAY) for u in (a, b))
    with db.session() as s:
        n = s.scalars(select(Notification)).first()
        assert (n.title, n.search_id) == ("Maison up", None)
        assert n.detail == (f"−5 % : {alerts.euros(320_000)} → {alerts.euros(304_000)} · Annecy")


@pytest.mark.parametrize(("levels", "added"), [
    ([(T0 - 40 * DAY, 320_000)], T0 - 10 * DAY),                                   # never moved
    ([(T0 - 40 * DAY, 300_000), (T0 - DAY, 320_000)], T0 - 10 * DAY),              # a raise
    ([(T0 - 40 * DAY, 320_000), (T0 - DAY, 300_000)], T0 - DAY),                   # kept after it
    ([(T0 - 40 * DAY, 320_000), (T0 - 8 * DAY, 300_000)], T0 - 10 * DAY),          # old news
    ([(T0 - 40 * DAY, 320_000), (T0 - 60, 300_000)], T0 - 10 * DAY),               # not settled
    ([(T0 - 40 * DAY, 320_000), (T0 - DAY, 1)], T0 - 10 * DAY),                    # « 1 € »: no price
    # Down, then up again before anyone was told: no longer true.
    ([(T0 - 40 * DAY, 320_000), (T0 - 2 * DAY, 300_000), (T0 - DAY, 330_000)], T0 - 10 * DAY),
])
def test_moves_that_are_not_told(listings, levels, added):
    _move(listings, "up", *levels)
    _fav(_user("a@x.fr"), "up", added)
    assert _told() == 0


def test_the_smallest_drop_of_the_first_second_of_the_window_is_told(listings):
    edge = T0 - favorites.LOOKBACK_DAYS * DAY
    _move(listings, "up", (T0 - 40 * DAY, 320_000), (edge, 319_999))
    _fav(_user("a@x.fr"), "up", T0 - 10 * DAY)
    assert _told() == 1


def test_drops_are_read_in_chunks(listings, monkeypatch):
    monkeypatch.setattr(favorites, "_CHUNK", 1)
    with sqlite3.connect(listings) as conn:
        conn.execute("UPDATE listings SET removed_at=NULL")
    for lid in ("old", "sold", "up"):
        _move(listings, lid, (T0 - 40 * DAY, 320_000), (T0 - DAY, 304_000))
    assert set(favorites._drops(["old", "sold", "up"], T0 - 2 * DAY, T0)) == {"old", "sold", "up"}


def test_the_title_and_the_detail_of_a_drop_are_cut_and_a_missing_title_is_empty(listings):
    uid = _user("a@x.fr")
    with sqlite3.connect(listings) as conn:
        conn.execute("UPDATE listings SET removed_at=NULL")
        conn.execute("UPDATE listings SET title=?, city=? WHERE id='up'", ("t" * 300, "x" * 400))
        conn.execute("UPDATE listings SET title=NULL WHERE id='sold'")
    for lid in ("sold", "up"):
        _move(listings, lid, (T0 - 40 * DAY, 320_000), (T0 - DAY, 304_000))
        _fav(uid, lid, T0 - 10 * DAY)
    assert _told() == 2
    with db.session() as s:
        notes = {n.listing_id: n for n in s.scalars(select(Notification))}
    assert (notes["sold"].title, notes["up"].title) == ("", "t" * 200)
    assert len(notes["up"].detail) == 300


def test_who_was_told_something_else_or_kept_it_too_late_does_not_silence_the_others(listings):
    assert _told() == 0  # nobody keeps anything
    a, b, c = _user("a@x.fr"), _user("b@x.fr"), _user("c@x.fr")
    _move(listings, "up", (T0 - 40 * DAY, 320_000), (T0 - DAY, 304_000))
    _fav(a, "up", T0)                 # after the drop: not news
    _fav(b, "up", T0 - 10 * DAY)
    _fav(c, "up", T0 - 10 * DAY)
    with db.session() as s:
        # The same ad, the same second, another piece of news.
        s.add(Notification(user_id=b, kind="new_listing", listing_id="up", event_at=T0 - DAY,
                           title="t", detail="d", search_name="Annecy"))
        s.commit()
    assert _told() == 2


def test_two_drops_in_a_row_are_one_piece_of_news(listings):
    _move(listings, "up", (T0 - 40 * DAY, 320_000), (T0 - 2 * DAY, 310_000), (T0 - DAY, 300_000))
    _fav(_user("a@x.fr"), "up", T0 - 10 * DAY)
    assert _told() == 1 and _told(T0 + 60) == 0
    assert _notes()[0][-1] == T0 - DAY


def test_a_removed_favourite_is_told_as_removed_only(listings):
    _move(listings, "sold", (T0 - 40 * DAY, 320_000), (T0 - 2 * DAY, 300_000))
    _fav(_user("a@x.fr"), "sold", T0 - 10 * DAY)
    assert _told() == 0


@pytest.mark.parametrize("kind", ["price_drop", "ai_pick"])
def test_a_drop_already_heard_of_is_not_told_again(listings, kind):
    a, b = _user("a@x.fr"), _user("b@x.fr")
    _move(listings, "up", (T0 - 40 * DAY, 320_000), (T0 - DAY, 304_000))
    for uid in (a, b):
        _fav(uid, "up", T0 - 10 * DAY)
    with db.session() as s:
        s.add(Notification(user_id=a, kind=kind, listing_id="up", event_at=T0 - DAY,
                           title="t", detail="d", search_name="Annecy"))
        s.commit()
    assert _told() == 1  # b only


def test_the_favourites_mail_is_asked_for(listings):
    a, b = _user("a@x.fr"), _user("b@x.fr")
    _move(listings, "up", (T0 - 40 * DAY, 320_000), (T0 - DAY, 304_000))
    with db.session() as s:
        s.get(User, a).favorites_email = True
        s.commit()
    for uid in (a, b):
        _fav(uid, "up", T0 - 10 * DAY)
        _fav(uid, "sold", T0 - 10 * DAY)
    with db.session() as s:
        favorites.notify_drops(s, now=T0)
        favorites.notify_gone(s, now=T0)
        # Of a search deleted since: not a favourite's news, whoever ticked the box.
        s.add(Notification(user_id=a, kind="new_listing", listing_id="old", event_at=T0,
                           title="Autre", detail="d", search_name="Annecy"))
        for n in s.scalars(select(Notification)):
            n.created_at = T0
        s.commit()
    outbox = []
    with db.session() as s:
        assert mail.send_digests(s, T0, send=outbox.append) == 1
        assert mail.send_digests(s, T0, send=outbox.append) == 0
    (msg,) = outbox
    assert msg["To"] == "a@x.fr" and msg["Subject"] == "2 nouveautés sur vos favoris"
    assert "−5 %" in msg.get_content() and "Autre" not in msg.get_content()


def test_the_mail_holds_what_is_unread_and_recent_in_the_order_it_was_found():
    a = _user("a@x.fr")

    def note(listing, **kw):
        return Notification(user_id=a, kind="price_drop", listing_id=listing, event_at=T0, title=f"Bien {listing}",
                            detail="d", search_name=favorites.SEARCH_NAME, **{"created_at": T0, **kw})

    def sent() -> list:
        outbox = []
        with db.session() as s:
            mail.send_digests(s, T0, send=outbox.append)
        return outbox

    with db.session() as s:
        s.get(User, a).favorites_email = True
        # A search somebody called « Favoris », without its e-mail alert.
        search = SavedSearch(user_id=a, name=favorites.SEARCH_NAME, query="city=Annecy")
        s.add(search)
        s.flush()
        s.add_all([note("read", read_at=T0), note("stale", created_at=T0 - mail.FRESH_S - 1),
                   note("of-the-search", search_id=search.id)])
        s.commit()
    assert sent() == []
    with db.session() as s:
        s.add(note("z"))
        s.commit()
    (msg,) = sent()
    assert msg["Subject"] == "1 nouveauté sur vos favoris"
    with db.session() as s:
        for listing in ("y", "b", "x"):
            s.add(note(listing))
            s.flush()
        s.commit()
    (msg,) = sent()
    text = msg.get_content()
    assert text.index("Bien y") < text.index("Bien b") < text.index("Bien x")


def test_a_drop_is_worded_with_its_town_when_it_is_known():
    row = {"cut_pct": 5.2, "old_price": 289_000, "new_price": 274_000}
    alone = favorites.drop_detail(row)
    assert alone.startswith("−5,2 % : ") and alone.endswith("€")
    assert favorites.drop_detail({**row, "city": "Annecy"}) == f"{alone} · Annecy"


def test_a_digest_names_what_it_is_about():
    fav = Notification(kind="price_drop", listing_id="a", title="A", detail="", search_name="Favoris")
    other = Notification(kind="price_drop", listing_id="b", title="B", detail="", search_name="Nancy")
    assert push.message([fav, fav])["title"] == "2 nouveautés sur vos favoris"
    assert push.message([fav, other])["title"] == "2 nouveautés sur vos favoris et vos recherches"
    assert push.message([other, other])["title"] == "2 nouveautés sur vos recherches"
    assert push.message([fav])["title"] == "Baisse de prix · Favoris"


def test_the_worker_tells_drops_and_survives_a_locked_base(listings, monkeypatch):
    now = int(time.time())
    _move(listings, "up", (now - 40 * DAY, 320_000), (now - DAY, 304_000))
    _fav(_user("a@x.fr"), "up", now - 10 * DAY)
    with monkeypatch.context() as m:
        m.setattr(favorites, "_drops", lambda *a: (_ for _ in ()).throw(sqlite3.OperationalError()))
        worker_main.tick()
    assert _notes() == []
    worker_main.tick()
    assert [(k, lid) for _, k, lid, _, _ in _notes()] == [("price_drop", "up")]
