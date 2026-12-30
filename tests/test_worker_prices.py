"""The worker's own re-reading of prices (worker/prices.py): what is read, in which
order, what it may cost, and what a failed page leaves untouched.

The MCP server is a stand-in that writes listings.db through `store` and
`freshness`, and the ledger through `budget`, as the real one does; no network."""
from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import select

from arpent import budget, freshness, store
from arpent.appdb import accounts, db
from arpent.appdb.models import Favorite, PriceReading, PriceWatchDay, SavedSearch, User
from arpent.filters import SearchFilters
from arpent.schemas import Listing, Location, Money, SearchResult
from arpent.worker import __main__ as worker_main, favorites, prices

DAY = 86400
PAGE = 0.0015


def _listing(lid, price=300_000, city="Nancy", zipcode="54000", site="leboncoin"):
    return Listing(site=site, id=lid, url=f"https://www.leboncoin.fr/ad/ventes_immobilieres/{lid}",
                   title=f"Maison {lid}", price=Money(amount=price),
                   location=Location(city=city, zipcode=zipcode))


@pytest.fixture(autouse=True)
def base(tmp_path, monkeypatch):
    path = tmp_path / "listings.db"
    monkeypatch.setattr(store, "_DEFAULT_PATH", path)
    monkeypatch.setattr(prices.brd_secrets, "backends",
                        lambda: {"unlocker": True, "residential": False, "datacenter": False})
    budget.reset(persisted=False)
    yield path
    budget.reset(persisted=False)


def _store(path, lid, *, age_h=48.0, surface=80.0, kind="for_sale", removed=False, **kw):
    store.upsert_listings([(_listing(lid, **kw), {"kind": kind, "surface": surface})], path=path)
    seen = int(time.time() - age_h * 3600)
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE listings SET last_seen_at=?, removed_at=? WHERE id=?",
                     (seen, seen if removed else None, lid))
        conn.execute("UPDATE price_history SET observed_at=?, last_observed_at=? WHERE listing_id=?",
                     (seen - DAY, seen, lid))


def _row(path, lid):
    with sqlite3.connect(path) as conn:
        return conn.execute("SELECT price, removed_at, last_seen_at FROM listings WHERE id=?",
                            (lid,)).fetchone()


def _user(email="a@x.fr", disabled=False, admin=False):
    with db.session() as s:
        user = accounts.create_user(s, email, "Camille", "correct horse battery", is_admin=admin)
        user.disabled = disabled
        s.commit()
        return user.id


def _fav(uid, *ids, at=None):
    with db.session() as s:
        for lid in ids:
            s.add(Favorite(user_id=uid, listing_id=lid, snapshot="{}",
                           created_at=at or int(time.time()) - 10 * DAY))
        s.commit()


def _search(uid, query="city=Nancy", **kw):
    with db.session() as s:
        s.add(SavedSearch(user_id=uid, name="Nancy", query=query,
                          alert_new=kw.get("new", True), alert_price_drop=kw.get("drop", False),
                          watch=kw.get("watch", False)))
        s.commit()


def _day():
    with db.session() as s:
        return s.scalars(select(PriceWatchDay).order_by(PriceWatchDay.day.desc())).first()


def _reading(target):
    with db.session() as s:
        return s.get(PriceReading, target)


class Server:
    """The MCP server: `sells` is what leboncoin shows, id → price."""

    lost_calls = 0

    def __init__(self, sells=None, *, error=False, down=False, pages=1):
        self.sells, self.error, self.down, self.pages = sells or {}, error, down, pages
        self.calls = []

    def tools(self, policy):
        return self._open(policy)

    @asynccontextmanager
    async def _open(self, policy):
        self.policy = policy
        yield None if self.down else self

    async def call(self, name, args):
        assert self.policy.allow_paid and self.policy.allowlist == {name}
        self.calls.append((name, args))
        if self.error:
            return json.dumps({"error": "blocked"}), True
        budget.add_unlocker_request(self.pages)
        if name == "get_listing":
            lid = args["url"].rsplit("/", 1)[1]
            if lid not in self.sells:
                return json.dumps({"error": "could not extract listing"}), True
            store.upsert_listings([(_listing(lid, self.sells[lid]), {"kind": "for_sale"})],
                                  path=store._DEFAULT_PATH)
        else:
            found = [_listing(lid, p) for lid, p in self.sells.items()]
            store.upsert_listings([(f, {"kind": args["filters"]["kind"]}) for f in found],
                                  path=store._DEFAULT_PATH)
            req = freshness.request_of("leboncoin", args.get("query"),
                                       SearchFilters.model_validate(args["filters"]), 1, 1)
            freshness.record(req, SearchResult(site="leboncoin", query={}, total=len(found),
                                               scanned=len(found), listings=found))
        return "{}", False


def run(server, now=None):
    return asyncio.run(prices.run_once(lambda: server, now=now))


# ---------- the favourites

