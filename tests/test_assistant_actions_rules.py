"""What each action answers to the model, shows and writes, word for word: the
account is a database in memory, the listings cache two functions."""
from __future__ import annotations

import asyncio
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from arpent.appdb import saved
from arpent.appdb.models import Base, Favorite, SavedSearch, User
from arpent.assistant import actions
from arpent.tools import cache_search

FLAT = {"id": "flat", "title": "T3 lumineux à rénover", "price": 150_000, "kind": "for_sale",
        "city": "Nancy", "images": ["https://x/2.jpg"]}
KEPT = {"id": "flat", "title": "T3 lumineux à rénover", "price": 150_000.0, "kind": "for_sale",
        "image": "https://x/2.jpg", "city": "Nancy"}
NANCY = {"city": "Nancy", "price_max": 200_000}
ON = {"alert_new": True, "alert_price_drop": True, "alert_email": False}
SAID_ON = {"nouvelles_annonces": True, "baisses_de_prix": True, "e_mail": False}
VEILLE = ("la veille IA est payante : elle ne se règle pas ici, seulement par la personne "
          "elle-même, sur la page Notifications")
NO_EMAIL_ALONE = ("l'e-mail accompagne une alerte : il faut aussi les nouvelles annonces ou les "
                  "baisses de prix")
DONE = ("fait. Une carte l'affiche sous ta réponse, avec un lien et un bouton « Annuler » : dis-le "
        "en une phrase courte.")
TO_CONFIRM = ("RIEN n'est encore fait : une carte sous ta réponse demande à la personne de "
              "confirmer. Dis-le ainsi, jamais « c'est fait ».")


@pytest.fixture
def account():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        for uid in ("me", "other"):
            s.add(User(id=uid, email=f"{uid}@x.fr", name=uid, password_hash="x"))
        s.commit()
        yield s
    engine.dispose()


@pytest.fixture
def acts(account):
    asked = []

    def count(cq):
        asked.append(cq)
        return 7

    out = actions.Actions(account, account.get_one(User, "me"), "un favori, une alerte",
                          card=lambda lid: FLAT if lid == "flat" else None, count=count)
    out.asked = asked
    return out


def do(acts, tool, **args):
    text, ok, block = asyncio.run(acts.handle(tool, args))
    answer = json.loads(text)
    assert ok is ("error" not in answer)
    assert text == json.dumps(answer, ensure_ascii=False)  # « à », not « \\u00e0 »
    return answer, block


def refused(acts, tool, **args):
    answer, block = do(acts, tool, **args)
    assert block is None and set(answer) == {"error"}
    return answer["error"]


def search(s, sid="s1", user="me", **more):
    row = SavedSearch(id=sid, user_id=user, **{"name": "Nancy", "query": "city=Nancy", **more})
    s.add(row)
    s.commit()
    return row


# ------------------------------------------------------------ favourites

def test_adding_a_favourite(acts, account):
    assert do(acts, "add_favorite", listing_id="flat") == (
        {"done": True, "note": DONE, "annonce": "T3 lumineux à rénover"},
        {"type": "action", "action": "add_favorite", "done": True, "listing": KEPT})
    account.rollback()  # committed: nothing to lose
    assert json.loads(account.get_one(Favorite, ("me", "flat")).snapshot) == KEPT
    assert do(acts, "add_favorite", listing_id="flat") == (
        {"already": True, "note": "déjà dans ses favoris : rien à faire, dis-le"}, None)


def test_a_favourite_nobody_asked_for_is_only_offered(acts, account):
    acts.said = "Il est bien ?"
    assert do(acts, "add_favorite", listing_id="flat") == (
        {"to_confirm": True, "note": TO_CONFIRM, "annonce": "T3 lumineux à rénover"},
        {"type": "action", "action": "add_favorite", "done": False, "listing": KEPT})
    assert account.get(Favorite, ("me", "flat")) is None


def test_an_unknown_ad(acts, caplog):
    why = "annonce inconnue : {} — reprends un id renvoyé par search_cache"
    assert refused(acts, "add_favorite", listing_id="z" * 70) == why.format("z" * 64)
    assert refused(acts, "add_favorite") == why.format("")
    assert not caplog.records
    asked = []
    acts.card = asked.append
    refused(acts, "add_favorite", listing_id=12)
    assert asked == ["12"]
    acts.card = lambda _: 1 / 0
    assert refused(acts, "add_favorite", listing_id="flat") == why.format("flat")
    assert [r.getMessage() for r in caplog.records] == [
        "favourite: the listings cache could not be read"]


