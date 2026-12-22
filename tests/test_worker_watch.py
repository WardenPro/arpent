"""Veille IA (worker/watch.py): the saved search run live at its rhythm, its new
ads and price drops ranked, and only the model's picks notified.

The live run and the model are scripted: the fake `search` tool writes its ad
into the demo world's listings.db, as the MCP server does; Géorisques and the
yield are stubbed, so the points of each ad are known."""
from __future__ import annotations

import asyncio
import json
import sqlite3
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import select

from arpent import duck
from arpent.appdb import accounts, db
from arpent.appdb.models import Notification, SavedSearch, Usage, User
from arpent.assistant import config, service
from arpent.assistant.providers.fake import FakeProvider
from arpent.tools.cache_search import CacheQuery
from arpent.worker import alerts, watch

from .test_cache_search import _COLUMNS, _ad
from .test_web import world  # noqa: F401 — fixture re-export
from .test_worker_alerts import HOUR, T0, listings  # noqa: F401 — fixture re-export

PROVIDERS = """
providers:
  local: {type: fake, models: {rapide: {label: Rapide, cost_in: 1, cost_out: 2}}}
"""


class Tools:
    """A ToolBox stand-in: records each live search and writes its ad."""

    def __init__(self, path, *, error=False):
        self.path, self.error, self.calls = path, error, []

    @asynccontextmanager
    async def __call__(self, policy):
        assert policy.allow_paid and policy.allowlist == frozenset({"search"})
        yield self

    async def call(self, name, args):
        self.calls.append((name, args))
        if self.error:
            return json.dumps({"error": "budget du jour atteint"}), True
        conn = sqlite3.connect(self.path)
        conn.execute(f"INSERT INTO listings ({_COLUMNS}) VALUES ({','.join('?' * 21)})",
                     _ad("live", 120_000, title="Trouvé en direct", first_seen=T0 + 3 * HOUR - 10))
        conn.commit()
        conn.close()
        duck.close()
        return "{}", False


def _assistant(tools, script=None):
    fake = FakeProvider(script or [{"text": "pas du JSON"}])
    return service.Assistant(config=config.parse(PROVIDERS), provider_for=lambda s, m: fake,
                             tools=tools), fake


def _user(email="a@x.fr", admin=True):
    with db.session() as s:
        user = accounts.create_user(s, email, "Camille", "correct horse battery", is_admin=admin)
        s.commit()
        return user.id


def _search(user_id, query="city=Nancy", every=6, **kw):
    with db.session() as s:
        row = SavedSearch(user_id=user_id, name="Nancy", query=query, created_at=T0,
                          alert_new=kw.get("new", True), alert_price_drop=kw.get("drop", True),
                          watch=True, watch_every_h=every)
        s.add(row)
        s.commit()
        return row.id


@pytest.fixture
def figures(monkeypatch):
    """Discounts, yields and risks of the ads, by id."""
    decote = {"fresh": 5.0, "cut": 20.0, "live": 12.0}
    real = watch.listing_cards

    def cards(ids):
        found = real(ids)
        for lid, card in found.items():
            card["market"] = {"decote_pct": decote.get(lid)}
        return found

    async def risks(card):
        return ["zone inondable"] if card["id"] == "fresh" else []

    monkeypatch.setattr(watch, "listing_cards", cards)
    monkeypatch.setattr(watch, "commune_yield", lambda insee, ptype, furnished=None: 6.0)
    monkeypatch.setattr(watch, "risks_near", risks)
    monkeypatch.setattr(watch.brd_secrets, "search_ready", lambda: True)


def _notes():
    with db.session() as s:
        return [(n.kind, n.listing_id, n.detail)
                for n in s.scalars(select(Notification).order_by(Notification.id))]


def run(assistant, now):
    return asyncio.run(watch.run_once(assistant, now=now))


def test_a_non_comparable_price_is_not_suggested_to_the_watch_agent(monkeypatch):
    event = alerts.Event("new_listing", "viager", 123, "Viager", "")
    monkeypatch.setattr(watch, "listing_cards", lambda ids: {"viager": {"price_warning": "Viager"}})
    assert asyncio.run(watch.shortlist([event])) == []