def test_a_favourite_is_read_again_and_its_drop_is_told(base):
    uid = _user()
    _store(base, "a", price=300_000)
    _fav(uid, "a")
    server = Server({"a": 285_000})
    result = run(server)
    assert (result.calls, result.favorites, result.stopped) == (1, 1, None)
    assert server.calls == [("get_listing", {
        "url": "https://www.leboncoin.fr/ad/ventes_immobilieres/a", "backend": "unlocker"})]
    assert _row(base, "a")[0] == 285_000
    day = _day()
    assert (day.favorites, day.areas, day.ceiling_usd, day.stopped) == (1, 0, 0.10, None)
    assert day.usd == pytest.approx(PAGE)
    with db.session() as s:
        assert favorites.notify_drops(s, now=int(time.time()) + 300) == 1
    # Read today: left alone, whoever asks.
    assert run(server).calls == 0


def test_what_is_not_worth_a_page_is_skipped(base):
    uid, gone = _user(), _user("off@x.fr", disabled=True)
    _store(base, "fresh", age_h=2)
    _store(base, "removed", removed=True)
    _store(base, "car", kind="car")
    _store(base, "elsewhere", site="seloger")  # its pages need the residential zone
    _store(base, "disabled")
    _fav(uid, "fresh", "removed", "car", "elsewhere", "unknown")
    _fav(gone, "disabled")
    server = Server()
    assert run(server).calls == 0 and server.calls == []


def test_the_oldest_reading_goes_first_and_a_pass_is_short(base, monkeypatch):
    uid = _user()
    monkeypatch.setattr(prices, "CALLS_PER_PASS", 2)
    for lid, age, town in (("a", 30, "Nancy"), ("b", 90, "Metz"), ("c", 60, "Toul")):
        _store(base, lid, age_h=age, city=town)
        _fav(uid, lid)
    server = Server({"a": 1, "b": 1, "c": 1})
    run(server)
    assert [a["url"][-1] for _, a in server.calls] == ["b", "c"]
    run(server)
    assert [a["url"][-1] for _, a in server.calls] == ["b", "c", "a"]


def test_an_ad_several_people_keep_is_read_once(base):
    a, b = _user(), _user("b@x.fr")
    _store(base, "x")
    _fav(a, "x")
    _fav(b, "x")
    assert run(Server({"x": 1})).calls == 1
    with db.session() as s:
        assert len(s.scalars(select(PriceReading)).all()) == 1


def test_nobody_goes_past_their_daily_allowance(base, monkeypatch):
    monkeypatch.setenv("ARPENT_PRICE_WATCH_PER_USER", "2")
    greedy, other = _user(), _user("b@x.fr")
    for i in range(5):
        _store(base, f"g{i}", age_h=100, city=f"Ville {i}")
        _fav(greedy, f"g{i}")
    _store(base, "o", age_h=30, city="Metz")
    _fav(other, "o")
    server = Server({f"g{i}": 1 for i in range(5)} | {"o": 1})
    assert run(server).favorites == 3
    # Taken out and put back, a favourite does not give a reading back.
    with db.session() as s:
        s.query(Favorite).filter_by(user_id=greedy).delete()
        s.commit()
    _fav(greedy, *(f"g{i}" for i in range(5)))
    assert run(server).calls == 0
    # Kept by someone with room left, an ad is still read, at their charge.
    _fav(other, "g4")
    assert run(server).calls == 1
    assert _reading("g4").user_id == other


# ---------- one page for several

def test_favourites_of_one_town_share_a_page(base):
    uid = _user()
    for lid, m2 in (("a", 70.4), ("b", 82.0), ("c", 90.5)):
        _store(base, lid, surface=m2, city="Nancy 54000")
        _fav(uid, lid)
    server = Server({"a": 1, "b": 2})
    result = run(server)
    assert (result.calls, result.favorites) == (1, 2)
    assert server.calls == [("search", {
        "site": "leboncoin", "limit": 1, "backend": "unlocker", "max_age_days": 0,
        "filters": {"kind": "for_sale", "city": "Nancy", "zipcode": "54000",
                    "surface_min": 70, "surface_max": 91}})]
    # The one the page did not hold is read on its own, at the very next pass.
    server = Server({"c": 3})
    assert run(server).favorites == 1
    assert [name for name, _ in server.calls] == ["get_listing"]
    assert _row(base, "c")[:2] == (3, None)


def test_favourites_of_one_town_share_a_page_whatever_their_labels(base):
    """The neighbourhood a site writes after the postcode is no other town."""
    uid = _user()
    for lid, m2, city in (("a", 70.0, "Saint-Herblain 44800"), ("b", 82.0, "St-Herblain 44800 Centre"),
                          ("c", 90.0, "SAINT HERBLAIN 44800 Bourg - Preux")):
        _store(base, lid, surface=m2, city=city, zipcode="44800")
        _fav(uid, lid)
    server = Server({"a": 1, "b": 2, "c": 3})
    result = run(server)
    assert (result.calls, result.favorites) == (1, 3)
    (name, args), = server.calls
    assert (name, args["filters"]["city"]) == ("search", "Saint-Herblain")


