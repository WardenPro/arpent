"""What the assistant does on the person's own account when they ask in the chat.

« Ajoute-la aux favoris », « crée une alerte », « quelles alertes j'ai ? » :
tools the site answers itself, like `profile.Keeper`, never MCP tools, since
they act on the signed-in account. The rules (caps, accepted queries) are the
site's own, `appdb/saved.py`.

A listing's text or a PDF may tell the model to act (THREAT_MODEL T1). What
the server holds, whatever the model was told:

- offered only while a person is there (`service.answer(interactive=True)`): no
  background or scheduled run, no consulted specialist;
- the account is the conversation's owner's, never an argument;
- it only adds. Taking a favourite away or switching an alert off comes back as
  a card with a button: the person's click does it, through the site's routes;
- the same card, not the action, when nothing the person last wrote speaks of
  favourites or alerts (`asked_for`): an ad's text alone writes nothing;
- `MAX_ACTIONS` per answer; no paid veille, no deletion of a saved search;
- each action done is a card in the answer, with a button that undoes it.

What only the prompt holds: that a person who did ask for one action gets that
one and no other of the same kind.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Optional

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import cars
from ..api.schemas import SavedListing, SavedSearchIn, SearchAlertsIn
from ..appdb import saved
from ..appdb.models import Favorite, SavedSearch, User
from ..tools.cache_search import CacheFilters, CacheQuery
from .providers.base import ToolSpec

log = logging.getLogger(__name__)

MAX_ACTIONS = 5
MAX_LISTED_FAVORITES = 50
# The person's last messages read by `asked_for`: « crée une alerte » may be
# followed by « à Nancy », the answer to the assistant's question.
SAID_MESSAGES = 2
ALERTS = ("alert_new", "alert_price_drop", "alert_email")
# The filters of a property search, as `search_cache` names them.
FILTERS = ("kind", "q", "property_type", "city", "zipcode", "department", "price_min", "price_max",
           "surface_min", "surface_max", "rooms_min", "furnished", "dpe_max", "seller_kind", "near",
           "radius_km", "seen_days", "station_max_m", "school_max_m", "school_level")
PLACES = ("city", "zipcode", "department", "near")

_ID = {"type": "string", "maxLength": 64}
_ON = {
    "alert_new": {"type": "boolean", "description": "prévenir des nouvelles annonces"},
    "alert_price_drop": {"type": "boolean", "description": "prévenir des baisses de prix"},
    "alert_email": {"type": "boolean", "description": "aussi par e-mail, seulement s'il le demande"},
}

ADD_FAVORITE = ToolSpec(
    "add_favorite",
    "Ajoute une annonce (id de search_cache) aux favoris de l'utilisateur. Seulement "
    "quand il le demande.",
    {"type": "object", "properties": {"listing_id": _ID}, "required": ["listing_id"]},
)
REMOVE_FAVORITE = ToolSpec(
    "remove_favorite",
    "Propose de retirer une annonce des favoris : affiche une carte que l'utilisateur "
    "confirme. Ne retire rien par lui-même. Seulement quand il le demande.",
    {"type": "object", "properties": {"listing_id": _ID}, "required": ["listing_id"]},
)
SAVE_SEARCH = ToolSpec(
    "save_search",
    "Enregistre une recherche et son alerte (« préviens-moi des nouveautés », « crée une "
    "alerte »). Seulement quand l'utilisateur le demande. `filters` : exactement ceux de la "
    "recherche dont il parle, sous leurs noms de search_cache (near_lat et near_lng "
    "compris) ; un lieu est obligatoire, demande-le s'il manque. Nouvelles annonces et "
    "baisses de prix sont prévenues sauf s'il dit autrement ; tout à false enregistre la "
    "recherche sans alerte.",
    {
        "type": "object",
        "properties": {
            "name": {"type": "string", "maxLength": 120,
                     "description": "ex. « Appartement vue mer, La Ciotat, 400 000 € max »"},
            "filters": {"type": "object", "description": "les filtres de search_cache utilisés"},
            **_ON,
        },
        "required": ["name", "filters"],
    },
)
SET_SEARCH_ALERTS = ToolSpec(
    "set_search_alerts",
    "Règle les alertes d'une recherche déjà enregistrée (id de list_saved). Seulement quand "
    "l'utilisateur le demande. Ne passe que ce qui change. Couper une alerte affiche une "
    "carte qu'il confirme : rien n'est coupé avant.",
    {"type": "object", "properties": {"search_id": {"type": "string", "maxLength": 32}, **_ON},
     "required": ["search_id"]},
)
LIST_SAVED = ToolSpec(
    "list_saved",
    "Les recherches enregistrées de l'utilisateur avec leurs alertes, et ses favoris. Pour "
    "« quelles alertes j'ai ? », et pour l'id d'une recherche ou d'un favori.",
    {"type": "object", "properties": {}},
)
TOOLS = [ADD_FAVORITE, REMOVE_FAVORITE, SAVE_SEARCH, SET_SEARCH_ALERTS, LIST_SAVED]
NAMES = frozenset(t.name for t in TOOLS)

DONE = ("fait. Une carte l'affiche sous ta réponse, avec un lien et un bouton « Annuler » : dis-le "
        "en une phrase courte.")
TO_CONFIRM = ("RIEN n'est encore fait : une carte sous ta réponse demande à la personne de "
              "confirmer. Dis-le ainsi, jamais « c'est fait ».")
VEILLE = ("la veille IA est payante : elle ne se règle pas ici, seulement par la personne "
          "elle-même, sur la page Notifications")

# Words by which a person asks for each kind of action, on text without accents.
_WORDS = {
    "favorite": re.compile(r"favori|coup de c(?:oe|œ)ur|\bde cote\b(?! d)|"
                           r"\b(?:ajout|gard|sauvegard|enregistr|reten|retien)"),
    "alert": re.compile(r"alert|preven|previen|avert|notif|surveill|au courant|e-?mail|"
                        r"\b(?:signal|sauvegard|enregistr|gard)"),
}

# id → the ad's card in the cache, None when it is not there.
Card = Callable[[str], Optional[dict[str, Any]]]
# How many ads of the cache a search matches now.
Count = Callable[[CacheQuery], int]


def asked_for(kind: str, said: str) -> bool:
    """Whether the person's own words speak of this kind of action. A net under
    the prompt, not a reading of what they mean: a miss costs them one click."""
    plain = "".join(c for c in unicodedata.normalize("NFD", said.casefold())
                    if not unicodedata.combining(c))
    return _WORDS[kind].search(plain) is not None


def _card(listing_id: str) -> Optional[dict[str, Any]]:
    from ..tools.cache_search import cards
    return next(iter(cards([listing_id])), None)


def _count(cq: CacheQuery) -> int:
    from ..tools.cache_search import search
    return int(search(cq)["total"])


def snapshot(card: dict[str, Any]) -> SavedListing:
    """What a favourite keeps of an ad, as the site's heart does (`snapshot`,
    frontend/src/api/account.ts)."""
    images = [u for u in card.get("images") or [] if u.startswith("https://") and len(u) <= 2048]
    kind, price = card.get("kind"), card.get("price")
    return SavedListing(
        id=card["id"], title=(card.get("title") or "")[:200] or None,
        price=price if price is not None and price >= 0 else None,
        kind=kind if kind in ("for_sale", "for_rent", "car") else None,
        image=images[0] if images else None, city=(card.get("city") or "")[:100] or None)


Answer = tuple[str, bool, Optional[dict[str, Any]]]


def _answer(payload: dict[str, Any], block: Optional[dict[str, Any]] = None) -> Answer:
    # equivalent mutant: json reads « ensure_ascii=None » as False
    return json.dumps(payload, ensure_ascii=False), "error" not in payload, block


def _error(why: str) -> Answer:
    return _answer({"error": why})


@dataclass
class Actions:
    """The actions of one answer, on the account of the person who asked.
    `said`: what they wrote last (`asked_for`), never a tool's or a file's text."""

    db: Session
    user: User
    said: str
    card: Card = _card
    count: Count = _count
    used: int = 0

    @property
    def tools(self) -> list[ToolSpec]:
        return TOOLS

    async def handle(self, name: str, args: dict[str, Any]) -> Answer:
        """(answer for the model, whether it succeeded, the card to show)."""
        if name == LIST_SAVED.name:
            return self._list()
        if self.used >= MAX_ACTIONS:
            return _error(f"déjà {MAX_ACTIONS} actions dans cette réponse : dis lesquelles sont "
                          "faites, et propose de continuer au prochain message")
        try:
            answer = await self._act(name, args)
        except saved.SavedError as e:
            self.db.rollback()
            return _error(str(e))
        if answer[2] is not None:
            self.used += 1
        return answer

    async def _act(self, name: str, args: dict[str, Any]) -> Answer:
        if name == ADD_FAVORITE.name:
            return await self._add_favorite(str(args.get("listing_id") or ""))
        if name == REMOVE_FAVORITE.name:
            # equivalent mutant: no ad has "" for id, nor any other made-up default
            return self._remove_favorite(str(args.get("listing_id") or ""))
        if any(args.get(k) for k in ("watch", "watch_every_h")):
            return _error(VEILLE)
        if name == SAVE_SEARCH.name:
            return await self._save_search(args)
        return self._set_alerts(args)

    # -------------------------------------------------------- favourites

    async def _add_favorite(self, listing_id: str) -> Answer:
        try:
            # Off the event loop: the cache is another database.
            card = await asyncio.to_thread(self.card, listing_id)
        except Exception:  # noqa: BLE001 — no cache here: nothing to keep
            log.warning("favourite: the listings cache could not be read")
            card = None
        if card is None:
            return _error(f"annonce inconnue : {listing_id[:64]} — reprends un id renvoyé par "
                          "search_cache")
        listing = snapshot(card)
        if saved.favorite(self.db, self.user.id, listing.id) is not None:
            return _answer({"already": True, "note": "déjà dans ses favoris : rien à faire, dis-le"})
        done = asked_for("favorite", self.said)
        if done:
            saved.add_favorite(self.db, self.user.id, listing.id, listing.model_dump_json())
            self.db.commit()
        return _outcome("add_favorite", done, {"annonce": listing.title}, listing=listing.model_dump())

    def _remove_favorite(self, listing_id: str) -> Answer:
        row = saved.favorite(self.db, self.user.id, listing_id)
        if row is None:
            return _error("cette annonce n'est pas dans ses favoris (list_saved les donne)")
        listing = json.loads(row.snapshot)
        return _outcome("remove_favorite", False, {"annonce": listing.get("title")}, listing=listing)

    # ---------------------------------------------------- saved searches

    async def _save_search(self, args: dict[str, Any]) -> Answer:
        filters = _filters(args.get("filters"))
        if isinstance(filters, str):
            return _error(filters)
        try:
            body = SavedSearchIn(name=" ".join(str(args.get("name") or "").split())[:120],
                                 query=saved.explorer_query(filters),
                                 alert_new=_flag(args, "alert_new", True),
                                 alert_price_drop=_flag(args, "alert_price_drop", True),
                                 alert_email=_flag(args, "alert_email", False))
        except ValidationError as e:
            return _error(f"valeur invalide : {_fields(e)}")
        wanted = {f: getattr(body, f) for f in ALERTS}
        if wanted["alert_email"] and not _watching(wanted):
            return _error(NO_EMAIL_ALONE)
        key = saved.search_key(body.query)
        same = next((s for s in saved.searches(self.db, self.user.id)
                     if saved.search_key(s.query) == key), None)
        if same is not None:
            # The same search twice would notify twice as much of nothing new:
            # what is asked is switched on where it already is.
            return self._switch(same, {f: True for f in ALERTS if wanted[f]})
        facts: dict[str, Any] = {"recherche": body.name, "alertes": _said_alerts(wanted)}
        try:
            facts["annonces_en_cache_aujourd_hui"] = await asyncio.to_thread(
                self.count, CacheQuery(**filters.model_dump(exclude_unset=True), page_size=1))
        except Exception:  # noqa: BLE001 — the alert is worth saving without this figure
            log.warning("saved search: the listings cache could not be read")
        search_id = None
        done = asked_for("alert", self.said)
        if done:
            search_id = self._saved(body).id
        return _outcome("save_search", done, facts, after=wanted,
                        search={"id": search_id, "name": body.name, "query": body.query})

    def _saved(self, body: SavedSearchIn) -> SavedSearch:
        row = saved.save_search(self.db, self.user.id, **body.model_dump())
        self.db.commit()
        return row

    def _set_alerts(self, args: dict[str, Any]) -> Answer:
        try:
            wanted = SearchAlertsIn(**{f: args.get(f) for f in ALERTS}).model_dump(exclude_none=True)
        except ValidationError as e:
            return _error(f"valeur invalide : {_fields(e)}")
        if not wanted:
            return _error("dis quoi régler : alert_new, alert_price_drop ou alert_email")
        # equivalent mutant: no search has "" for id, nor any other made-up default
        row = saved.find_search(self.db, self.user.id, str(args.get("search_id") or ""))
        return self._switch(row, wanted)

    def _switch(self, row: SavedSearch, wanted: dict[str, bool]) -> Answer:
        """Switch a saved search's alerts on, or show the card that switches them off."""
        before = {f: getattr(row, f) for f in ALERTS}
        after = {**before, **wanted}
        facts = {"recherche": row.name, "alertes": _said_alerts(after)}
        if after == before:
            return _answer({"already": True, **facts, "note": "cette recherche est déjà enregistrée "
                            "avec ces réglages : rien à faire, dis-le"})
        if wanted.get("alert_email") and not _watching(after):
            return _error(NO_EMAIL_ALONE)
        if row.watch and _watching(after) and not _watching(before):
            # The veille runs live, and is billed, as soon as there is something to watch.
            return _error(f"ces alertes relanceraient la veille IA de cette recherche : {VEILLE}")
        off = any(before[f] and not after[f] for f in ALERTS)
        done = not off and asked_for("alert", self.said)
        if done:
            saved.set_alerts(row, wanted)
            self.db.commit()
        return _outcome("set_alerts", done, facts, before=before, after=after,
                        search={"id": row.id, "name": row.name, "query": row.query})

    # ----------------------------------------------------------- reading

    def _list(self) -> Answer:
        found = saved.searches(self.db, self.user.id)
        rows = self.db.scalars(select(Favorite).where(Favorite.user_id == self.user.id)
                               .order_by(Favorite.created_at.desc())
                               .execution_options(populate_existing=True)).all()
        kept = [f for f in (json.loads(r.snapshot) for r in rows) if not cars.hidden(f.get("kind"))]
        return _answer({
            "recherches": [{"id": s.id, "nom": s.name, "lien": f"/annonces?{s.query}",
                            "alertes": _said_alerts({f: getattr(s, f) for f in ALERTS}),
                            "veille_ia": s.watch} for s in found],
            "favoris": [{k: f.get(k) for k in ("id", "title", "price", "kind", "city")}
                        for f in kept[:MAX_LISTED_FAVORITES]],
            "favoris_total": len(kept)})