def test_live_run_then_the_model_picks_and_only_its_picks_are_notified(listings, figures):  # noqa: F811 — pytest fixture injection
    uid = _user()
    sid = _search(uid)
    tools = Tools(listings)
    picks = {"picks": [{"id": "cut", "why": "20 % sous le marché et prix en baisse."},
                       {"id": "live", "why": "Nouveau, 12 % sous le marché."},
                       {"id": "inconnu", "why": "pas dans la liste"}]}
    assistant, fake = _assistant(tools, [{"text": "```json\n" + json.dumps(picks) + "\n```"}])
    result = run(assistant, T0 + 3 * HOUR)
    assert (result.searches, result.live, result.picked, result.failed) == (1, 1, 2, [])
    ((name, args),) = tools.calls
    assert name == "search" and args == {
        "site": "leboncoin", "limit": watch.LIVE_LIMIT,
        "filters": {"kind": "for_sale", "city": "Nancy"},
        # The veille's rhythm (6 h here) bounds the age of a reused search.
        "max_age_days": 0.225}
    assert _notes() == [("ai_pick", "cut", "20 % sous le marché et prix en baisse."),
                        ("ai_pick", "live", "Nouveau, 12 % sous le marché.")]
    # The model saw the shortlist with its figures, best first.
    body = json.loads(fake.seen[0][-1].content)
    assert [b["id"] for b in body["biens"]] == ["cut", "live", "fresh"]
    assert body["biens"][2]["risques"] == ["zone inondable"]
    assert body["criteres"] == {"kind": "for_sale", "city": "Nancy"}
    with db.session() as s:
        row = s.get(SavedSearch, sid)
        assert (row.watched_at, row.checked_at) == (T0 + 3 * HOUR, T0 + 3 * HOUR)
        (usage,) = s.scalars(select(Usage)).all()
        assert usage.user_id == uid and usage.chat_id is None and usage.cost_usd > 0
    # The plain alerts leave a watched search alone.
    assert alerts.run_once(now=T0 + 3 * HOUR).searches == 0


def test_the_rhythm_and_no_pick_twice(listings, figures):  # noqa: F811 — pytest fixture injection
    _search(_user(), every=6)
    tools = Tools(listings)
    assistant, _ = _assistant(tools)
    assert run(assistant, T0 + 3 * HOUR).picked == 3  # unreadable answer: the top three
    assert run(assistant, T0 + 8 * HOUR).searches == 0  # 5 h later: not due
    again = run(assistant, T0 + 9 * HOUR)
    assert (again.searches, again.picked) == (1, 0)
    assert len(tools.calls) == 2
    assert [n[1] for n in _notes()] == ["cut", "live", "fresh"]


def test_fallback_lines_say_the_figures(listings, figures):  # noqa: F811 — pytest fixture injection
    _search(_user())
    assistant, _ = _assistant(Tools(listings))
    run(assistant, T0 + 3 * HOUR)
    lines = {lid: detail for _, lid, detail in _notes()}
    drop = f"−10 % : {alerts.euros(200_000)} → {alerts.euros(180_000)}"
    assert lines["cut"] == (f"20 % sous le marché; prix en baisse ({drop}); "
                            "rendement brut de la commune 6 %; aucun risque majeur relevé")
    assert lines["fresh"].endswith("risques : zone inondable")


def test_no_live_run_for_others_nor_a_model_past_the_quota(listings, figures):  # noqa: F811 — pytest fixture injection
    uid = _user("b@x.fr", admin=False)
    _search(uid)
    with db.session() as s:
        s.get(User, uid).quota_usd = 0.000001
        s.add(Usage(user_id=uid, model="local/rapide", input_tokens=10, output_tokens=10,
                    cost_usd=1.0))
        s.commit()
    tools = Tools(listings)
    assistant, fake = _assistant(tools)
    result = run(assistant, T0 + 3 * HOUR)
    assert (result.live, result.picked) == (0, 2)  # the index only: no « live » ad
    assert tools.calls == [] and fake.seen == []