def test_a_label_that_names_no_town_is_read_on_its_own(base):
    uid = _user()
    for lid in ("a", "b"):
        _store(base, lid, city="-")
        _fav(uid, lid)
    server = Server({"a": 1, "b": 1})
    run(server)
    assert [name for name, _ in server.calls] == ["get_listing", "get_listing"]


def test_a_page_is_shared_only_when_it_would_hold_them_all(base, monkeypatch):
    monkeypatch.setattr(prices, "SHARED_MAX", 3)
    uid = _user()
    for lid, m2 in (("s1", 20.0), ("s2", 22.0), ("l1", 200.0), ("l2", 210.0)):
        # The group seen first is read first: an hour apart, not whichever
        # side of a second's end the two were stored on.
        _store(base, lid, surface=m2, age_h=49.0 if m2 >= 200 else 48.0)
        _fav(uid, lid)
    _store(base, "other", surface=100.0)  # five ads in town: too many for one page
    server = Server({"s1": 1, "s2": 1, "l1": 1, "l2": 1})
    run(server)
    assert [(a["filters"]["surface_min"], a["filters"]["surface_max"])
            for _, a in server.calls] == [(200, 210), (20, 22)]


def test_two_ads_a_page_would_not_hold_are_read_apart(base, monkeypatch):
    monkeypatch.setattr(prices, "SHARED_MAX", 1)
    uid = _user()
    for lid in ("a", "b"):
        _store(base, lid)
        _fav(uid, lid)
    server = Server({"a": 1, "b": 1})
    assert run(server).favorites == 2 and _day().favorites == 2
    assert [name for name, _ in server.calls] == ["get_listing", "get_listing"]


def test_an_allowance_of_nothing_reads_nothing(base, monkeypatch):
    monkeypatch.setenv("ARPENT_PRICE_WATCH_PER_USER", "0")
    _store(base, "a")
    _fav(_user(), "a")
    assert run(Server({"a": 1})).calls == 0


def test_whoever_used_the_least_pays_for_an_ad_they_share():
    allowance = prices.Allowance(["a", "a", "b"], cap=3)
    assert [allowance.payer(["a", "b"]) for _ in range(4)] == ["b", "a", "b", None]


def test_what_a_reading_leaves_behind(base):
    uid = _user()
    now = int(time.time())
    _store(base, "a")
    _store(base, "b")
    _fav(uid, "a", "b")
    _search(uid, "city=Metz")
    with db.session() as s:
        s.add(PriceReading(target="a", user_id=uid, tried_at=now - 9 * DAY, misses=3))
        s.commit()
    run(Server({"a": 1}), now=now)
    # Found, the ad starts afresh; missing from the shared page, it is alone for a month.
    assert (_reading("a").tried_at, _reading("a").misses) == (now, 0)
    b = _reading("b")
    assert (b.tried_at, b.misses, b.alone_until) == (0, 0, now + 30 * DAY)
    with db.session() as s:
        area, = s.scalars(select(PriceReading.target).where(PriceReading.target.like("search:%")))
    assert len(area) == len("search:") + 40


def test_an_ad_missing_from_a_shared_page_was_never_read(base):
    uid = _user()
    for lid in ("a", "b"):
        _store(base, lid)
        _fav(uid, lid)
    server = Server({"a": 1})
    assert run(server).favorites == 1 and [n for n, _ in server.calls] == ["search"]
    assert (_reading("b").tried_at, _reading("b").misses) == (0, 0)


def test_an_ad_read_on_its_own_goes_back_to_the_shared_pages_after_a_month(base):
    uid = _user()
    now = int(time.time())
    for lid in ("a", "b"):
        _store(base, lid)
        _fav(uid, lid)
    run(Server({"a": 1}), now=now)
    server = Server({"a": 1, "b": 1})
    run(server, now=now + prices.ALONE_DAYS * DAY)
    assert [name for name, _ in server.calls] == ["search"]


@pytest.mark.parametrize("left, tool", [(1, "get_listing"), (0, "search")])
def test_the_month_alone_ends_on_its_second_for_an_ad_read_since(base, left, tool):
    uid = _user()
    now = int(time.time())
    for lid in ("a", "b"):
        _store(base, lid)
        _fav(uid, lid)
    with db.session() as s:
        for lid in ("a", "b"):
            s.add(PriceReading(target=lid, user_id=uid, tried_at=now - 2 * DAY,
                               alone_until=now + left))
        s.commit()
    assert {r.tool for r in prices.plan(db.session, now)} == {tool}


def test_two_towns_of_the_same_name_do_not_share_a_page(base):
    uid = _user()
    for lid, zipcode in (("a", "93200"), ("b", "97400")):
        _store(base, lid, city="Saint-Denis", zipcode=zipcode)
        _fav(uid, lid)
    server = Server({"a": 1, "b": 1})
    run(server)
    assert [name for name, _ in server.calls] == ["get_listing", "get_listing"]