def test_taking_a_favourite_away_is_only_offered(acts, account):
    unknown = "cette annonce n'est pas dans ses favoris (list_saved les donne)"
    account.add(Favorite(user_id="other", listing_id="flat", snapshot="{}"))
    account.commit()
    assert refused(acts, "remove_favorite", listing_id="flat") == unknown
    account.add(Favorite(user_id="me", listing_id="None", snapshot="{}"))
    account.commit()
    assert refused(acts, "remove_favorite") == unknown
    do(acts, "add_favorite", listing_id="flat")
    assert do(acts, "remove_favorite", listing_id="flat") == (
        {"to_confirm": True, "note": TO_CONFIRM, "annonce": "T3 lumineux à rénover"},
        {"type": "action", "action": "remove_favorite", "done": False, "listing": KEPT})
    assert account.get(Favorite, ("me", "flat")) is not None


@pytest.mark.parametrize(("card", "kept"), [
    ({"images": ["https://" + "a" * 2040]}, {"image": "https://" + "a" * 2040}),
    ({"images": ["https://" + "a" * 2041, "https://ok"]}, {"image": "https://ok"}),
    ({"images": ["http://x/1.jpg"]}, {}), ({"images": None}, {}),
    ({"price": 0}, {"price": 0.0}), ({"price": 0.5}, {"price": 0.5}), ({"price": -1}, {}),
    ({"kind": "for_sale"}, {"kind": "for_sale"}), ({"kind": "for_rent"}, {"kind": "for_rent"}),
    ({"kind": "car"}, {"kind": "car"}), ({"kind": "boat"}, {}),
    ({"title": "t" * 201, "city": "c" * 101}, {"title": "t" * 200, "city": "c" * 100}),
    ({"title": "", "city": ""}, {}),
])
def test_what_a_snapshot_keeps(card, kept):
    empty = dict.fromkeys(("title", "price", "kind", "image", "city"))
    assert actions.snapshot({"id": "x", **card}).model_dump() == {"id": "x", **empty, **kept}


# -------------------------------------------------------- saved searches

def test_saving_a_search(acts, account):
    answer, block = do(acts, "save_search", name="  Appartement   à Nancy ", filters=NANCY)
    assert answer == {"done": True, "note": DONE, "recherche": "Appartement à Nancy",
                      "alertes": SAID_ON, "annonces_en_cache_aujourd_hui": 7}
    account.rollback()
    (row,) = saved.searches(account, "me")
    assert block == {"type": "action", "action": "save_search", "done": True, "after": ON,
                     "search": {"id": row.id, "name": "Appartement à Nancy",
                                "query": "city=Nancy&price_max=200000"}}
    assert (row.name, row.query, row.alert_new, row.alert_price_drop, row.alert_email, row.watch) == (
        "Appartement à Nancy", "city=Nancy&price_max=200000", True, True, False, False)
    (cq,) = acts.asked
    assert cq.model_dump(exclude_unset=True) == {"city": "Nancy", "price_max": 200_000, "page_size": 1}


def test_a_search_nobody_asked_for_is_only_offered(acts, account):
    acts.said = "Il y en a beaucoup ?"
    answer, block = do(acts, "save_search", name="n" * 121, filters=NANCY, alert_new=False,
                       alert_email=True)
    assert answer == {"to_confirm": True, "note": TO_CONFIRM, "recherche": "n" * 120,
                      "alertes": {"nouvelles_annonces": False, "baisses_de_prix": True, "e_mail": True},
                      "annonces_en_cache_aujourd_hui": 7}
    assert block == {"type": "action", "action": "save_search", "done": False,
                     "after": {"alert_new": False, "alert_price_drop": True, "alert_email": True},
                     "search": {"id": None, "name": "n" * 120, "query": "city=Nancy&price_max=200000"}}
    assert saved.searches(account, "me") == []


