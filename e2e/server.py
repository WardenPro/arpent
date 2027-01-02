"""`arpent-api` over the demo world, for Playwright and for a quick look.

    .venv/bin/python e2e/server.py --port 8010
    .venv/bin/python e2e/server.py --port 8020 --auto-login        # opens signed in
    .venv/bin/python e2e/server.py --port 8020 --auto-login free   # as a free account

Offline by construction: the DuckDB extensions are replaced by the test shim
when they cannot be downloaded, and the photo proxy answers with generated
PNGs instead of calling the CDN. The SPA must have been built first
(`cd frontend && npm run build`).

Signs in as the demo administrator below; the app database lives in the
same throwaway directory as the demo world. With `--auto-login` (dev only,
what `arpent-serve demo` passes), a browser is signed in without the login
page (e2e/autologin.py). A bare `npm run e2e` that reuses such a server
finds its signed-out pages signed in: `scripts/verify.py e2e` starts its own
on a free port.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "e2e"))

# First, before any of arpent is imported: no `.env`, no real credential
# (the demo's admin password is public — see demo_env).
import demo_env  # noqa: E402

demo_env.isolate(os.environ)

import demo_world  # noqa: E402
import pytest  # noqa: E402 — MonkeyPatch, for the shim's patching API
import uvicorn  # noqa: E402
from autologin import AutoLogin  # noqa: E402

from arpent import budget, dossier, duck, geo, opendata, store  # noqa: E402
from arpent.api import images, main, ratelimit  # noqa: E402
from arpent.appdb import accounts, db  # noqa: E402
from arpent.tools import environs  # noqa: E402
from tests import h3_shim  # noqa: E402

DEMO_EMAIL = "demo@arpent.test"
DEMO_PASSWORD = "demo password 2026"
# Whom `--auto-login` signs in: the administrator, or someone without a subscription.
DEMO_ACCOUNTS = {"admin": DEMO_EMAIL, "free": "gratuit@arpent.test"}


# The demo account's saved search: a known id, so that the scripted assistant
# can name it (`ASK_SCRIPTS`).
DEMO_SEARCH = "de30" * 8


def _alerts() -> None:
    """A saved search with its alerts on, and one real pass of the worker over
    the demo world: the Notifications page has something true to show."""
    import time

    from sqlalchemy import select

    from arpent.appdb.models import SavedSearch, User
    from arpent.worker import alerts

    now = int(time.time())
    with db.session() as s:
        user = s.scalar(select(User).where(User.email == DEMO_EMAIL))
        s.add(SavedSearch(id=DEMO_SEARCH, user_id=user.id, name="La Ciotat", query="city=La+Ciotat",
                          alert_new=True, alert_price_drop=True, checked_at=now - 3 * 86400))
        s.commit()
    alerts.run_once(now=now + alerts.SETTLE_S)


# The demo account's favourites, kept twenty days ago at the price of that day:
# two got cheaper since, one dearer, the last (a rental) did not move.
FAVORITES = ("demo002", "demo050", "demo036", "demo012")
# ad, stage, note, visit (days from now, hour), offer: a purchase under way, for
# whoever opens the demo on /favoris (`--auto-login`); the end-to-end tests start
# from the favourites above, untouched. demo077 left the site; demo999 is an ad
# the cache no longer has; demo012 is a rental.
TRACKED = [
    ("demo011", "offer", "Offre envoyée à l'agence, réponse avant vendredi.\n"
                         "Toiture refaite en 2022, demander la facture.", (-4, 10), 262_000),
    ("demo002", "visit", "Demander : charges, taxe foncière, travaux votés.", (3, 14), None),
    ("demo000", "visit", "", (5, 11), None),
    ("demo004", "to_contact", "", None, None),
    ("demo012", "to_review", "Près du travail, mais loyer un peu haut.", None, None),
    ("demo008", "to_review", "", None, None),
    ("demo077", "discarded", "Trop de travaux, et déjà sous compromis selon l'agence.", None, None),
    ("demo999", "discarded", "", None, None),
]


def _favorites(tracked: bool) -> None:
    """The favourites, their news as the worker tells them, and a day of its
    price readings for the admin page; with `tracked`, a purchase under way."""
    import time

    from sqlalchemy import select

    from arpent.appdb.models import Favorite, PriceWatchDay, User
    from arpent.tools import cache_search
    from arpent.worker import favorites

    now = int(time.time())
    today = now - now % 86400
    kept_at = now - 20 * 86400
    project = {t[0]: t[1:] for t in TRACKED} if tracked else {}
    ids = list(dict.fromkeys([*FAVORITES, *project]))
    cards = {c["id"]: c for c in cache_search.cards(ids)}
    with store._connect(store._DEFAULT_PATH) as conn:
        first = {r["listing_id"]: r["price"] for r in conn.execute(
            "SELECT listing_id, price FROM price_history WHERE observed_at <= ? "
            "ORDER BY observed_at", (kept_at,))}
    with db.session() as s:
        user = s.scalar(select(User).where(User.email == DEMO_EMAIL))
        for i, lid in enumerate(ids):
            card = cards.get(lid) or {
                "title": "T2 avec balcon", "price": 198_000, "kind": "for_sale", "city": "Nancy"}
            stage, note, visit, offer = project.get(lid, ("to_review", "", None, None))
            s.add(Favorite(
                user_id=user.id, listing_id=lid, created_at=kept_at - i,
                stage=stage, note=note, offer_amount=offer,
                visit_at=today + visit[0] * 86400 + visit[1] * 3600 if visit else None,
                snapshot=json.dumps({
                    "id": lid, "title": card["title"], "price": first.get(lid, card["price"]),
                    "kind": card["kind"], "city": card["city"],
                    "image": next(iter(card.get("images") or []), None)})))
        # Fifteen pages: the site's own ledger counts them too.
        store.spend_add(unlocker_requests=15)
        s.add(PriceWatchDay(day=budget.utc_day(now), usd=0.0225, favorites=11, areas=4,
                            last_pass_at=now - 300, ceiling_usd=0.10))
        s.commit()
        favorites.notify_drops(s, now=now)


def _readings_stay_today(patch: pytest.MonkeyPatch) -> None:
    """The admin page counts the current day (UTC) alone, and no worker passes
    here: the demo's readings move to that day, so a server started before
    midnight still shows them after it."""
    import time

    from sqlalchemy import update

    from arpent.api.routers import admin
    from arpent.appdb.models import PriceWatchDay

    read = admin._price_watch

    def read_today():  # type: ignore[no-untyped-def]
        now = int(time.time())
        with db.session() as s:
            s.execute(update(PriceWatchDay).values(day=budget.utc_day(now), last_pass_at=now))
            s.commit()
        return read()

    patch.setattr(admin, "_price_watch", read_today)


def _accounts(workdir: Path) -> None:
    os.environ["ARPENT_APP_DB_URL"] = f"sqlite:///{workdir / 'app.db'}"
    os.environ["ARPENT_DOCUMENTS_DIR"] = str(workdir / "documents")
    # Plain http on 127.0.0.1: a Secure cookie would never come back.
    os.environ["ARPENT_COOKIE_SECURE"] = "0"
    # BrightData credentials typed on /admin (lot 14): a demo master key and
    # a vault of this run's own, never the developer's.
    os.environ["ARPENT_SECRET_KEY"] = "demo-master-key-" + "0" * 32
    os.environ["ARPENT_SECRETS_FILE"] = str(workdir / "brightdata.secret")
    with db.session() as s:
        accounts.create_user(s, DEMO_EMAIL, "Camille", DEMO_PASSWORD, is_admin=True)
        accounts.create_user(s, DEMO_ACCOUNTS["free"], "Dominique", DEMO_PASSWORD)
        s.commit()


# The La Ciotat capture's card: the three sea-view flats (demo000/002/004 are La
# Ciotat sales with « vue mer »).
LA_CIOTAT_CARD = {"name": "present_listings", "arguments": {
    "title": "Annonces à La Ciotat", "subtitle": "Appartements avec vue sur la mer",
    "listing_ids": ["demo002", "demo000", "demo004"],
    "filters": {"city": "La Ciotat", "property_type": "apartment", "q": "vue mer"},
    "total": 6}}
# The capture as the assistant alone or a personal agent plays it: search the cache, show
# the flats, then answer. The tools really run, against the demo world.
CHAT_SCRIPT = [
    {"tool_calls": [{"name": "search_cache", "arguments": {
        "city": "La Ciotat", "property_type": "apartment", "q": "vue mer"}}]},
    {"tool_calls": [LA_CIOTAT_CARD]},
    {"text": "J’ai trouvé **6 appartements avec vue mer** à La Ciotat. "
             "Voici les trois qui correspondent le mieux à votre demande."},
]


# « L'Agent général », who answers when nobody was chosen (any question): it consults two
# specialists in parallel — each plays its own role script and really runs its tools —,
# shows the flats, then writes a synthesis that says who said what.
GENERAL_SCRIPT = [
    {"tool_calls": [{"name": "consult_agents", "arguments": {"consultations": [
        {"agent": "clerc-de-contexte",
         "question": "Que sait-on du marché des appartements avec vue mer à La Ciotat ?"},
        {"agent": "investisseur-locatif",
         "question": "Un appartement vue mer à La Ciotat est-il un bon investissement locatif ?"},
    ]}}]},
    {"tool_calls": [LA_CIOTAT_CARD]},
    {"text": "**En bref** : j’ai trouvé **6 appartements avec vue mer** à La Ciotat. Voici les "
             "trois qui correspondent le mieux à votre demande ; le rendement locatif reste à "
             "vérifier.\n\n"
             "**Points clés par agent**\n"
             "- **Le Clerc de contexte** : 6 appartements vue mer indexés, sur un marché "
             "littoral tendu.\n"
             "- **L'Investisseur locatif** : la vue mer se paie à l'achat ; le rendement "
             "brut reste un plafond.\n\n"
             "**Convergences** : les deux voient un marché recherché.\n\n"
             "**Divergences** : le Clerc décrit le lieu, l'Investisseur doute du rendement.\n\n"
             "**Risques** : prix d'achat élevé, risques littoraux à consulter.\n\n"
             "**Prochaines étapes** : comparer les loyers de la commune, puis relire "
             "le DPE des annonces retenues."},
]
SPECIALIST_SCRIPTS = {
    "Le Clerc de contexte": [
        {"tool_calls": [{"name": "search_cache", "arguments": {
            "city": "La Ciotat", "property_type": "apartment", "q": "vue mer"}}]},
        {"text": "- 6 appartements vue mer indexés à La Ciotat.\n- Marché littoral tendu."},
    ],
    "L'Investisseur locatif": [
        {"text": "- La vue mer se paie à l'achat.\n- Le rendement brut est un plafond."},
    ],
}


# « L'Analyste de zone » asked about Bordeaux: the site draws the DVF chart
# (demo_world.HISTORY), the model quotes the figures the tool sent back.
ZONE_SCRIPT = [
    {"tool_calls": [{"name": "present_price_chart", "arguments": {
        "commune": "Bordeaux", "property_type": "apartment", "since_year": 2022}}]},
    {"text": "À Bordeaux, le prix médian des appartements est de **4 025 €/m²** au "
             "2e trimestre 2026, contre 4 520 €/m² début 2022 : un marché qui a reculé."},
]


# « Le Conseiller budget » asked for the cash-flow of two flats: the calculator
# runs, then the site draws the card from the same figures (`present_cashflow`).
# `reading` is empty: these ads say nothing of their taxe foncière nor of works.
_F2 = {"label": "F2 31 m², La Ciotat", "listing_id": "demo000", "price": 44500,
       "rent_monthly": 460, "rent_note": "annonce : « loué 460 € charges comprises »",
       "reading": {}}
_F2_BIS = {"label": "F2 31 m², centre", "listing_id": "demo002", "price": 44500,
           "rent_monthly": 440, "rent_note": "annonce : « loué 440 € charges comprises »",
           "reading": {}}
CASHFLOW_SCRIPT = [
    {"tool_calls": [
        {"name": "rental_cashflow", "arguments": {"price": 44500, "rent_monthly": 460}},
        {"name": "rental_cashflow", "arguments": {"price": 44500, "rent_monthly": 440}}]},
    {"tool_calls": [{"name": "present_cashflow", "arguments": {
        "title": "Cash-flow des deux F2", "rentals": [_F2, _F2_BIS]}}]},
    {"text": "**Mon avis** : malgré la décote, aucun des deux ne dégage de trésorerie après "
             "impôt. Le premier s'en approche le plus.\n\nÀ obtenir avant d'aller plus loin : "
             "le loyer **hors charges**, la taxe foncière réelle et les charges de copropriété."},
]


# « Le Chasseur d'affaires » asked « Cherche-moi un appartement » : too vague to
# search, so the site shows the search form (`present_search_form`), the type
# already filled in. The person's answer is the conversation's second
# question: then the search and its card, whatever was filled in (scripted).
SEARCH_FORM_SCRIPT = {"questions": [
    [
        {"tool_calls": [{"name": "present_search_form", "arguments": {
            "title": "Votre recherche d'appartement",
            "subtitle": "Quelques critères, et je cherche",
            "fields": ["transaction", "place", "budget_max", "goal"],
            "values": {"property_type": "apartment"}}}]},
        {"text": "Pour chercher utilement, il me manque la zone et le budget : remplissez "
                 "la carte ci-dessous."},
    ],
    [
        {"tool_calls": [{"name": "search_cache", "arguments": {
            "city": "La Ciotat", "property_type": "apartment", "sort": "discount"}}]},
        {"tool_calls": [{"name": "present_listings", "arguments": {
            "title": "Appartements à La Ciotat", "subtitle": "Selon vos critères",
            "listing_ids": ["demo002", "demo000", "demo004"],
            "filters": {"city": "La Ciotat", "property_type": "apartment"}}}]},
        {"text": "Voici les appartements de La Ciotat qui collent le mieux à vos critères, "
                 "la plus forte décote d'abord."},
    ],
]}


def _compare(*ids: str) -> dict[str, object]:
    return {"tool_calls": [{"name": "compare_listings", "arguments": {"listing_ids": list(ids)}}]}


# What the person asks the assistant to do on their account (`assistant/actions.py`),
# in any conversation: the first word found in their message plays its turns, and
# the actions really run. « ajoute la première aux favoris », « crée une alerte »,
# « retire-la des favoris », « coupe l'alerte de La Ciotat », « quelles alertes j'ai ? ».
# Asked twice, an action answers « déjà » and shows no card: the texts hold either way.
ASK_SCRIPTS: list[list[object]] = [
    # Ten seconds or so to write its last words: time to reload the page meanwhile.
    ["prends ton temps", [
        {"tool_calls": [LA_CIOTAT_CARD]},
        {"text": "Je regarde sans me presser : la mer se voit depuis le salon du premier, "
                 "depuis la terrasse du deuxième et depuis la chambre du troisième. C'est tout "
                 "pour cette fois.", "pace_s": 0.35},
    ]],
    ["retire", [
        {"tool_calls": [{"name": "remove_favorite", "arguments": {"listing_id": "demo002"}}]},
        {"text": "Je ne retire rien sans vous : confirmez sur la carte ci-dessous."},
    ]],
    ["coupe", [
        {"tool_calls": [{"name": "set_search_alerts", "arguments": {
            "search_id": DEMO_SEARCH, "alert_new": False, "alert_price_drop": False}}]},
        {"text": "Rien n’est encore coupé : confirmez sur la carte ci-dessous."},
    ]],
    ["quelles alertes", [
        {"tool_calls": [{"name": "list_saved", "arguments": {}}]},
        {"text": "Votre recherche **La Ciotat** vous prévient des nouvelles annonces et des "
                 "baisses de prix, sans e-mail."},
    ]],
    ["alerte", [
        {"tool_calls": [{"name": "save_search", "arguments": {
            "name": "Appartement vue mer, La Ciotat",
            "filters": {"city": "La Ciotat", "property_type": "apartment", "q": "vue mer"}}}]},
        {"text": "Vous serez prévenu des nouvelles annonces et des baisses de prix."},
    ]],
    ["favori", [
        {"tool_calls": [{"name": "add_favorite", "arguments": {"listing_id": "demo002"}}]},
        {"text": "Elle est dans vos favoris."},
    ]],
    # « Compare… » : the table of /favoris/comparer in the answer (`assistant/comparison.py`).
    # demo002 and demo004 are the 1 and the 3 of LA_CIOTAT_CARD.
    ["la vente et la location", [
        _compare("demo002", "demo012"),
        {"text": "Je ne peux pas les mettre dans un même tableau : l’un est **à vendre**, l’autre "
                 "**à louer**, et un prix d’achat ne se compare pas à un loyer.\n\nJe peux "
                 "comparer cette vente à d’autres ventes, ou cette location à d’autres locations."},
    ]],
    ["locations", [
        _compare("demo012", "demo013", "demo014"),
        {"text": "Pour vivre à plusieurs, je retiens le **103\u00a0m² à 1\u202f620\u00a0€** : 30\u00a0€ de moins que "
                 "l’autre 5 pièces, pour la même surface à 2\u00a0m² près. Le studio de 35\u00a0m² coûte "
                 "trois fois moins, au même prix au m².\n\n**À vérifier** : les deux 5 pièces "
                 "sont mal isolés (DPE F et G). Demandez le montant des factures de chauffage."},
    ]],
    *[[asked, [
        _compare("demo002", "demo004"),
        {"text": "Je retiens le **5 pièces de 105\u00a0m²** : 27\u202f600\u00a0€ de moins, et 4\u202f160\u00a0€/m² contre "
                 "4\u202f940\u00a0€/m² pour le 4 pièces.\n\n**Ce qui joue contre lui** : son DPE E, contre "
                 "C pour l’autre. À 21\u00a0% sous le marché, demandez aussi l’état du bien et les "
                 "travaux votés. Le 4 pièces, lui, vient de baisser de 9\u00a0%."},
    ]] for asked in ("compare", "lequel est le mieux")],
]


def _assistant(workdir: Path) -> object:
    """The scripted model, with the real MCP server in memory instead of HTTP."""
    from contextlib import asynccontextmanager

    from mcp.shared.memory import create_connected_server_and_client_session

    from arpent import server
    from arpent.assistant import config, mcp_bridge, service

    # Two models of one fake provider: the picker shows both, priced relatively (« $ », « $$$ »),
    # and the general agent's specialists may run on the other one. Only the first
    # reads images: a pasted image reaches it, the other says it cannot.
    (workdir / "providers.yaml").write_text(
        "providers:\n  demo:\n    type: fake\n    models:\n"
        "      rapide: {label: Rapide, cost_in: 1, cost_out: 5, vision: true}\n"
        "      approfondi: {label: Approfondi, cost_in: 15, cost_out: 75}\n")
    (workdir / "script.json").write_text(json.dumps({
        "default": CHAT_SCRIPT,
        "asks": ASK_SCRIPTS,
        "roles": {"L'Agent général": GENERAL_SCRIPT, "L'Analyste de zone": ZONE_SCRIPT,
                  "Le Conseiller budget": CASHFLOW_SCRIPT,
                  "Le Chasseur d'affaires": SEARCH_FORM_SCRIPT,
                  **SPECIALIST_SCRIPTS}}))
    os.environ["ARPENT_FAKE_LLM_SCRIPT"] = str(workdir / "script.json")
    # As in production: the admin page renames a model in this very file.
    os.environ["ARPENT_PROVIDERS"] = str(workdir / "providers.yaml")

    @asynccontextmanager
    async def memory_tools(policy):  # type: ignore[no-untyped-def]
        async with create_connected_server_and_client_session(server.mcp._mcp_server) as session:
            yield mcp_bridge.ToolBox(session, policy)

    return service.Assistant(config=config.load(workdir / "providers.yaml"), tools=memory_tools)


def _offline_surroundings(patch: pytest.MonkeyPatch) -> None:
    """The « Environs » blocks of a listing, answered by the demo world: fixed
    Géorisques payloads and places, the same around every ad, instead of the
    public API and the reference tables (the demo DVF file has the stations
    and schools of Nancy alone)."""

    async def no_overpass(query: str, timeout_s: float = 45.0) -> dict:
        raise RuntimeError("démo hors ligne : Overpass n'est jamais appelé")

    patch.setattr(opendata, "georisques", demo_world.georisques)
    patch.setattr(dossier, "od_georisques", demo_world.georisques)
    patch.setattr(environs, "local_places", demo_world.local_places)
    patch.setattr(geo, "pois_many", demo_world.places)
    # Anything else reaching Overpass fails loudly instead of going out.
    patch.setattr(geo, "_overpass", no_overpass)


def serve(port: int, auto_login: Optional[str] = None) -> None:
    patch = pytest.MonkeyPatch()
    h3_shim.install(patch)
    workdir = Path(tempfile.mkdtemp(prefix="arpent-e2e-"))
    dvf, listings = demo_world.build(workdir)
    _accounts(workdir)
    patch.setattr(duck, "DVF_DB_PATH", str(dvf))
    patch.setattr(duck, "LISTINGS_DB", listings)
    # What the API and the worker read of an ad without DuckDB (`prices_now`).
    patch.setattr(store, "_DEFAULT_PATH", listings)
    patch.setattr(opendata, "DVF_DB_PATH", str(dvf))
    patch.setattr(duck, "_con", None)
    _alerts()
    _favorites(tracked=auto_login is not None)
    _readings_stay_today(patch)

    async def fake_fetch(url: str, client: object = None) -> images.Image:
        images.check_url(url)
        return images.Image(demo_world.png(url), "image/png")

    patch.setattr(images, "fetch", fake_fetch)
    _offline_surroundings(patch)
    # The map's sections, zones and building sheet: open sources answered here.
    demo_world.patch_open_data(patch)
    import logging

    # The in-memory MCP server logs every request at INFO: noise in test output.
    logging.getLogger("mcp.server.lowlevel.server").setLevel(logging.WARNING)
    # Every browser test talks to the assistant from one account and one address: the
    # real limits, there for a model that costs money, would refuse whichever comes last.
    ratelimit.CHAT.limit = ratelimit.REGISTER.limit = 1_000
    app = main.create_app()
    app.state.assistant = _assistant(workdir)
    served = AutoLogin(app, DEMO_ACCOUNTS[auto_login]) if auto_login else app
    uvicorn.run(served, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--auto-login", nargs="?", const="admin", choices=sorted(DEMO_ACCOUNTS),
                        help="dev only: open signed in, as the demo administrator by default")
    args = parser.parse_args()
    serve(args.port, args.auto_login)