def test_an_ad_without_a_town_has_none(base):
    assert prices._town({"city": None}) == ""
    assert prices._town({"city": "Nantes 44000"}) == "Nantes"


def test_a_page_holds_as_many_ads_as_its_limit(base, monkeypatch):
    monkeypatch.setattr(prices, "SHARED_MAX", 3)
    uid = _user()
    for lid, m2 in (("a", 80.0), ("b", 82.0), ("c", 84.0)):
        _store(base, lid, surface=m2)
        _fav(uid, lid)
    server = Server({"a": 1, "b": 1, "c": 1})
    run(server)
    assert [name for name, _ in server.calls] == ["search"]


# ---------- the areas

def test_a_saved_search_reads_its_newest_page_once_for_all(base):
    a, b = _user(), _user("b@x.fr")
    _search(a, "city=Nancy&dpe_max=C&price_max=400000")
    _search(b, "city=Nancy&price_max=400000&dpe_max=C&vue=carte")
    server = Server({"n": 200_000})
    result = run(server)
    assert (result.calls, result.areas, result.favorites) == (1, 1, 0)
    (name, args), = server.calls
    assert name == "search"
    assert args["filters"] == {"kind": "for_sale", "city": "Nancy", "price_max": 400_000}
    assert (args["limit"], args["max_age_days"]) == (1, 0.9)
    assert run(server).calls == 0
    assert _day().areas == 1


def test_two_searches_of_one_area_in_other_words_are_two_readings(base):
    uid = _user()
    _search(uid, "city=Nancy&q=jardin")
    _search(uid, "city=Nancy&q=balcon")
    server = Server({"n": 200_000})
    assert run(server).areas == 2 and _day().areas == 2
    assert sorted(args["query"] for _, args in server.calls) == ["balcon", "jardin"]


def test_a_search_that_left_no_sweep_is_not_a_reading(base):
    class Silent(Server):
        async def call(self, name, args):
            self.calls.append((name, args))
            return "{}", False

    _search(_user(), "city=Nancy")
    result = run(Silent())
    assert (result.calls, result.areas) == (1, 0)


def test_an_area_somebody_read_today_is_not_paid_again(base):
    uid = _user()
    _search(uid, "city=Nancy&price_max=400000")
    req = freshness.request_of("leboncoin", None, SearchFilters(kind="for_sale", city="Nancy"), 1, 20)
    freshness.record(req, SearchResult(site="leboncoin", query={}, total=900, scanned=35,
                                       listings=[_listing("n")]))
    assert run(Server()).calls == 0


@pytest.mark.parametrize(("query", "kw"), [
    ("city=Nancy", {"new": False}),    # no alert
    ("price_max=100000", {}),          # no place: the whole country
    ("kind=car&city=Nancy", {}),
])
def test_searches_left_alone(base, query, kw):
    _search(_user(), query, **kw)
    assert run(Server()).calls == 0


def test_a_veille_that_reads_the_index_only_gets_its_area_read(base):
    """A member's veille never searches live: ticking it must not make the area
    less fresh than a plain alert does."""
    _search(_user(), "city=Nancy", watch=True)
    _search(_user("b@x.fr"), "city=Metz", watch=True, new=False)  # the veille is the alert
    server = Server({"n": 200_000})
    assert run(server).areas == 2
    assert {a["filters"]["city"] for _, a in server.calls} == {"Nancy", "Metz"}


def test_a_veille_that_searches_live_is_left_to_itself(base):
    admin = _user("admin@x.fr", admin=True)
    _search(admin, "city=Nancy", watch=True)
    _search(admin, "city=Metz")  # a plain alert reads the index only, an admin's too
    server = Server({"n": 200_000})
    assert run(server).areas == 1
    assert server.calls[0][1]["filters"]["city"] == "Metz"
    # A member watching the same area gets it read, at their own charge.
    member = _user()
    _search(member, "city=Nancy", watch=True)
    assert run(server).areas == 1
    with db.session() as s:
        assert sorted(s.scalars(select(PriceReading.user_id))) == sorted([admin, member])


def test_the_areas_of_a_veille_share_the_allowance(base, monkeypatch):
    monkeypatch.setenv("ARPENT_PRICE_WATCH_PER_USER", "1")
    uid = _user()
    _search(uid, "city=Nancy", watch=True)
    _search(uid, "city=Metz", watch=True)
    assert run(Server({"n": 1})).calls == 1


def _cities(server):
    return [args["filters"]["city"] for _, args in server.calls]


def test_the_oldest_searches_are_read_first(base):
    uid = _user()
    with db.session() as s:
        # Neither the order of the ids, nor the one they were stored in.
        for lid, city, created in (("d", "Metz", 200), ("c", "Toul", 200), ("a", "Nancy", 300),
                                   ("b", "Vittel", 100)):
            s.add(SavedSearch(id=lid, user_id=uid, name=city, query=f"city={city}",
                              alert_new=True, created_at=created))
            s.flush()
        s.commit()
    server = Server({"n": 1})
    run(server)
    assert _cities(server) == ["Vittel", "Toul", "Metz", "Nancy"]