def test_a_cache_that_cannot_be_read_leaves_the_figure_out(acts, caplog):
    acts.count = lambda _: 1 / 0
    answer, _ = do(acts, "save_search", name="x", filters=NANCY)
    assert answer == {"done": True, "note": DONE, "recherche": "x", "alertes": SAID_ON}
    assert [r.getMessage() for r in caplog.records] == [
        "saved search: the listings cache could not be read"]


def test_the_same_search_gets_what_is_asked_where_it_already_is(acts, account):
    search(account, "s0", query="city=Metz")
    row = search(account, "s1", name="La mienne", alert_price_drop=True)
    before = {"alert_new": False, "alert_price_drop": True, "alert_email": False}
    assert do(acts, "save_search", name="x", filters={"city": "NANCY"}, alert_price_drop=False) == (
        {"done": True, "note": DONE, "recherche": "La mienne", "alertes": SAID_ON},
        {"type": "action", "action": "set_alerts", "done": True, "before": before, "after": ON,
         "search": {"id": "s1", "name": "La mienne", "query": "city=Nancy"}})
    account.rollback()
    assert (row.alert_new, row.alert_price_drop, row.alert_email) == (True, True, False)
    assert do(acts, "save_search", name="x", filters={"city": "Nancy"}) == ({
        "already": True, "recherche": "La mienne", "alertes": SAID_ON,
        "note": "cette recherche est déjà enregistrée avec ces réglages : rien à faire, dis-le"}, None)
    assert len(saved.searches(account, "me")) == 2


def test_switching_on_acts_switching_off_asks(acts, account):
    row = search(account)
    assert do(acts, "set_search_alerts", search_id="s1", alert_new=True)[1]["done"] is True
    answer, block = do(acts, "set_search_alerts", search_id="s1", alert_new=False,
                       alert_price_drop=True)
    assert answer == {"to_confirm": True, "note": TO_CONFIRM, "recherche": "Nancy", "alertes": {
        "nouvelles_annonces": False, "baisses_de_prix": True, "e_mail": False}}
    assert (block["before"]["alert_new"], block["after"]["alert_new"], block["done"]) == (True, False, False)
    assert (row.alert_new, row.alert_price_drop) == (True, False)
    acts.said = "D'accord"
    assert do(acts, "set_search_alerts", search_id="s1", alert_price_drop=True)[1]["done"] is False


def test_all_off_is_offered_and_an_email_joins_an_alert(acts, account):
    search(account, **ON)
    off = {"alert_new": False, "alert_price_drop": False}
    assert do(acts, "set_search_alerts", search_id="s1", **off)[1]["after"] == {**off, "alert_email": False}
    assert do(acts, "set_search_alerts", search_id="s1", alert_email=True)[0]["done"] is True


def test_what_an_alert_cannot_be(acts, account):
    search(account, "theirs", user="other")
    search(account, "watched", query="city=Metz", watch=True)
    search(account, "running", query="city=Toul", watch=True, alert_new=True)
    set_ = "set_search_alerts"
    assert refused(acts, set_, search_id="theirs", alert_new=True) == "recherche introuvable"
    assert refused(acts, set_, alert_new=True) == "recherche introuvable"
    assert refused(acts, set_, search_id="watched") == (
        "dis quoi régler : alert_new, alert_price_drop ou alert_email")
    assert refused(acts, set_, search_id="watched", alert_new="x", alert_email="z") == (
        "valeur invalide : alert_new, alert_email")
    assert refused(acts, set_, search_id="watched", alert_email=True) == NO_EMAIL_ALONE
    assert refused(acts, set_, search_id="watched", alert_new=True) == (
        f"ces alertes relanceraient la veille IA de cette recherche : {VEILLE}")
    assert do(acts, set_, search_id="running", alert_price_drop=True)[0]["done"] is True
    for paid in ({"watch": True}, {"watch_every_h": 6}):
        assert refused(acts, set_, search_id="running", alert_new=True, **paid) == VEILLE
        assert refused(acts, "save_search", name="x", filters=NANCY, **paid) == VEILLE
    assert refused(acts, "save_search", name="x", filters=NANCY, alert_new=False,
                   alert_price_drop=False, alert_email=True) == NO_EMAIL_ALONE
    assert refused(acts, "save_search", filters=NANCY) == "valeur invalide : name"
    assert refused(acts, "save_search", name="x") == "filters : les filtres de la recherche, en objet"