def test_a_failed_live_run_still_reads_the_index(listings, figures):  # noqa: F811 — pytest fixture injection
    _search(_user())
    assistant, _ = _assistant(Tools(listings, error=True))
    result = run(assistant, T0 + 3 * HOUR)
    assert (result.live, result.picked, result.failed) == (0, 2, [])


def test_model_criteria_keep_zero_bounds_and_omit_sort_and_paging():
    cq = CacheQuery(kind="car", mileage_max=0, sort="price_asc", page=2, page_size=50)
    assert watch._criteria(cq) == {"kind": "car", "mileage_max": 0}


def test_live_arguments_carry_every_filter():
    cq = CacheQuery(kind="for_sale", q="vue mer, piscine", department="2a", dpe_max="C",
                    near="43.17,5.6", radius_km=2.5, price_max=300000, rooms_min=3)
    assert watch.live_arguments(cq) == {
        "site": "leboncoin", "limit": watch.LIVE_LIMIT, "query": "vue mer piscine",
        "filters": {"kind": "for_sale", "department": "2A", "price_max": 300000.0,
                    "rooms_min": 3, "dpe": ["A", "B", "C"],
                    "near": {"lat": 43.17, "lng": 5.6, "radius_m": 2500}}}


def test_a_veille_accepts_only_a_search_younger_than_its_rhythm():
    """`search` would otherwise answer from a 5-day-old sweep, and a veille
    that runs every few hours would never see a new ad."""
    args = watch.live_arguments(CacheQuery(kind="for_sale", city="Metz"), every_h=6)
    assert args["max_age_days"] == round(6 * watch.FRESH_SHARE / 24, 4) < 6 / 24
    assert "max_age_days" not in watch.live_arguments(CacheQuery(kind="for_sale"))


def test_parse_picks_keeps_only_shortlisted_ids():
    e = alerts.Event("new_listing", "a", 1, "T", "d")
    short = [watch.Candidate(e, {"id": "a"})]
    assert watch.parse_picks('{"picks": [{"id": "a", "why": " ok \\n "}, {"id": "a"}]}',
                             short)[0].why == "ok"
    assert watch.parse_picks("rien", short) == []
    assert watch.parse_picks('{"picks": "a"}', short) == []


@pytest.mark.parametrize("code,flagged", [
    ("0", False), ("1", False), ("2", True), ("3", True), (None, False), ("?", False),
])
def test_clay_counts_as_a_risk_from_a_medium_exposure(monkeypatch, code, flagged):
    """/rga répond pour tout point de France, « pas d'exposition » compris : depuis
    que le dossier lit son objet plat (n=1), seule une exposition moyenne ou forte
    pénalise une annonce de la veille."""
    async def risks(insee, lat, lng, radius_m):
        return {"rga": {"n": 1, "first": {"codeExposition": code}},
                "azi": {"n": 0, "first": None}, "icpe": {"error": "timeout after 12s"}}

    monkeypatch.setattr(watch.dossier, "risks", risks)
    found = asyncio.run(watch.risks_near({"lat": 48.69, "lng": 6.18, "insee_code": "54395"}))
    assert found == (["argiles (retrait-gonflement)"] if flagged else [])


def test_other_families_count_as_soon_as_they_list_something(monkeypatch):
    async def risks(insee, lat, lng, radius_m):
        return {"azi": {"n": 1, "first": {}}, "icpe": {"n": 2, "first": {}}}

    monkeypatch.setattr(watch.dossier, "risks", risks)
    found = asyncio.run(watch.risks_near({"lat": 48.69, "lng": 6.18}))
    assert found == ["zone inondable", "site industriel classé proche"]