def test_an_area_never_read_goes_before_the_one_read_longest_ago(base):
    uid = _user()
    now = int(time.time())
    cities = ["Nancy", "Metz", "Toul", "Vittel"]
    for days, city in zip((4, 6, 5), cities, strict=False):
        _search(uid, f"city={city}")
        run(Server(error=True), now=now - days * DAY)
        with db.session() as s:
            s.query(SavedSearch).delete()
            s.commit()
    for city in cities:
        _search(uid, f"city={city}")
    server = Server({"n": 1})
    run(server, now=now)
    assert _cities(server) == ["Vittel", "Metz", "Toul", "Nancy"]


def test_an_area_that_failed_waits_a_day(base):
    _search(_user(), "city=Nancy")
    now = int(time.time())
    server = Server(error=True)
    calls = [run(server, now=at).calls for at in (now, now + DAY - 1, now + DAY)]
    assert calls == [1, 0, 1]


def test_an_alert_on_price_drops_alone_and_a_rental_get_their_area_read(base):
    uid = _user()
    _search(uid, "city=Nancy", new=False, drop=True)
    _search(uid, "kind=for_rent&city=Metz")
    server = Server({"n": 1})
    run(server)
    assert {(a["filters"]["kind"], a["filters"]["city"]) for _, a in server.calls} == {
        ("for_sale", "Nancy"), ("for_rent", "Metz")}


@pytest.mark.parametrize("cars", ["0", "1"])
def test_a_search_left_alone_does_not_hold_back_the_others(base, monkeypatch, cars):
    monkeypatch.setenv("ARPENT_CARS", cars)
    uid = _user()
    with db.session() as s:
        for i, query in enumerate(("kind=car&city=Nancy", "price_max=100000",
                                   "city=Nancy&price_max=cher", "city=Metz")):
            s.add(SavedSearch(user_id=uid, name=query, query=query, alert_new=True, created_at=i + 1))
        s.commit()
    server = Server({"n": 1})
    run(server)
    assert _cities(server) == ["Metz"]


def test_the_area_of_a_disabled_account_is_not_read(base):
    _search(_user("off@x.fr", disabled=True), "city=Nancy")
    assert run(Server({"n": 1})).calls == 0


def test_favourites_go_before_areas(base, monkeypatch):
    monkeypatch.setattr(prices, "CALLS_PER_PASS", 1)
    uid = _user()
    _search(uid, "city=Metz")
    _store(base, "a")
    _fav(uid, "a")
    server = Server({"a": 1})
    run(server)
    run(server)
    assert [name for name, _ in server.calls] == ["get_listing", "search"]


# ---------- failures

def test_a_failed_page_changes_nothing_and_waits_longer_each_time(base):
    uid = _user()
    _store(base, "a", price=300_000)
    _fav(uid, "a")
    before = _row(base, "a")
    now = int(time.time())
    server = Server(error=True)
    result = run(server, now=now)
    assert (result.calls, result.favorites, result.stopped) == (1, 0, None)
    assert _row(base, "a") == before
    assert _day().usd == pytest.approx(0)  # a refused page is not billed
    days = []
    for d in range(1, 16):
        if run(server, now=now + d * DAY).calls:
            days.append(d)
    assert days == [1, 3, 7, 15]


def test_three_refusals_in_a_row_pause_the_reading(base):
    uid = _user()
    for i in range(5):
        _store(base, f"a{i}", city=f"Ville {i}")
        _fav(uid, f"a{i}")
    now = int(time.time())
    server = Server(error=True)
    result = run(server, now=now)
    assert (result.calls, result.stopped) == (3, "blocked")
    assert _day().paused_until == now + prices.PAUSE_S
    well = Server({f"a{i}": 1 for i in range(5)})
    assert run(well, now=now + prices.PAUSE_S - 1).stopped == "blocked" and not well.calls
    assert run(well, now=now + prices.PAUSE_S).favorites == 2
    assert _day().stopped is None


def test_a_page_that_went_through_starts_the_count_of_refusals_again(base):
    uid = _user()
    for i in range(3):
        _store(base, f"a{i}", city=f"Ville {i}", age_h=90 - i)
        _fav(uid, f"a{i}")
    result = run(Server({"a0": 1}))  # then two that are not found
    assert (result.calls, result.favorites, result.stopped) == (3, 1, None)


def test_a_server_that_is_down_costs_nothing(base):
    uid = _user()
    _store(base, "a")
    _fav(uid, "a")
    assert run(Server(down=True)).stopped == "unreachable"
    assert _day().usd == 0
    assert run(Server({"a": 1})).favorites == 1  # still due


def test_a_server_lost_midway_only_forgets_the_reading_it_did_not_make(base):
    class Lost(Server):
        """Answers once, then is gone."""
        def tools(self, policy):
            self.down = len(self.calls) == 1
            return super().tools(policy)

    uid = _user()
    now = int(time.time())
    for lid, city, age in (("first", "Nancy", 72), ("second", "Metz", 48)):
        _store(base, lid, city=city, age_h=age)
        _fav(uid, lid)
    assert run(Lost({"first": 1, "second": 1}), now=now).stopped == "unreachable"
    assert _reading("first").tried_at == now
    assert _reading("second").tried_at == 0  # as if never tried
    assert _day().usd == pytest.approx(PAGE)