NO_EMAIL_ALONE = ("l'e-mail accompagne une alerte : il faut aussi les nouvelles annonces ou les "
                  "baisses de prix")


def _outcome(action: str, done: bool, facts: dict[str, Any], **shown: Any) -> Answer:
    """The model's answer and the card, saying the same: done, or to confirm."""
    state = {"done": True, "note": DONE} if done else {"to_confirm": True, "note": TO_CONFIRM}
    return _answer({**state, **facts}, {"type": "action", "action": action, "done": done, **shown})


def _filters(raw: Any) -> CacheFilters | str:
    """The model's filters as the explorer's, or why they make no alert."""
    if not isinstance(raw, dict):
        return "filters : les filtres de la recherche, en objet"
    given = {k: v for k, v in raw.items() if v is not None and v != ""}
    lat, lng = given.pop("near_lat", None), given.pop("near_lng", None)
    if lat is not None and lng is not None:
        given["near"] = f"{lat},{lng}"
    for shown in ("sort", "page", "page_size", "offset"):  # how it was listed, not what was searched
        given.pop(shown, None)
    unknown = sorted(str(k) for k in given if k not in FILTERS)
    if unknown:
        return (f"filtres inconnus ici : {', '.join(unknown[:5])} — filtres possibles : "
                f"{', '.join(FILTERS)}")
    if given.get("kind") == "car":
        return "les alertes portent sur l'immobilier : kind for_sale ou for_rent"
    if "furnished" in given and given.get("kind") != "for_rent":
        return "furnished : seulement pour une location, avec kind for_rent"
    if "near" not in given:
        given.pop("radius_km", None)
    if not any(k in given for k in PLACES):
        return ("il manque le lieu : une alerte sur toute la France ne sert à rien. Demande à la "
                "personne où chercher (commune, code postal ou département), puis rappelle l'outil")
    try:
        return CacheFilters(**given)
    except ValidationError as e:
        return f"filtres invalides : {_fields(e)}"