def test_a_search_for_furnished_rentals_is_priced_on_furnished_rents(listings, figures, monkeypatch):  # noqa: F811 — pytest fixture injection
    asked = []

    def commune_yield(insee, ptype, furnished):
        asked.append(furnished)
        return 6.0

    monkeypatch.setattr(watch, "commune_yield", commune_yield)
    event = alerts.Event("new_listing", "fresh", 100_000, "T2", "")
    [found] = asyncio.run(watch.shortlist([event], True))
    assert asked == [True] and found.furnished is True
    [plain] = asyncio.run(watch.shortlist([event]))
    assert asked == [True, None] and plain.furnished is None


@pytest.mark.parametrize("furnished,said", [
    (True, " (loyers meublés)"), (False, " (loyers non meublés)"), (None, "")])
def test_the_reason_says_which_rents_the_yield_rests_on(furnished, said):
    event = alerts.Event("new_listing", "a", 1, "T2", "")
    line = watch.figures_line(watch.Candidate(event, {}, yield_pct=6.0, furnished=furnished))
    assert line == f"rendement brut de la commune{said} 6 %; aucun risque majeur relevé"


def test_the_yield_is_that_of_the_type_and_the_side_asked_for(monkeypatch):
    asked = []

    def commune_yield(**kw):
        asked.append(kw)
        return {"gross_yield_pct": 6}

    monkeypatch.setattr(watch.yields, "commune_yield", commune_yield)
    assert watch.commune_yield("54395", "house", False) == 6.0
    assert asked == [{"insee": "54395", "property_type": "house", "furnished": False}]


def test_the_model_reads_every_field_of_the_ad():
    fields = {"price": 700, "surface": 60.0, "rooms": 3, "property_type": "apartment", "dpe": "C",
              "furnished": False, "city": "Nancy", "zipcode": "54000", "price_per_sqm": 12,
              "excerpt": "Proche gare."}
    event = alerts.Event("new_listing", "a", 1, "T3", "détail")
    messages = watch.prompt(SavedSearch(name="Nancy"), CacheQuery(kind="for_rent"),
                            [watch.Candidate(event, {**fields, "title": "T3", "url": "u"})])
    [seen] = json.loads(messages[-1].content)["biens"]
    assert seen == {"id": "a", "evenement": "nouvelle annonce", "detail": "détail", "titre": "T3", **fields,
                    "decote_pct": None, "rendement_brut_commune_pct": None, "risques": []}


def test_a_watched_search_hands_its_state_to_the_shortlist(listings, figures, monkeypatch):  # noqa: F811 — pytest fixture injection
    asked = []

    async def shortlist(events, furnished=None):
        asked.append(furnished)
        return []

    monkeypatch.setattr(watch, "shortlist", shortlist)
    _search(_user(), "kind=for_rent&city=Nancy&furnished=true")
    run(_assistant(Tools(listings))[0], T0 + 3 * HOUR)
    assert asked == [True]


def test_a_drop_already_told_from_the_favourites_is_not_picked(listings, figures):  # noqa: F811 — pytest fixture injection
    uid = _user(admin=False)
    _search(uid)
    with db.session() as s:
        s.add(Notification(user_id=uid, kind="price_drop", listing_id="cut", event_at=T0 + 2 * HOUR,
                           title="t", detail="d", search_name="Favoris"))
        s.commit()
    assistant, _ = _assistant(Tools(listings))
    run(assistant, T0 + 3 * HOUR)
    assert [(kind, lid) for kind, lid, _ in _notes()] == [("price_drop", "cut"), ("ai_pick", "fresh")]


def test_only_a_pick_or_a_drop_told_to_this_person_counts_as_told():
    a, b = _user(), _user("b@x.fr")
    with db.session() as s:
        for uid, kind, lid in ((a, "ai_pick", "picked"), (a, "price_drop", "dropped"),
                               (a, "new_listing", "listed"), (b, "ai_pick", "of-another")):
            s.add(Notification(user_id=uid, kind=kind, listing_id=lid, event_at=T0, title="t",
                               detail="d", search_name="Nancy"))
        s.commit()
        events = [alerts.Event("price_drop", lid, T0, "t", "d")
                  for lid in ("picked", "dropped", "listed", "of-another")]
        assert watch.already_told(s, a, events) == {("picked", T0), ("dropped", T0)}