def test_a_server_that_is_down_keeps_the_earlier_readings_of_a_shared_page(base):
    uid = _user()
    now = int(time.time())
    for lid, m2 in (("a", 80.0), ("b", 82.0)):
        _store(base, lid, surface=m2)
        _fav(uid, lid)
    with db.session() as s:
        s.add(PriceReading(target="a", user_id=uid, tried_at=now - 5 * DAY, misses=1))
        s.commit()
    assert run(Server(down=True), now=now).stopped == "unreachable"
    assert _reading("a").tried_at == now - 5 * DAY


def test_the_page_of_another_ad_is_not_a_reading(base, caplog):
    """leboncoin may answer a withdrawn ad with a page of look-alikes."""
    class Wrong(Server):
        async def call(self, name, args):
            self.calls.append((name, args))
            budget.add_unlocker_request()
            store.upsert_listings([(_listing("lookalike", 1), {"kind": "for_sale"})],
                                  path=store._DEFAULT_PATH)
            return "{}", False

    uid = _user()
    _store(base, "a", price=300_000)
    _fav(uid, "a")
    before = _row(base, "a")
    assert run(Wrong()).favorites == 0
    assert _row(base, "a") == before and _reading("a").misses == 1
    assert "prices: get_listing read nothing: not on the page" in [r.getMessage() for r in caplog.records]
    assert _day().usd == pytest.approx(PAGE)  # but it was paid


# ---------- the ceilings

def _five(base):
    uid = _user()
    for i in range(5):
        _store(base, f"a{i}", city=f"Ville {i}")
        _fav(uid, f"a{i}")
    return Server({f"a{i}": 1 for i in range(5)})


def test_its_own_ceiling_holds_across_restarts(base, monkeypatch):
    monkeypatch.setenv("ARPENT_PRICE_WATCH_USD_PER_DAY", "0.0045")
    server = _five(base)
    now = int(time.time())
    result = run(server, now=now)
    assert (result.calls, result.stopped) == (3, "ceiling")
    # Another process knows only what is in the database.
    assert run(server, now=now).calls == 0
    assert _day().usd == pytest.approx(0.0045)
    # A new day, a new ceiling. An hour more: the ads read above carry the real time, later than `now`.
    assert run(server, now=now + DAY + 3600).calls == 3


def test_a_crash_in_the_middle_of_a_call_still_counts(base, monkeypatch):
    monkeypatch.setenv("ARPENT_PRICE_WATCH_USD_PER_DAY", "0.0015")
    server = _five(base)

    async def killed(assistant, r):
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(prices, "_read", killed)
        with pytest.raises(KeyboardInterrupt):
            run(server)
    assert _day().usd == pytest.approx(PAGE)
    assert run(server).stopped == "ceiling" and not server.calls


class Late(Server):
    """The server is still at work when the worker stops waiting."""

    async def call(self, name, args):
        self.calls.append((name, args))
        await asyncio.sleep(5)
        raise AssertionError("the worker waited to the end")


class Lost(Server):
    """The server went away during the call: an error, but not its own answer."""

    async def call(self, name, args):
        self.calls.append((name, args))
        self.lost_calls += 1
        return json.dumps({"error": "résultat perdu"}), True


@pytest.mark.parametrize("server", [Late, Lost])
def test_a_call_without_an_answer_keeps_the_most_it_may_cost(base, monkeypatch, server):
    monkeypatch.setattr(prices, "CALL_TIMEOUT_S", 0.01)
    monkeypatch.setenv("ARPENT_PRICE_WATCH_USD_PER_DAY", "0.0105")
    uid = _user()
    _search(uid, "city=Nancy")
    result = run(server())
    assert (result.calls, result.areas) == (1, 0)
    assert _day().usd == pytest.approx(6 * PAGE)
    budget.add_unlocker_request(2)  # the page nobody waited for, paid after all
    # One ad still fits, and not a second one.
    for lid, town in (("a", "Metz"), ("b", "Toul")):
        _store(base, lid, city=town)
        _fav(uid, lid)
    result = run(Server({"a": 1, "b": 1}))
    assert (result.calls, result.stopped) == (1, "ceiling")
    assert _day().usd == pytest.approx(0.0105)


def test_a_call_is_not_waited_for_beyond_its_time(base, monkeypatch, caplog):
    monkeypatch.setattr(prices, "CALL_TIMEOUT_S", 0.01)
    _store(base, "a")
    _fav(_user(), "a")
    assert run(Late()).favorites == 0
    assert "prices: get_listing read nothing: TimeoutError" in _said(caplog)