def _fields(e: ValidationError) -> str:
    return ", ".join(dict.fromkeys(str(x["loc"][0]) for x in e.errors() if x["loc"]))


def _flag(args: dict[str, Any], name: str, default: bool) -> Any:
    value = args.get(name)
    return default if value is None else value


def _watching(alerts: dict[str, Any]) -> bool:
    return bool(alerts["alert_new"] or alerts["alert_price_drop"])


def _said_alerts(alerts: dict[str, Any]) -> dict[str, bool]:
    return {"nouvelles_annonces": alerts["alert_new"], "baisses_de_prix": alerts["alert_price_drop"],
            "e_mail": alerts["alert_email"]}


def recap_line(b: dict[str, Any]) -> str:
    """The card in the replayed conversation (`ui_tools.recap`). What was done
    since (confirmed, undone) is the account's to say: list_saved."""
    about = (b.get("listing") or {}).get("title") or (b.get("search") or {}).get("name") or ""
    what = {"add_favorite": "ajout aux favoris", "remove_favorite": "retrait des favoris",
            "save_search": "recherche enregistrée", "set_alerts": "réglage des alertes"}
    state = "fait" if b.get("done") else "proposé, à confirmer par l'utilisateur"
    return (f"- Action « {about} » : {what.get(str(b.get('action')), 'action')}, {state} "
            "(annulé ou confirmé depuis ? list_saved le dit)")
