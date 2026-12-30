"""Used cars switched off, the default (`ARPENT_CARS`, arpent/cars.py).

Nothing about cars is offered, shown or paid for, and nothing stored about them
is lost: each test that hides something also reads it back with cars on. What
cars do when they are on is tested where it always was, with `cars_on`."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from arpent import cars, dossier, notices, playbook, server, store
from arpent.adapters import registry
from arpent.api import main
from arpent.appdb import db
from arpent.appdb.models import (
    Agent,
    AgentSchedule,
    Favorite,
    Notification,
    PushSubscription,
    RecentView,
    SavedSearch,
    User,
    now,
)
from arpent.assistant import agents, council, loop, mcp_bridge, schedules
from arpent.indexer import __main__ as indexer
from arpent.settings import Settings
from arpent.tools import cache_search, environs, listing_budget, query_parse
from arpent.web import app as legacy, data
from arpent.worker import alerts, favorites, mail, push, watch
from scripts import export_atlas, refresh_pool

from .test_api_chats import app_with, login
from .test_cache_search import explorer  # noqa: F401 — fixture re-export
from .test_web import BBOX, world  # noqa: F401 — explorer depends on it

CAR = "bargain-car"  # an ad of the demo world
CAR_AD = {"id": CAR, "title": "Citroën C3", "price": 4000, "kind": "car"}
FLAT = {"id": "seaview", "title": "T3", "price": 90000, "kind": "for_sale"}


@pytest.fixture
def switch(monkeypatch):
    """Switch cars on or off within one test."""
    def to(on: bool) -> None:
        monkeypatch.setenv("ARPENT_CARS", "1" if on else "0")
        agents._available = None
    return to


@pytest.fixture
def no_page(monkeypatch):
    """Fails the test if the leboncoin adapter goes as far as fetching anything."""
    async def fetch(*args, **kwargs):
        raise AssertionError("a page was asked for, and would have been paid for")

    for method in ("_fetch_api", "_fetch_page", "get_detail"):
        monkeypatch.setattr(type(registry.get("leboncoin")), method, fetch)


@pytest.fixture
def site(explorer) -> Iterator[TestClient]:  # noqa: F811 — pytest fixture injection
    with TestClient(main.create_app(require_auth=False)) as c:
        yield c


# -------------------------------------------------------------- the setting

@pytest.mark.parametrize("value, on", [
    (None, False), ("", False), ("0", False), ("off", False), ("non", False),
    ("1", True), ("true", True), (" On ", True), ("YES", True)])
def test_cars_are_off_unless_asked_for(monkeypatch, value, on):
    if value is not None:
        monkeypatch.setenv("ARPENT_CARS", value)
    assert cars.enabled() is on


def test_a_car_search_is_known_by_its_kind_or_by_a_filter_of_its_own():
    assert cars.asked({"kind": "car"}) and cars.asked({"kind": "Voiture"})
    assert cars.asked({"brand": "Tesla"}) and cars.asked({"mileage_max": 0})
    assert not cars.asked({}) and not cars.asked({"kind": "for_sale", "brand": None})


def test_a_text_keeps_the_passages_of_its_setting(switch):
    written = "immobilier<cars> et\nauto</cars>.<no-cars> Rien d'autre.</no-cars>"
    assert cars.text(written) == "immobilier. Rien d'autre."
    switch(True)
    assert cars.text(written) == "immobilier et\nauto."


# ----------------------------------------------------------- the MCP server

def _tools() -> dict:
    return {t.name: t for t in asyncio.run(server.mcp.list_tools())}


def test_the_mcp_server_offers_no_car_tool_and_mentions_no_car(switch):
    off = _tools()
    assert "detect_underpriced_cars" not in off and "search_cache" in off
    said = "\n".join(t.description for t in off.values()) + playbook.instructions()
    for word in ("voiture", '"car"', "detect_underpriced_cars", "Vehicles", "<cars>", "no-cars>"):
        assert word not in said, word
    assert not set(cars.FILTERS) & set(off["search_cache"].inputSchema["properties"])
    assert "que l'immobilier" in playbook.instructions()

    switch(True)
    on = _tools()
    assert set(on) - set(off) == {"detect_underpriced_cars"}
    assert {"brand", "mileage_max"} <= set(on["search_cache"].inputSchema["properties"])
    assert 'kind: "for_sale" | "for_rent" | "car"' in on["search"].description
    assert "cars>" not in "".join(t.description for t in on.values()) + playbook.instructions()


def test_a_car_tool_called_all_the_same_is_refused(no_page):
    with pytest.raises(cars.CarsOff, match="que l'immobilier"):
        asyncio.run(server.mcp.call_tool("detect_underpriced_cars", {"brand": "Tesla"}))


@pytest.mark.parametrize("filters", [{"kind": "car"}, {"kind": "car", "brand": "Tesla"},
                                     {"brand": "Tesla"}, {"year_min": 2018}])
def test_a_live_car_search_is_refused_before_any_page(no_page, filters):
    with pytest.raises(ValueError, match="voitures est désactivée"):
        asyncio.run(server.search(site="leboncoin", filters=filters))
    # Nor through the adapter, whoever calls it: the detectors, the indexer, a script.
    with pytest.raises(cars.CarsOff):
        asyncio.run(registry.get("leboncoin").search(filters=filters))


def test_the_other_paid_reads_refuse_cars_too(no_page):
    with pytest.raises(cars.CarsOff):
        asyncio.run(server.get_listing("https://www.leboncoin.fr/ad/voitures/123"))
    with pytest.raises(cars.CarsOff):
        asyncio.run(server.dossier(place="Metz", kind="car", scrape=True))


def test_the_cache_search_says_why_it_answers_nothing(explorer):  # noqa: F811
    assert asyncio.run(server.search_cache(kind="car")) == {"error": cars.REFUSED}
    assert asyncio.run(server.search_cache(brand="Tesla")) == {"error": cars.REFUSED}
    assert asyncio.run(server.search_cache())["total"] > 0


def test_the_guide_has_no_car_sheet(switch):
    assert "voiture" not in playbook.guide()["intents"]
    asked = playbook.guide("voiture")
    assert asked["error"] == cars.REFUSED and "playbook" not in asked
    assert "voiture" not in playbook.guide("terrain")["other_intents"]
    assert "error" not in playbook.guide("météo")
    # Refused only when a car is asked for, not at « car » or « occasion » in a sentence.
    for text in ("car", "voitures", "Peugeot 208 d'occasion"):
        assert playbook.guide(text)["error"] == cars.REFUSED
    for text in ("autour de Nancy", "une bonne occasion à Lyon", "maison car trop petit"):
        assert "error" not in playbook.guide(text)
    # A word of the trade alone is no car: nothing says one is for sale.
    assert playbook.resolve("chauffage diesel") is None
    assert playbook.resolve("the used car a d occasion occasions") == cars.SHEET
    switch(True)
    assert playbook.guide("voiture")["intent"] == "voiture"


# --------------------------------------------------------- the stored ads

def test_no_read_of_the_cache_returns_a_car(explorer, switch):  # noqa: F811
    box = tuple(float(x) for x in BBOX.split(","))
    reads = {
        "detail": lambda: cache_search.detail(CAR),
        "cards": lambda: cache_search.cards([CAR]),
        "existing_ids": lambda: cache_search.existing_ids([CAR]),
        "facts": lambda: cache_search.facts(CAR),
        "texts": lambda: cache_search.texts([CAR]),
        "environs": lambda: environs.locate(CAR),
        "budget": lambda: listing_budget.locate(CAR),
        "map, cars": lambda: data.listings(box, "car")["listings"],
        "search": lambda: cache_search.search(cache_search.CacheQuery(kind="car"))["listings"],
        "fleet": lambda: data.car_summary(box)["cars"]["cars"],
        "dossier": lambda: dossier._cached_listings(48.69, 6.18, 50_000, None, "car", 5)["items"],
    }
    assert {name: bool(read()) for name, read in reads.items()} == dict.fromkeys(reads, False)
    everything = data.listings(box, None, limit=5000)["listings"]
    assert everything and "car" not in {r["kind"] for r in everything}
    around = dossier._cached_listings(48.69, 6.18, 50_000, None, None, 500)["items"]
    assert around and "car" not in {r["kind"] for r in around}
    switch(True)
    assert {name: bool(read()) for name, read in reads.items()} == dict.fromkeys(reads, True)
    assert "car" in {r["kind"] for r in data.listings(box, None, limit=5000)["listings"]}


def test_the_explorer_api_refuses_cars_in_words_and_their_pages_are_not_found(site, switch):
    refused = site.get("/api/v1/listings", params={"kind": "car", "brand": "citroen"})
    assert (refused.status_code, refused.json()["detail"]) == (409, cars.REFUSED)
    for path in ("", "/environs", "/budget"):
        assert site.get(f"/api/v1/listings/{CAR}{path}").status_code == 404
    assert site.get("/api/v1/listings/cards", params={"ids": CAR}).json() == []
    assert site.get("/api/v1/listings").json()["total"] > 0
    switch(True)
    assert site.get("/api/v1/listings", params={"kind": "car"}).json()["total"] > 0
    assert site.get(f"/api/v1/listings/{CAR}").status_code == 200


@pytest.mark.parametrize("text", ["voiture diesel", "peugeot 208 moins de 10000 €"])
def test_free_text_never_leaves_property(text):
    parsed = query_parse.parse(text, lookup={}.get)["filters"]
    assert "kind" not in parsed and parsed["q"]  # the words stay, as keywords


def test_the_old_map_offers_cars_only_when_they_are_on(site, switch):
    script = (legacy.STATIC / "map.js").read_text(encoding="utf-8")
    assert "if (!('cars' in document.body.dataset)) delete KINDS.car;" in script
    assert "data-cars" not in site.get("/legacy").text
    switch(True)
    with_cars = site.get("/legacy").text
    assert "<body data-cars>" in with_cars
    switch(False)
    assert with_cars.replace("<body data-cars>", "<body>") == site.get("/legacy").text


def test_only_a_car_word_makes_free_text_a_car_search(switch):
    switch(True)
    assert query_parse.parse("peugeot 208", lookup={}.get)["filters"]["kind"] == "car"
    assert "kind" not in query_parse.parse("lumineux", lookup={}.get)["filters"]


def test_the_start_up_line_says_whether_cars_are_on(switch):
    assert Settings().describe().endswith(" cars=off")
    switch(True)
    assert Settings().describe().endswith(" cars=on")


# ----------------------------------------------------- what people had saved

def _uid(email: str) -> str:
    with db.session() as s:
        return s.scalar(select(User.id).where(User.email == email))


def _saved_with_cars(c: TestClient) -> None:
    """A favourite, a view and a search of each sort, saved while cars were on."""
    for ad in (CAR_AD, FLAT):
        assert c.put(f"/api/v1/me/favorites/{ad['id']}", json=ad).status_code == 204
        assert c.put(f"/api/v1/me/recent/{ad['id']}", json=ad).status_code == 204
    for name, query in (("Autos", "kind=car&brand=citroen"), ("Nancy", "city=Nancy")):
        r = c.post("/api/v1/me/searches", json={"name": name, "query": query, "watch": True,
                                                "alert_new": True, "alert_price_drop": True})
        assert r.status_code == 201


def _shown(c: TestClient) -> tuple[list, list, list]:
    return ([f["id"] for f in c.get("/api/v1/me/favorites").json()],
            [f["id"] for f in c.get("/api/v1/me/recent").json()],
            [s["name"] for s in c.get("/api/v1/me/searches").json()])


def test_saved_cars_are_hidden_kept_and_come_back(switch):
    switch(True)
    app, _ = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    _saved_with_cars(c)
    car_search = next(s for s in c.get("/api/v1/me/searches").json() if s["name"] == "Autos")

    switch(False)
    assert _shown(c) == (["seaview"], ["seaview"], ["Nancy"])
    alerts_of = f"/api/v1/me/searches/{car_search['id']}"
    assert c.patch(alerts_of, json={"alert_new": False}).status_code == 404
    assert c.patch(f"/api/v1/me/favorites/{CAR}", json={"note": "x"}).status_code == 404
    assert c.patch("/api/v1/me/favorites/seaview", json={"note": "x"}).status_code == 200
    with db.session() as s:
        for table in (Favorite, RecentView, SavedSearch):
            assert s.scalar(select(func.count()).select_from(table)) == 2, table

    switch(True)
    assert [sorted(x) for x in _shown(c)] == [
        [CAR, "seaview"], [CAR, "seaview"], ["Autos", "Nancy"]]


def test_hidden_views_do_not_shorten_the_recent_list(switch):
    switch(True)
    app, _ = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    with db.session() as s:
        for i in range(45):
            ad = CAR_AD if i >= 20 else FLAT  # the 25 latest views are cars
            s.add(RecentView(user_id=_uid("a@x.fr"), listing_id=f"v{i}", viewed_at=1000 + i,
                             snapshot=json.dumps({**ad, "id": f"v{i}"})))
        s.commit()
    switch(False)
    shown = c.get("/api/v1/me/recent").json()
    assert [r["id"] for r in shown] == [f"v{i}" for i in range(19, -1, -1)]


def test_nothing_about_a_car_can_be_saved():
    app, _ = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    for r in (c.put(f"/api/v1/me/favorites/{CAR}", json=CAR_AD),
              c.put(f"/api/v1/me/recent/{CAR}", json=CAR_AD),
              c.post("/api/v1/me/searches", json={"name": "x", "query": "kind=car"})):
        assert (r.status_code, r.json()["detail"]) == (409, cars.REFUSED)
    assert _shown(c) == ([], [], [])


def test_notifications_about_cars_wait_with_them(switch):
    switch(True)
    app, _ = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    _saved_with_cars(c)
    uid = _uid("a@x.fr")
    with db.session() as s:
        searches = {x.name: x.id for x in s.scalars(select(SavedSearch))}
        for listing, search in (("c3", searches["Autos"]), ("t3", searches["Nancy"]),
                                (CAR, None), ("seaview", None)):
            s.add(Notification(user_id=uid, kind="new_listing", listing_id=listing, event_at=1,
                               title=listing, detail="", search_id=search, search_name="",
                               created_at=now()))
        s.commit()
    assert c.get("/api/v1/notifications").json()["unread"] == 4

    switch(False)
    page = c.get("/api/v1/notifications").json()
    assert page["unread"] == 2
    assert {n["listing_id"] for n in page["items"]} == {"t3", "seaview"}
    assert c.post("/api/v1/notifications/read", json={}).json()["unread"] == 0

    switch(True)  # what was never shown is still unread
    assert c.get("/api/v1/notifications").json()["unread"] == 2


def test_notifications_without_anything_about_cars_are_all_shown():
    app, _ = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    with db.session() as s:
        s.add(Notification(user_id=_uid("a@x.fr"), kind="new_listing", listing_id="t3",
                           event_at=1, title="T3", detail="", search_name=""))
        s.commit()
    assert c.get("/api/v1/notifications").json()["unread"] == 1


def _notify(uid: str, listing: str, search: str | None = None) -> None:
    with db.session() as s:
        s.add(Notification(user_id=uid, kind="new_listing", listing_id=listing, event_at=1,
                           title=listing, detail="", search_id=search, search_name="Autos",
                           created_at=now()))
        s.commit()


def test_notifications_of_a_deleted_car_search_are_hidden_too(explorer, switch):  # noqa: F811
    """Nothing in the app database says it was about a car any more: listings.db does."""
    app, _ = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    for listing in (CAR, "seaview", "no-longer-stored"):
        _notify(_uid("a@x.fr"), listing)

    page = c.get("/api/v1/notifications").json()
    assert {n["listing_id"] for n in page["items"]} == {"seaview", "no-longer-stored"}
    assert page["unread"] == 2
    assert c.post("/api/v1/notifications/read", json={}).json()["unread"] == 0

    switch(True)  # not marked read behind the person's back
    page = c.get("/api/v1/notifications").json()
    assert page["unread"] == 1 and len(page["items"]) == 3


def test_notifications_are_shown_when_listings_db_cannot_be_read(explorer, monkeypatch, caplog):  # noqa: F811
    import duckdb

    def broken(ids):
        raise duckdb.IOException("locked")

    app, _ = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    _notify(_uid("a@x.fr"), CAR)
    monkeypatch.setattr(cache_search, "car_ids", broken)
    with caplog.at_level(logging.WARNING, "arpent.notices"):
        r = c.get("/api/v1/notifications")
    assert r.status_code == 200 and r.json()["unread"] == 1
    assert {r.getMessage() for r in caplog.records if r.name == "arpent.notices"} == {
        "notifications: kinds of ads not read: IOException"}


def test_the_kinds_are_read_in_one_bounded_query_latest_first(monkeypatch, switch):
    app, _ = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    switch(True)
    _saved_with_cars(c)
    switch(False)
    with db.session() as s:
        flats = s.scalar(select(SavedSearch.id).where(SavedSearch.name == "Nancy"))
    for listing in ("b-oldest", "a-middle", "c-latest"):  # neither sorted by name nor the reverse
        _notify(_uid("a@x.fr"), listing)
    # What a search found says what it is about, and another person's ads are not read.
    login(app, "b@x.fr")
    _notify(_uid("a@x.fr"), "from-a-search", flats)
    _notify(_uid("b@x.fr"), "of-somebody-else")
    asked = []
    monkeypatch.setattr(notices, "LOOKED_UP", 2)
    monkeypatch.setattr(cache_search, "car_ids", lambda ids: asked.append(ids) or set())
    c.get("/api/v1/notifications")
    assert asked == [["c-latest", "a-middle"]]


# -------------------------------------------------------------- the worker

def test_a_car_alert_queued_before_the_switch_is_never_sent(explorer, switch):  # noqa: F811
    switch(True)
    app, _ = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    uid = _uid("a@x.fr")
    _saved_with_cars(c)
    with db.session() as s:
        ids = {}
        for search in s.scalars(select(SavedSearch)):
            search.alert_email, ids[search.name] = True, search.id
        s.add(PushSubscription(user_id=uid, endpoint="https://fcm.googleapis.com/x",
                               p256dh="k", auth="a"))
        s.commit()
    _notify(uid, "c3", ids["Autos"])
    _notify(uid, "t3", ids["Nancy"])
    _notify(uid, CAR)  # its search was deleted: pushed, never mailed

    mails, pushes = [], []

    def send() -> tuple[int, int]:
        with db.session() as s:
            return (mail.send_digests(s, now(), send=mails.append),
                    push.send_pending(s, now(), send=lambda device, data: pushes.append(data)))

    switch(False)
    assert send() == (1, 1)
    assert "t3" in mails[0].get_content() and "c3" not in mails[0].get_content()
    assert pushes[0]["body"].startswith("t3")

    switch(True)  # still on the page, but no late message
    assert send() == (0, 0)
    assert c.get("/api/v1/notifications").json()["unread"] == 3


def test_the_log_counts_the_car_notifications_left_unsent(explorer, switch, caplog):  # noqa: F811
    app, _ = app_with([{"text": "ok"}])
    switch(True)
    c = login(app, "a@x.fr")
    uid = _uid("a@x.fr")
    _saved_with_cars(c)
    with db.session() as s:
        autos = s.scalar(select(SavedSearch.id).where(SavedSearch.name == "Autos"))
    switch(False)

    def left_unsent() -> list[str]:
        caplog.clear()
        with caplog.at_level(logging.INFO, "arpent.notices"), db.session() as s:
            notices.to_send(s, s.scalars(select(Notification)).all(), "pushed")
        return [r.getMessage() for r in caplog.records if r.name == "arpent.notices"]

    _notify(uid, "seaview")
    assert left_unsent() == []
    _notify(uid, CAR)
    _notify(uid, "another-car", autos)
    assert left_unsent() == ["notifications: 2 about cars left unsent (pushed)"]


def test_car_alerts_alone_send_nothing_while_cars_are_off(explorer, switch):  # noqa: F811
    switch(True)
    app, _ = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    _saved_with_cars(c)
    with db.session() as s:
        search = s.scalar(select(SavedSearch).where(SavedSearch.name == "Autos"))
        search.alert_email = True
        s.commit()
        _notify(_uid("a@x.fr"), "c3", search.id)
    switch(False)
    sent = []
    with db.session() as s:
        assert mail.send_digests(s, now(), send=sent.append) == 0
    assert sent == []


def test_the_worker_neither_alerts_on_nor_pays_for_a_car_search(explorer, switch):  # noqa: F811
    with closing(sqlite3.connect(explorer / "listings.db")) as conn, conn:
        conn.executescript(store._VIEWS)
    switch(True)
    app, _ = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    _saved_with_cars(c)
    at = now() + 10 * 86400

    def due() -> list[str]:
        with db.session() as s:
            return sorted(x.name for x in watch.due(s, at))

    assert due() == ["Autos", "Nancy"]
    switch(False)
    assert due() == ["Nancy"]

    with db.session() as s:  # the same two searches, as plain alerts
        for search in s.scalars(select(SavedSearch)):
            search.watch, search.checked_at = False, 1000
        s.commit()
    assert alerts.run_once(now=at).searches == 1
    with db.session() as s:  # its watermark waits with it
        marks = {x.name: x.checked_at for x in s.scalars(select(SavedSearch))}
    assert marks["Autos"] == 1000 and marks["Nancy"] > 1000


def test_a_removed_car_is_no_news(explorer, monkeypatch, switch):  # noqa: F811
    monkeypatch.setattr(store, "_DEFAULT_PATH", explorer / "listings.db")
    with store._connect(explorer / "listings.db") as conn:
        conn.execute("UPDATE listings SET removed_at = 2000 WHERE id IN (?, 'seaview')", (CAR,))
    assert set(favorites._removed([CAR, "seaview"], 1000)) == {"seaview"}
    switch(True)
    assert set(favorites._removed([CAR, "seaview"], 1000)) == {CAR, "seaview"}


# ----------------------------------------------------------- the assistant

def _car_agent(s) -> Agent:
    agents.sync_system(s)
    return s.scalar(select(Agent).where(Agent.slug == cars.AGENT))


def test_the_car_agent_is_hidden_but_its_row_stays(switch):
    app, _ = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    assert "L'Expert auto" not in [a["name"] for a in c.get("/api/v1/agents").json()]
    with db.session() as s:
        agent_id = _car_agent(s).id  # stored: its conversations and schedules hang on it
    for r in (c.get(f"/api/v1/agents/{agent_id}"),
              c.post("/api/v1/chats", json={"agent_id": agent_id}),
              c.post(f"/api/v1/agents/{agent_id}/runs", json={"question": "Une Clio ?"}),
              c.post("/api/v1/schedules", json={"agent_id": agent_id, "question": "?",
                                                "days": [1], "time": "08:00"})):
        assert (r.status_code, r.json()["detail"]) == (404, "agent introuvable")
    switch(True)
    assert c.get(f"/api/v1/agents/{agent_id}").json()["name"] == "L'Expert auto"


def test_the_general_agent_cannot_consult_the_car_agent(switch):
    def offered() -> tuple[str, list[str]]:
        tool = council.consult_agents()
        item = tool.input_schema["properties"]["consultations"]["items"]
        return tool.description, item["properties"]["agent"]["enum"]

    description, slugs = offered()
    assert cars.AGENT not in description and cars.AGENT not in slugs and len(slugs) == 7
    assert council._asks({"consultations": [{"agent": cars.AGENT, "question": "?"}]}) == (
        f"agent inconnu : {cars.AGENT}")
    switch(True)
    description, slugs = offered()
    assert cars.AGENT in description and cars.AGENT in slugs


def test_the_prompt_says_property_only(switch):
    for prompt in (loop.system_prompt(), loop.system_prompt(delegate=True)):
        assert "Le site ne couvre que l'immobilier" in prompt
        assert "automobile" not in prompt and "cars>" not in prompt and 'kind="car"' not in prompt
    switch(True)
    prompt = loop.system_prompt()
    assert "immobilière et automobile du site" in prompt
    assert "ne couvre que l'immobilier" not in prompt and "cars>" not in prompt


def test_the_assistant_holds_no_car_tool(switch):
    wide = mcp_bridge.ToolPolicy(allow_paid=True)
    assert not wide.permits("detect_underpriced_cars") and wide.permits("search_cache")
    assert "detect_underpriced_cars" not in dict(asyncio.run(agents.available_tools()))
    switch(True)
    assert wide.permits("detect_underpriced_cars")
    assert "detect_underpriced_cars" in dict(asyncio.run(agents.available_tools()))


def _say(c: TestClient, chat_id: str, text: str) -> None:
    r = c.post(f"/api/v1/chats/{chat_id}/messages", json={"text": text})
    assert r.status_code == 200 and "event: done" in r.text


def test_a_conversation_with_the_car_agent_goes_on_with_the_site_assistant(switch):
    switch(True)
    app, fake = app_with([{"text": "Une Clio à 9 000 €."}])
    c = login(app, "a@x.fr")
    with db.session() as s:
        agent_id = _car_agent(s).id
    chat = c.post("/api/v1/chats", json={"agent_id": agent_id}).json()
    _say(c, chat["id"], "Une Clio à 9 000 €, c'est cher ?")
    assert "L'Expert auto" in fake.seen[-1][0].content

    switch(False)
    _say(c, chat["id"], "Et une Golf ?")
    prompt = fake.seen[-1][0].content
    assert "L'Expert auto" not in prompt and "Le site ne couvre que l'immobilier" in prompt
    read = c.get(f"/api/v1/chats/{chat['id']}")
    assert read.status_code == 200 and len(read.json()["messages"]) == 4
    assert chat["id"] in {x["id"] for x in c.get("/api/v1/chats").json()}


def test_a_schedule_of_the_car_agent_is_skipped_with_its_reason_then_resumes(switch):
    switch(True)
    app, _ = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    with db.session() as s:
        user = s.scalar(select(User).where(User.email == "a@x.fr"))
        made = schedules.create(s, user, _car_agent(s), "Quelles Golf ?", None, range(1, 8),
                                "08:00", "Europe/Paris", at=1_800_000_000)
        schedule_id, first = made.id, made.next_run_at

    switch(False)
    with db.session() as s:
        assert schedules.fire_due(s, first, offered_models=list) == []
    (listed,) = c.get("/api/v1/schedules").json()
    assert listed["skipped"] == schedules.SKIP_CARS and listed["agent_name"] == "L'Expert auto"
    assert listed["active"] and listed["next_run_at"] > first

    switch(True)
    with db.session() as s:
        assert len(schedules.fire_due(s, listed["next_run_at"], offered_models=list)) == 1
        assert s.get(AgentSchedule, schedule_id).skipped is None


def test_a_personal_agent_keeps_its_car_tool_through_an_edit(switch):
    switch(True)
    app, _ = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    mine = c.post("/api/v1/agents", json={
        "name": "Mixte", "tools": ["search_cache", "detect_underpriced_cars"]}).json()
    path = f"/api/v1/agents/{mine['id']}"

    switch(False)
    assert c.get(path).json()["tools"] == ["search_cache"]
    assert c.patch(path, json={"tools": ["dossier"]}).json()["tools"] == ["dossier"]
    refused = c.patch(path, json={"tools": ["detect_underpriced_cars"]})
    assert refused.status_code == 400

    switch(True)
    assert c.get(path).json()["tools"] == ["detect_underpriced_cars", "dossier"]


# --------------------------------------------------------- paid collection

def test_the_refresh_skips_car_searches_even_from_a_config_file(caplog, switch, tmp_path):
    mine = tmp_path / "searches.json"
    mine.write_text(json.dumps([{"brand": "Tesla"}, {"kind": "for_rent", "department": "74"}]))
    with caplog.at_level(logging.INFO, "refresh_pool"):
        kept = refresh_pool._without_cars(refresh_pool.DEFAULT_SEARCHES)
        assert {s["kind"] for s in kept} == {"for_sale", "for_rent"}
        assert refresh_pool._without_cars(refresh_pool._load_config(str(mine))) == [
            {"kind": "for_rent", "department": "74"}]
    assert "10 search(es) skipped" in caplog.text and "1 search(es) skipped" in caplog.text
    switch(True)
    assert refresh_pool._without_cars(refresh_pool.DEFAULT_SEARCHES) == refresh_pool.DEFAULT_SEARCHES


def test_a_refresh_with_cars_off_never_asks_for_one(monkeypatch):
    asked = []

    async def one(search, pages):
        asked.append(search["kind"])
        return {"seen_ids": set(), "upserted": {"inserted": 0, "updated": 0, "price_changed": 0}}

    monkeypatch.setattr(refresh_pool, "_refresh_one", one)
    monkeypatch.setattr(sys, "argv", ["refresh_pool"])
    assert refresh_pool.main() == 0
    assert asked == ["for_sale", "for_sale", "for_rent"]


@pytest.mark.parametrize("main_of, argv", [
    (indexer, ["--department", "74", "--kind", "car"]),
    (export_atlas, ["--kind", "car"]),
])
def test_the_command_lines_refuse_cars_and_say_why(monkeypatch, capsys, main_of, argv):
    monkeypatch.setattr(sys, "argv", ["prog", *argv])
    with pytest.raises(SystemExit) as stop:
        main_of.main()
    assert stop.value.code == 2 and cars.REFUSED in capsys.readouterr().err


def test_the_car_only_script_refuses_to_start():
    """In a process of its own: importing it loads the developer's `.env`."""
    script = Path(refresh_pool.__file__).with_name("bulk_scrape.py")
    r = subprocess.run([sys.executable, str(script), "--brand", "Tesla"], capture_output=True,
                       text=True, env={**os.environ, "ARPENT_CARS": "0"}, timeout=60)
    assert r.returncode == 2 and cars.REFUSED in r.stderr