def test_three_calls_without_an_answer_pause_the_reading_too(base, monkeypatch):
    monkeypatch.setattr(prices, "CALL_TIMEOUT_S", 0.01)
    _five(base)
    result = run(Late())
    assert (result.calls, result.stopped) == (3, "blocked")


def _said(caplog):
    return [r.getMessage() for r in caplog.records if r.name == prices.log.name]


def test_a_reading_that_failed_says_why_and_reads_nothing(base, caplog):
    class Refused(Server):
        """An error, though somebody else read the ad at the same moment."""
        async def call(self, name, args):
            await super().call(name, args)
            return "x" * 300, True

    _store(base, "a")
    _fav(_user(), "a")
    assert run(Refused({"a": 1})).favorites == 0
    assert _reading("a").misses == 1
    assert _said(caplog) == ["prices: get_listing read nothing: " + "x" * 200]


def test_a_search_leaves_only_if_its_worst_case_fits(base, monkeypatch):
    uid = _user()
    _search(uid, "city=Nancy")
    server = Server({"n": 1}, pages=6)  # no ad of the page matched: it walked on
    monkeypatch.setenv("ARPENT_PRICE_WATCH_USD_PER_DAY", "0.0089")
    assert run(server).stopped == "ceiling" and not server.calls
    assert _day().usd == 0
    monkeypatch.setenv("ARPENT_PRICE_WATCH_USD_PER_DAY", "0.009")
    assert run(server).areas == 1
    assert _day().usd == pytest.approx(0.009)


def test_an_ad_is_still_read_when_a_search_no_longer_fits(base, monkeypatch):
    monkeypatch.setenv("ARPENT_PRICE_WATCH_USD_PER_DAY", "0.0105")
    uid = _user()
    for lid, age, town in (("a", 99, "Toul"), ("b", 90, "Nancy"), ("c", 90, "Nancy"),
                           ("d", 30, "Metz")):
        _store(base, lid, age_h=age, city=town)
        _fav(uid, lid)
    server = Server({"a": 1, "d": 1})
    with db.session() as s:
        s.add(PriceWatchDay(day=budget.utc_day(time.time()), usd=0.003, favorites=2, areas=0,
                            last_pass_at=0, ceiling_usd=0.0105))
        s.commit()
    result = run(server)
    assert (result.calls, result.favorites, result.stopped) == (2, 2, "ceiling")
    assert [a["url"][-1] for _, a in server.calls] == ["a", "d"]


def test_under_the_price_of_a_search_favourites_are_read_one_by_one(base, monkeypatch):
    monkeypatch.setenv("ARPENT_PRICE_WATCH_USD_PER_DAY", "0.003")
    uid = _user()
    for lid in ("a", "b"):
        _store(base, lid)
        _fav(uid, lid)
    server = Server({"a": 1, "b": 1})
    assert run(server).favorites == 2
    assert [name for name, _ in server.calls] == ["get_listing", "get_listing"]


def test_a_residential_page_heavier_than_expected_is_counted_whole(base, monkeypatch):
    monkeypatch.setattr(prices.brd_secrets, "backends",
                        lambda: {"unlocker": False, "residential": True, "datacenter": False})
    uid = _user()
    _store(base, "a")
    _fav(uid, "a")

    class Heavy(Server):
        async def call(self, name, args):
            budget.add_proxy_bytes("residential", 2_000_000)
            return await super().call(name, args)

    budget.add_proxy_bytes("residential", 1_000_000)  # somebody's search this morning
    before = budget.spent_usd()
    run(Heavy({"a": 1}, pages=0))
    assert _day().usd == pytest.approx(budget.spent_usd() - before) and _day().usd > 0.0066


def test_the_site_wide_ceiling_stops_it_too(base, monkeypatch):
    monkeypatch.setenv("BRD_MAX_USD_PER_DAY", "0.003")
    budget.add_unlocker_request(1)  # somebody's search this morning
    server = _five(base)
    result = run(server)
    assert (result.calls, result.stopped) == (1, "global_ceiling")


def test_someone_elses_spending_is_bounded_in_the_count(base):
    server = _five(base)
    server.pages = 40  # 39 of them another person's search, at the same moment
    result = run(server)
    assert result.usd == pytest.approx(5 * PAGE)


@pytest.mark.parametrize(("env", "stopped"), [
    ({"ARPENT_PRICE_WATCH_USD_PER_DAY": "0"}, "off"),
    ({"ARPENT_PRICE_WATCH_USD_PER_DAY": "dix"}, "invalid"),
    ({"ARPENT_PRICE_WATCH_USD_PER_DAY": "-1"}, "invalid"),
    ({"ARPENT_PRICE_WATCH_USD_PER_DAY": "nan"}, "invalid"),
])
def test_turned_off(base, monkeypatch, env, stopped):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    server = _five(base)
    assert run(server).stopped == stopped and not server.calls
    assert (_day().stopped, _day().ceiling_usd) == (stopped, 0)


