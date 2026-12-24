"""What members' questions may spend reading the pages of ads stored in part."""
from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError

from arpent import budget
from arpent.appdb import accounts, db
from arpent.appdb.models import AdPageDay, User
from arpent.assistant import ad_pages

NOON = 1_798_200_000 - 1_798_200_000 % 86400 + 43200
PAGE = budget.UNLOCKER_USD_PER_REQUEST


@pytest.fixture
def clock(monkeypatch):
    at = {"now": float(NOON)}
    monkeypatch.setattr(ad_pages.time, "time", lambda: at["now"])
    return at


@pytest.fixture
def people(clock, monkeypatch):
    for name in ("ARPENT_AD_PAGES_USD_PER_DAY", "ARPENT_AD_PAGES_PER_USER"):
        monkeypatch.delenv(name, raising=False)
    with db.session() as s:
        ids = [accounts.create_user(s, f"{n}@x.fr", n, "p" * 16 + "9876").id for n in "ab"]
        s.commit()
        yield s, *ids


def rows(s):
    return {(r.day, r.user_id): (r.pages, round(r.usd, 6)) for r in s.scalars(select(AdPageDay))}


def test_a_member_has_twenty_pages_a_day(people, clock):
    s, a, b = people
    claim = ad_pages.member(s, a)
    assert [claim("unlocker") for _ in range(21)] == [True] * 20 + [False]
    assert ad_pages.book(s, b, "unlocker")  # each their own
    day = budget.utc_day(NOON)
    assert rows(s) == {(day, a): (20, round(20 * PAGE, 6)), (day, b): (1, PAGE)}
    clock["now"] += 43200  # midnight UTC: a new day
    assert claim("unlocker")


def test_the_members_together_have_one_ceiling(people, monkeypatch):
    s, a, b = people
    monkeypatch.setenv("ARPENT_AD_PAGES_USD_PER_DAY", str(3 * PAGE))
    assert [ad_pages.book(s, who, "unlocker") for who in (a, b, a, b, a)] == [
        True, True, True, False, False]
    assert sum(pages for pages, _ in rows(s).values()) == 3


def test_the_dearer_backend_takes_what_it_may_cost(people, monkeypatch):
    s, a, _ = people
    monkeypatch.setenv("ARPENT_AD_PAGES_USD_PER_DAY", "0.01")
    assert [ad_pages.book(s, a, "proxy") for _ in range(2)] == [True, False]
    assert list(rows(s).values()) == [(1, budget.page_usd("proxy"))]
    assert budget.page_usd("proxy") > budget.page_usd("unlocker") == PAGE


def test_what_was_booked_outlives_the_session(people, monkeypatch):
    s, a, _ = people
    monkeypatch.setenv("ARPENT_AD_PAGES_PER_USER", "1")
    assert ad_pages.book(s, a, "unlocker")
    s.rollback()
    with db.session() as again:
        assert not ad_pages.book(again, a, "unlocker")


def test_what_another_process_booked_counts(people, monkeypatch):
    """The API's session keeps the row it read: the worker's page must still count."""
    s, a, _ = people
    monkeypatch.setenv("ARPENT_AD_PAGES_PER_USER", "3")
    assert ad_pages.book(s, a, "unlocker")
    held = s.scalars(select(AdPageDay)).one()  # as the answer's session may
    with db.session() as worker:
        assert ad_pages.book(worker, a, "unlocker")
    assert [ad_pages.book(s, a, "unlocker") for _ in range(2)] == [True, False]
    assert held.pages == 3


@pytest.mark.parametrize("error", [IntegrityError, OperationalError])
def test_a_conflict_costs_the_page_and_nothing_else(people, monkeypatch, caplog, error):
    s, a, b = people
    s.get(User, a).name = "écrit par la réponse"

    def lost(session, *_):
        session.add(AdPageDay(day="2026-12-24", user_id=b, pages=1, usd=1.0))
        session.flush()
        raise error("INSERT", {}, Exception("another writer"))

    monkeypatch.setattr(ad_pages, "_book", lost)
    assert ad_pages.book(s, a, "unlocker") is False
    assert caplog.messages == [f"an ad's page could not be booked: {error.__name__}"]
    s.commit()
    assert rows(s) == {}
    with db.session() as again:
        assert again.get(User, a).name == "écrit par la réponse"


def test_old_days_and_deleted_people_are_forgotten(people, clock):
    s, a, b = people
    ad_pages.book(s, a, "unlocker")
    clock["now"] += 60 * 86400
    ad_pages.book(s, b, "unlocker")
    assert len(rows(s)) == 2
    clock["now"] += 86400
    ad_pages.book(s, b, "unlocker")
    assert {who for _, who in rows(s)} == {b}
    s.delete(s.get(User, b))
    s.commit()
    s.expire_all()
    assert rows(s) == {}


@pytest.mark.parametrize("raw, usd", [
    ("", 0.10), ("  ", 0.10), ("0", 0.0), ("0.5", 0.5), ("-1", 0.0), ("nan", 0.0), ("inf", 0.0),
    ("dix", 0.0)])
def test_a_ceiling_that_is_no_number_spends_nothing(monkeypatch, raw, usd):
    monkeypatch.setenv("ARPENT_AD_PAGES_USD_PER_DAY", raw)
    assert ad_pages.ceiling_usd() == usd


@pytest.mark.parametrize("raw, pages", [("", 20), ("0", 0), ("3", 3), ("-2", 0), ("x", 0)])
def test_the_pages_of_one_person(monkeypatch, raw, pages):
    monkeypatch.setenv("ARPENT_AD_PAGES_PER_USER", raw)
    assert ad_pages.per_user() == pages


@pytest.mark.parametrize("name", ["ARPENT_AD_PAGES_USD_PER_DAY", "ARPENT_AD_PAGES_PER_USER"])
def test_zero_turns_it_off(people, monkeypatch, name):
    s, a, _ = people
    monkeypatch.setenv(name, "0")
    assert not ad_pages.book(s, a, "unlocker")
    assert rows(s) == {}
