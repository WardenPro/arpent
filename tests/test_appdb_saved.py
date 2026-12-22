"""`appdb/saved.py`: the rules of favourites and saved searches, on a database in
memory (through the site: test_api_accounts.py; from the chat: test_assistant_actions*.py)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from arpent import cars
from arpent.api.routers import me
from arpent.appdb import saved
from arpent.appdb.models import Base, Favorite, User
from arpent.tools.cache_search import CacheFilters

OFF = {"alert_new": False, "alert_price_drop": False}


@pytest.fixture
def account(monkeypatch):
    monkeypatch.setattr(saved, "now", lambda: 1_000)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        for uid in ("me", "other"):
            s.add(User(id=uid, email=f"{uid}@x.fr", name=uid, password_hash="x"))
        s.commit()
        yield s
    engine.dispose()


def refused(call, *args, **kw):
    with pytest.raises(saved.SavedError) as e:
        call(*args, **kw)
    return e.value.status, str(e.value)


def test_a_refusal_is_a_bad_request_unless_said_otherwise():
    assert (saved.SavedError("non").status, saved.SavedError("non", 404).status) == (400, 404)
    out = me._refused(saved.SavedError("non", 409))
    assert (out.status_code, out.detail) == (409, "non")


def test_the_cap_on_favourites_is_each_persons(account, monkeypatch):
    monkeypatch.setattr(saved, "MAX_FAVORITES", 2)
    for uid, lid in (("me", "a"), ("me", "b"), ("other", "a")):
        assert saved.add_favorite(account, uid, lid, "{}") is True
    account.flush()
    assert refused(saved.add_favorite, account, "me", "c", "{}") == (409, "au plus 2 favoris")
    assert saved.add_favorite(account, "me", "b", "again") is False  # already one of them
    assert saved.add_favorite(account, "other", "c", "{}") is True


def test_taking_one_favourite_away_leaves_the_others(account):
    for uid, lid in (("me", "a"), ("me", "b"), ("other", "a")):
        saved.add_favorite(account, uid, lid, "{}")
    account.flush()
    saved.remove_favorite(account, "me", "a")
    account.commit()
    assert {(f.user_id, f.listing_id) for f in account.query(Favorite)} == {("me", "b"), ("other", "a")}


@pytest.mark.parametrize("query", [
    "", "city=Nancy", "city=Nancy&vue=carte&sort=price_asc", "city=Nancy&price_max=", "kind=for_rent&furnished=true"])
def test_a_query_the_explorer_runs_is_kept_as_it_is(query):
    assert saved.validate_query(query) == query


@pytest.mark.parametrize(("query", "why"), [
    ("kind=car&city=Nancy", (409, cars.REFUSED)),
    ("pool=1", (400, "paramètres de recherche inconnus ou répétés")),
    ("city=Nancy&city=Metz", (400, "paramètres de recherche inconnus ou répétés")),
    ("price_max=cher", (400, "filtres invalides")),
])
def test_any_other_query_is_refused(account, query, why):
    assert refused(saved.validate_query, query) == why
    assert refused(saved.save_search, account, "me", "x", query) == why


@pytest.mark.parametrize(("filters", "query"), [
    ({}, ""), ({"kind": "for_sale"}, ""), ({"kind": "for_rent"}, "kind=for_rent"),
    ({"q": "", "city": "Nancy"}, "city=Nancy"), ({"city": None, "zipcode": "54000"}, "zipcode=54000"),
    ({"surface_min": 42.5, "price_max": 250_000.0}, "price_max=250000&surface_min=42.5"),
    ({"kind": "for_rent", "furnished": True}, "furnished=true&kind=for_rent"),
    ({"kind": "for_rent", "furnished": False}, "furnished=false&kind=for_rent"),
    ({"city": "L'Haÿ *a*~b"}, "city=L%27Ha%C3%BF+*a*%7Eb"),
])
def test_the_filters_as_the_browser_writes_them(filters, query):
    assert saved.explorer_query(CacheFilters(**filters)) == query


@pytest.mark.parametrize(("query", "key"), [
    ("city=++Saint++Dié&vue=carte&sort=price_asc&page=2", {"city": "saint dié"}),
    ("kind=for_sale&price_max=5&radius_km=3", {"price_max": 5.0}),
    ("near=48.1,6.1&radius_km=3", {"near": "48.1,6.1", "radius_km": 3.0}),
    ("price_max=cher", None),
])
def test_what_makes_two_searches_the_same(query, key):
    assert saved.search_key(query) == key


def test_the_searches_of_a_person_the_latest_first(account):
    for sid, uid, at, query in (("s1", "me", 1, ""), ("s2", "me", 2, "city=Nancy"),
                                ("s3", "me", 3, "kind=car"), ("s4", "other", 4, "")):
        account.add(saved.SavedSearch(id=sid, user_id=uid, name="x", query=query, created_at=at))
    account.commit()
    assert [s.id for s in saved.searches(account, "me")] == ["s2", "s1"]
    assert saved.find_search(account, "me", "s1").id == "s1"
    for hidden in ("s3", "s4", "none"):
        assert refused(saved.find_search, account, "me", hidden) == (404, "recherche introuvable")


@pytest.mark.parametrize(("alerts", "checked"), [
    ({}, None), (OFF, None), ({"alert_new": True}, 1_000), ({"alert_price_drop": True}, 1_000)])
def test_alerts_count_from_the_day_they_are_saved(account, alerts, checked):
    row = saved.save_search(account, "me", "  Nancy ", "city=Nancy", watch_every_h=6, **alerts)
    account.commit()
    assert (row.user_id, row.name, row.query, row.watch_every_h, row.checked_at) == (
        "me", "Nancy", "city=Nancy", 6, checked)


def test_the_cap_on_searches_is_each_persons(account, monkeypatch):
    monkeypatch.setattr(saved, "MAX_SEARCHES", 2)
    for uid in ("me", "me", "other"):
        saved.save_search(account, uid, "x", "")
    account.flush()
    assert refused(saved.save_search, account, "me", "x", "") == (409, "au plus 2 recherches")
    assert saved.save_search(account, "other", "x", "").user_id == "other"


@pytest.mark.parametrize(("before", "changes", "checked", "watched"), [
    (OFF, {"alert_new": True}, 1_000, 7), (OFF, {"alert_price_drop": True}, 1_000, 7),
    ({"alert_new": True}, {"alert_price_drop": True}, 5, 7),
    ({"alert_price_drop": True}, {"alert_new": True}, 5, 7),
    ({"alert_new": True}, OFF, 5, 7), (OFF, {"alert_email": True}, 5, 7),
    (OFF, {"watch": True}, 5, None), (OFF, {"watch": False}, 5, 7), (OFF, {"watch_every_h": 6}, 5, None),
])
def test_when_a_change_starts_an_alert_or_a_veille_again(monkeypatch, before, changes, checked, watched):
    monkeypatch.setattr(saved, "now", lambda: 1_000)
    row = SimpleNamespace(**{**OFF, "checked_at": 5, "watched_at": 7, **before})
    saved.set_alerts(row, changes)
    assert vars(row) == {**OFF, **before, **changes, "checked_at": checked, "watched_at": watched}


def test_favourites_shown_leave_out_cars_and_unreadable_ones():
    rows = [SimpleNamespace(snapshot=s) for s in (
        '{"id": "a", "kind": "for_sale"}', '{"id": "b", "kind": "car"}', '{"other": 1}', '{"id": "c"}')]
    assert [x.id for x in me._snapshots(rows)] == ["a", "c"]