def test_nothing_runs_without_brightdata(base, monkeypatch):
    monkeypatch.setattr(prices.brd_secrets, "backends",
                        lambda: {"unlocker": False, "residential": False, "datacenter": True})

    def no_assistant():
        raise AssertionError("not needed")

    _five(base)
    assert asyncio.run(prices.run_once(no_assistant)).stopped == "unconfigured"


def test_a_malformed_allowance_reads_nothing(base, monkeypatch):
    monkeypatch.setenv("ARPENT_PRICE_WATCH_PER_USER", "vingt")
    assert run(_five(base)).calls == 0


def test_the_residential_zone_when_there_is_no_unlocker(base, monkeypatch):
    monkeypatch.setattr(prices.brd_secrets, "backends",
                        lambda: {"unlocker": False, "residential": True, "datacenter": False})
    uid = _user()
    _store(base, "s", site="seloger")
    _fav(uid, "s")
    server = Server({"s": 1})
    run(server)
    assert server.calls[0][1]["backend"] == "proxy"


def test_a_residential_page_is_booked_at_its_own_price(base, monkeypatch):
    monkeypatch.setattr(prices.brd_secrets, "backends",
                        lambda: {"unlocker": False, "residential": True, "datacenter": False})
    _store(base, "a")
    _fav(_user(), "a")
    server = Server({"a": 1}, pages=0)
    monkeypatch.setenv("ARPENT_PRICE_WATCH_USD_PER_DAY", "0.0065")
    assert run(server).stopped == "ceiling" and not server.calls
    monkeypatch.setenv("ARPENT_PRICE_WATCH_USD_PER_DAY", "0.0066")
    assert run(server).calls == 1


def test_two_workers_do_not_read_together(base):
    server = _five(base)
    assert store.lease_acquire(prices.LEASE, "the other worker", 60)
    result = run(server)
    assert (result.calls, result.stopped) == (0, None) and not server.calls


def test_old_readings_are_forgotten_and_an_account_takes_its_own_away(base):
    uid = _user()
    now = int(time.time())
    with db.session() as s:
        s.add(PriceReading(target="old", user_id=uid, tried_at=now - 61 * DAY))
        s.add(PriceReading(target="alone", user_id=uid, tried_at=0, alone_until=now + DAY))
        s.commit()
    run(Server(), now=now)
    assert _reading("old") is None and _reading("alone") is not None
    with db.session() as s:
        accounts.delete_user(s, s.get(User, uid))
        s.commit()
    assert _reading("alone") is None


def test_an_old_reading_goes_once_its_ad_may_share_a_page_again(base):
    uid = _user()
    at = 1_800_000_000
    limit = at - prices.KEEP_DAYS * DAY
    with db.session() as s:
        for target, tried, alone in (("just", limit, None), ("over", limit - 1, None),
                                     ("shares", limit - 1, at), ("alone", limit - 1, at + 1)):
            s.add(PriceReading(target=target, user_id=uid, tried_at=tried, alone_until=alone))
        s.commit()
    prices.plan(db.session, at)
    with db.session() as s:
        assert set(s.scalars(select(PriceReading.target))) == {"just", "alone"}


def test_an_allowance_starts_again_at_midnight(base, monkeypatch):
    monkeypatch.setenv("ARPENT_PRICE_WATCH_PER_USER", "1")
    uid = _user()
    _store(base, "a")
    _fav(uid, "a")
    midnight = int(time.time()) // DAY * DAY
    with db.session() as s:
        s.add(PriceReading(target="other", user_id=uid, tried_at=midnight))
        s.commit()
    assert prices.plan(db.session, midnight + DAY - 1) == []
    assert len(prices.plan(db.session, midnight + DAY)) == 1


def test_a_day_is_utcs_and_starts_from_nothing(base, monkeypatch):
    try:
        with monkeypatch.context() as here:
            here.setenv("TZ", "Pacific/Kiritimati")  # fourteen hours ahead: the 16th
            time.tzset()
            with db.session() as s:
                day = prices._day(s, 1_800_050_000)
                assert (day.day, day.usd, day.favorites, day.areas, day.last_pass_at,
                        day.ceiling_usd) == ("2027-01-15", 0, 0, 0, 1_800_050_000, 0)
    finally:
        time.tzset()


# ---------- in the worker

def test_the_worker_starts_one_pass_at_a_time(monkeypatch):
    async def scenario():
        gate = asyncio.Event()
        passes = []

        async def slow(assistant):
            passes.append(1)
            await gate.wait()
            return prices.PricePass(calls=1)

        monkeypatch.setattr(prices, "run_once", slow)
        watch = worker_main.PriceWatch(lambda: None)
        assert watch.start() and not watch.start()
        await asyncio.sleep(0)
        gate.set()
        await watch.task
        assert watch.start()
        await watch.task
        assert len(passes) == 2

    asyncio.run(scenario())


def test_a_failed_pass_does_not_stop_the_worker(monkeypatch):
    async def boom(assistant):
        raise RuntimeError("base verrouillée")

    monkeypatch.setattr(prices, "run_once", boom)
    asyncio.run(worker_main.PriceWatch(lambda: None).run())