NO_PLACE = ("il manque le lieu : une alerte sur toute la France ne sert à rien. Demande à la "
            "personne où chercher (commune, code postal ou département), puis rappelle l'outil")
POSSIBLE = ("kind, q, property_type, city, zipcode, department, price_min, price_max, surface_min, "
            "surface_max, rooms_min, furnished, dpe_max, seller_kind, near, radius_km, seen_days, "
            "station_max_m, school_max_m, school_level")


@pytest.mark.parametrize(("raw", "why"), [
    (None, "filters : les filtres de la recherche, en objet"),
    ({"city": "", "q": None}, NO_PLACE), ({"near_lat": 48.7}, NO_PLACE), ({"near_lng": 6.2}, NO_PLACE),
    ({"city": "Nancy", "kind": "car"}, "les alertes portent sur l'immobilier : kind for_sale ou for_rent"),
    ({"city": "Nancy", "furnished": True}, "furnished : seulement pour une location, avec kind for_rent"),
    ({"city": "Nancy", **dict.fromkeys("fedcba", 1)},
     f"filtres inconnus ici : a, b, c, d, e — filtres possibles : {POSSIBLE}"),
    ({"city": "Nancy", "price_max": "x", "dpe_max": "Z"}, "filtres invalides : price_max, dpe_max"),
])
def test_filters_that_make_no_alert(raw, why):
    assert actions._filters(raw) == why


@pytest.mark.parametrize(("raw", "kept"), [
    ({"city": "Nancy", "radius_km": 5, "sort": "price", "page": 2, "page_size": 5, "offset": 10,
      "q": "", "zipcode": None}, {"city": "Nancy"}),
    ({"zipcode": "54000"}, {"zipcode": "54000"}), ({"department": "54"}, {"department": "54"}),
    ({"near_lat": 48.7, "near_lng": 6.2, "radius_km": 5}, {"near": "48.7,6.2", "radius_km": 5.0}),
    ({"near": "48.7,6.2"}, {"near": "48.7,6.2"}),
    ({"city": "Nancy", "kind": "for_rent", "furnished": False},
     {"city": "Nancy", "kind": "for_rent", "furnished": False}),
])
def test_filters_as_the_explorer_has_them(raw, kept):
    assert actions._filters(raw).model_dump(exclude_unset=True) == kept


# ------------------------------------------------- the limits of an answer

def test_five_actions_and_no_more(acts, account):
    for i in range(5):
        do(acts, "save_search", name="x", filters={"city": f"Ville {i}"})
        refused(acts, "add_favorite", listing_id="none")  # a refusal is not counted
    assert refused(acts, "save_search", name="x", filters=NANCY) == (
        "déjà 5 actions dans cette réponse : dis lesquelles sont faites, et propose de continuer "
        "au prochain message")
    assert len(do(acts, "list_saved")[0]["recherches"]) == 5


def test_the_caps_of_the_site(acts, account, monkeypatch):
    monkeypatch.setattr(saved, "MAX_FAVORITES", 0)
    monkeypatch.setattr(saved, "MAX_SEARCHES", 0)
    assert refused(acts, "add_favorite", listing_id="flat") == "au plus 0 favoris"
    assert refused(acts, "save_search", name="x", filters=NANCY) == "au plus 0 recherches"


def test_a_favourite_added_twice_keeps_the_latest_snapshot(account):
    assert saved.add_favorite(account, "me", "a", "1") is True
    account.flush()
    assert saved.add_favorite(account, "me", "a", "2") is False
    account.commit()
    assert saved.favorite(account, "me", "a").snapshot == "2"


def test_a_refusal_leaves_nothing_half_written(acts, account, monkeypatch):
    def half(db, user_id, *_):
        db.add(Favorite(user_id=user_id, listing_id="half", snapshot="{}"))
        raise saved.SavedError("non")

    monkeypatch.setattr(saved, "add_favorite", half)
    assert refused(acts, "add_favorite", listing_id="flat") == "non"
    account.commit()
    assert account.get(Favorite, ("me", "half")) is None


# ----------------------------------------------------------- what is told

def test_what_is_saved_is_listed(acts, account):
    search(account, "s1", name="Vieille", created_at=1)
    search(account, "s2", name="Récente", created_at=2, watch=True, **ON)
    search(account, "s3", user="other")
    rows = [("me", "a", 1, {"id": "a", "title": "A", "price": 1, "city": "Metz", "image": "i", "kind": "for_rent"}),
            ("me", "b", 2, {"id": "b"}), ("me", "c", 3, {"id": "c", "kind": "car"}),
            ("other", "d", 4, {"id": "d"})]
    for user, lid, at, snap in rows:
        account.add(Favorite(user_id=user, listing_id=lid, created_at=at, snapshot=json.dumps(snap)))
    account.commit()
    off = dict.fromkeys(SAID_ON, False)
    assert do(acts, "list_saved") == ({
        "recherches": [
            {"id": "s2", "nom": "Récente", "lien": "/annonces?city=Nancy", "alertes": SAID_ON,
             "veille_ia": True},
            {"id": "s1", "nom": "Vieille", "lien": "/annonces?city=Nancy", "alertes": off,
             "veille_ia": False}],
        "favoris": [{"id": "b", "title": None, "price": None, "city": None, "kind": None},
                    {"id": "a", "title": "A", "price": 1, "city": "Metz", "kind": "for_rent"}],
        "favoris_total": 2}, None)


def test_the_first_fifty_favourites_are_listed(acts, account):
    for i in range(51):
        account.add(Favorite(user_id="me", listing_id=str(i), created_at=i, snapshot=f'{{"id": "{i}"}}'))
    account.commit()
    answer, _ = do(acts, "list_saved")
    assert [f["id"] for f in answer["favoris"]] == [str(i) for i in range(50, 0, -1)]
    assert answer["favoris_total"] == 51


def test_what_another_page_changed_meanwhile_is_read_again(acts, account):
    """The turn keeps its session open: the person's clicks come from another one."""
    fav, row = Favorite(user_id="me", listing_id="a", snapshot='{"id": "a", "title": "Avant"}'), search(account)
    account.add(fav)
    account.commit()
    assert fav.snapshot and row.name == "Nancy"  # held by the session
    raw = account.connection()
    raw.exec_driver_sql("UPDATE favorites SET snapshot = '{\"id\": \"a\", \"title\": \"Après\"}'")
    raw.exec_driver_sql("UPDATE saved_searches SET name = 'Après'")
    answer, _ = do(acts, "list_saved")
    assert (answer["favoris"][0]["title"], answer["recherches"][0]["nom"]) == ("Après", "Après")
    raw.exec_driver_sql("UPDATE favorites SET snapshot = '{\"id\": \"a\", \"title\": \"Encore\"}'")
    raw.exec_driver_sql("UPDATE saved_searches SET name = 'Encore'")
    assert json.loads(saved.favorite(account, "me", "a").snapshot)["title"] == "Encore"
    assert saved.find_search(account, "me", "s1").name == "Encore"


AFTER = " (annulé ou confirmé depuis ? list_saved le dit)"


@pytest.mark.parametrize(("block", "line"), [
    ({"action": "add_favorite", "done": True, "listing": {"title": "T3"}},
     "- Action « T3 » : ajout aux favoris, fait"),
    ({"action": "remove_favorite", "listing": {"title": "T3"}},
     "- Action « T3 » : retrait des favoris, proposé, à confirmer par l'utilisateur"),
    ({"action": "save_search", "done": True, "search": {"name": "Nancy"}},
     "- Action « Nancy » : recherche enregistrée, fait"),
    ({"action": "set_alerts", "done": False, "search": {"name": "Nancy"}},
     "- Action « Nancy » : réglage des alertes, proposé, à confirmer par l'utilisateur"),
    ({}, "- Action «  » : action, proposé, à confirmer par l'utilisateur"),
])
def test_the_line_of_an_action_in_the_replayed_conversation(block, line):
    assert actions.recap_line(block) == line + AFTER


def test_the_cache_is_asked_for_one_ad_and_one_total(monkeypatch):
    monkeypatch.setattr(cache_search, "cards", lambda ids: [{"id": i} for i in ids if i == "flat"])
    monkeypatch.setattr(cache_search, "search", lambda cq: {"total": {"cq": 3.0}[cq]})
    assert (actions._card("flat"), actions._card("none")) == ({"id": "flat"}, None)
    assert repr(actions._count("cq")) == "3"
