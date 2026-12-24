"""Veille IA on saved searches: the search run live, then only the best few notified.

A saved search with `watch` on is, every `watch_every_h` hours:

1. **run live** on leboncoin through the MCP server's `search` (BrightData,
   paid). The server writes every ad it gets into listings.db, so a new ad
   gets its `first_seen_at` and a new price its `price_history` row, exactly
   as when the indexer finds them. Paid search keeps the site's rule
   (`service.paid_allowed`): an admin's search, once a paid backend is set up.
   Anyone else's veille reads the index only, which `prices.py` keeps fresh for
   them about once a day. The daily BrightData ceiling (`budget`) holds whoever
   asks.
2. **read** the new ads and price drops since the last run with the alerts'
   own queries (`alerts.events_for`), so the veille matches what the saved
   search shows, filters included.
3. **rank** them on plain figures: the discount against the local market
   (`ranking`, DVF for a home), then, for a shortlist, the commune's gross
   rental yield and the Géorisques families present around the ad.
4. **pick** at most `PICKS` with the model, which writes one line per pick on
   why. It chooses only among the shortlist and words only the figures it is
   given. No model, the month's quota used up, or an answer that is not the
   JSON asked: the top ones by points, with a line made from the figures.
5. **notify** one `ai_pick` per pick, which the e-mail digest sends like any
   other alert.

Unlike the plain alerts, the read window ends now, not `SETTLE_S` ago: the
live run has just written its rows. To still catch an indexer row committed
late, the window starts `SETTLE_S` before the last one, and an event already
picked, or a price drop the person already heard of, is never picked again.
"""
from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Optional

from pydantic import ValidationError
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .. import brd_secrets, cars, dossier, yields
from ..appdb import db as appdb, quota
from ..appdb.models import Notification, SavedSearch, Usage, User
from ..assistant import mcp_bridge
from ..assistant.providers.base import Message, TextDelta, Usage as UsageEvent
from ..assistant.service import Assistant, billed
from ..filters import SearchFilters
from ..tools import cache_search
from ..tools.cache_search import DPE_LETTERS, CacheQuery
from . import alerts

log = logging.getLogger(__name__)

PICKS = 3
SHORTLIST = 6  # ranked on every figure, and shown to the model
SEARCHES_PER_PASS = 10  # live runs per worker pass: the rest waits for the next one
LIVE_LIMIT = 35  # ads asked of one live run: one leboncoin page
RISK_RADIUS_M = 500
WHY_CHARS = 280
MAX_OUTPUT_TOKENS = 700

# Géorisques families that change a decision, and how a notification names them.
# Seismic and radon zones are left out: every address has one.
RISKS = {"azi": "zone inondable", "icpe": "site industriel classé proche",
         "rga": "argiles (retrait-gonflement)"}


@dataclass
class Candidate:
    event: alerts.Event
    card: dict[str, Any]
    decote_pct: Optional[float] = None
    yield_pct: Optional[float] = None
    furnished: Optional[bool] = None  # the rentals `yield_pct` rests on; None, all of them
    risks: list[str] = field(default_factory=list)

    @property
    def points(self) -> float:
        """Higher is better: the discount first, then the yield, minus the risks."""
        p = 0.0
        if self.decote_pct is not None:
            p += max(-30.0, min(40.0, self.decote_pct))
        if self.event.kind == "price_drop":
            p += 3.0
        if self.yield_pct is not None:
            p += (self.yield_pct - 5.0) * 2.0
        return p - 4.0 * len(self.risks)


@dataclass(frozen=True)
class Pick:
    candidate: Candidate
    why: str


@dataclass
class WatchPass:
    searches: int = 0
    live: int = 0
    picked: int = 0
    failed: list[str] = field(default_factory=list)


# ------------------------------------------------------------- live run

# Share of its rhythm a veille accepts as fresh. `search` answers from the store
# an area read inside the freshness window (freshness.py), 5 days by default —
# far too stale for a veille that runs every few hours, which would then never
# see a new ad. Its window is its own rhythm instead, a little shorter so that
# its own previous run, one rhythm ago, does not count: a search of the same
# area by someone else in between still spares it a paid request.
FRESH_SHARE = 0.9


def live_arguments(cq: CacheQuery, every_h: Optional[float] = None) -> dict[str, Any]:
    """The saved explorer filters as `search` arguments for leboncoin;
    `every_h`, the veille's rhythm, bounds how old a reused search may be."""
    f: dict[str, Any] = {"kind": cq.kind}
    for key in ("property_type", "city", "zipcode", "department", "price_min", "price_max",
                "surface_min", "surface_max", "rooms_min", "seller_kind", "brand", "model",
                "year_min", "year_max", "mileage_max", "fuel", "gearbox", "furnished"):
        if (value := getattr(cq, key)) is not None:
            f[key] = value
    if cq.department:
        f["department"] = cq.department.upper()
    if cq.dpe_max:
        # equivalent mutant: each DPE letter occurs once, so index and rindex agree
        f["dpe"] = list(DPE_LETTERS[: DPE_LETTERS.index(cq.dpe_max) + 1])
    if point := cq.near_point():
        f["near"] = {"lat": point[0], "lng": point[1], "radius_m": int(cq.radius_km * 1000)}
    try:
        SearchFilters.model_validate(f)
    except ValidationError:  # pragma: no cover — CacheQuery is the stricter of the two
        f = {"kind": cq.kind}
    args: dict[str, Any] = {"site": "leboncoin", "filters": f, "limit": LIVE_LIMIT}
    if cq.q:
        args["query"] = " ".join(t.strip() for t in cq.q.split(",") if t.strip())
    if every_h is not None:
        args["max_age_days"] = round(every_h * FRESH_SHARE / 24, 4)
    return args


def may_search_live(user: Optional[User]) -> bool:
    """The rule of the chat (`service.paid_allowed`): an admin, a paid backend."""
    return bool(user and user.is_admin and not user.disabled and brd_secrets.search_ready())


async def run_live(assistant: Assistant, cq: CacheQuery,
                   every_h: Optional[float] = None) -> Optional[str]:
    """Run the search on leboncoin; None when it went through, else why not.
    A search of the same area younger than the veille's rhythm stands in for
    it (`live_arguments`): its ads are already in listings.db."""
    policy = mcp_bridge.ToolPolicy(allow_paid=True, allowlist=frozenset({"search"}))
    async with assistant.tools(policy) as box:
        if box is None:
            return "serveur MCP injoignable"
        text, is_error = await box.call("search", live_arguments(cq, every_h))
    return text[:200] if is_error else None


# ------------------------------------------------------------- ranking

def listing_cards(ids: list[str]) -> dict[str, dict[str, Any]]:
    """The explorer's card of each listing (price, surface, place, market)."""
    out: dict[str, dict[str, Any]] = {}
    for start in range(0, len(ids), cache_search.MAX_CARDS):
        for card in cache_search.cards(ids[start: start + cache_search.MAX_CARDS]):
            out[card["id"]] = card
    return out


def commune_yield(insee: Optional[str], property_type: Optional[str],
                  furnished: Optional[bool] = None) -> Optional[float]:
    """The commune's gross yield, on the side of the rentals the veille asks for."""
    if not insee or property_type not in ("apartment", "house"):
        return None
    found = yields.commune_yield(insee=insee, property_type=property_type, furnished=furnished)
    value = found.get("gross_yield_pct")
    return float(value) if value is not None else None


async def risks_near(card: dict[str, Any]) -> list[str]:
    if card.get("lat") is None or card.get("lng") is None:
        return []
    found = await dossier.risks(card.get("insee_code"), float(card["lat"]), float(card["lng"]),
                                RISK_RADIUS_M)
    return [label for kind, label in RISKS.items() if _is_a_risk(kind, found.get(kind) or {})]


# Géorisques' clay exposure codes: 0 none, 1 low, 2 medium, 3 strong.
RGA_RISK_FROM = 2


def _is_a_risk(kind: str, summary: dict[str, Any]) -> bool:
    """Whether a family's dossier summary is worth a penalty.

    `/rga` answers for every point in France, exposure « none » included: its
    one record is a risk only from a medium exposure on.
    """
    if not summary.get("n"):
        return False
    if kind != "rga":
        return True
    code = str((summary.get("first") or {}).get("codeExposition") or "").strip()
    return code.isdigit() and int(code) >= RGA_RISK_FROM


async def shortlist(events: list[alerts.Event],
                    furnished: Optional[bool] = None) -> list[Candidate]:
    """The best `SHORTLIST` events, one per ad (its latest), on every figure;
    `furnished`, the side of the rentals the search asks for."""
    latest: dict[str, alerts.Event] = {}
    for e in sorted(events, key=lambda e: e.event_at):
        latest[e.listing_id] = e
    cards = listing_cards(list(latest))
    found = []
    for lid, e in latest.items():
        card = cards.get(lid)
        if card is None or card.get("price_warning"):
            continue
        decote = (card.get("market") or {}).get("decote_pct")
        found.append(Candidate(e, card, float(decote) if decote is not None else None))
    found.sort(key=lambda c: (-c.points, -c.event.event_at))
    short = found[:SHORTLIST]
    by_commune: dict[tuple[Any, Any], Optional[float]] = {}
    for c in short:
        key = (c.card.get("insee_code"), c.card.get("property_type"))
        try:
            if key not in by_commune:
                by_commune[key] = commune_yield(*key, furnished)
            c.yield_pct, c.furnished = by_commune[key], furnished
        except Exception as e:  # noqa: BLE001 — a figure missing is not a pass failed
            log.info("watch: no yield for %s: %s", key, type(e).__name__)
        try:
            c.risks = await risks_near(c.card)
        except Exception as e:  # noqa: BLE001 — Géorisques away: ranked without it
            log.info("watch: no risks for %s: %s", c.event.listing_id, type(e).__name__)
    short.sort(key=lambda c: (-c.points, -c.event.event_at))
    return short


# ------------------------------------------------------------- picking

def figures_line(c: Candidate) -> str:
    """Why, from the figures alone: the fallback, and what the model may cite."""
    parts = []
    if c.decote_pct is not None:
        where = "sous le" if c.decote_pct >= 0 else "au-dessus du"
        parts.append(f"{alerts.percent(abs(c.decote_pct))} % {where} marché")
    if c.event.kind == "price_drop":
        parts.append(f"prix en baisse ({c.event.detail.split(' · ')[0]})")
    if c.yield_pct is not None:
        state = ("" if c.furnished is None
                 else f" (loyers {'meublés' if c.furnished else 'non meublés'})")
        parts.append(f"rendement brut de la commune{state} {alerts.percent(c.yield_pct)} %")
    parts.append("risques : " + ", ".join(c.risks) if c.risks else "aucun risque majeur relevé")
    return ("; ".join(parts))[:WHY_CHARS]


def _criteria(cq: CacheQuery) -> dict[str, Any]:
    return {"kind": cq.kind, **cq.model_dump(include=alerts.FILTER_KEYS, exclude_defaults=True)}


INSTRUCTIONS = """\
Tu fais la veille immobilière d'une personne sur sa recherche sauvegardée.
On te donne ses critères et des biens qui viennent d'apparaître ou de baisser,
chacun avec ses chiffres (décote par rapport au marché local DVF, rendement
locatif brut de la commune, risques Géorisques). Retiens au plus {picks} biens,
les plus intéressants pour CETTE recherche, dans l'ordre. Pour chacun, une
phrase de 200 caractères au plus qui dit pourquoi, en ne citant QUE les
chiffres fournis : n'en invente ni n'en calcule aucun. Un bien qui ne vaut
pas d'être signalé n'est pas retenu.
Réponds uniquement par ce JSON, sans texte autour :
{{"picks": [{{"id": "<id du bien>", "why": "<phrase>"}}]}}"""


def prompt(search: SavedSearch, cq: CacheQuery, short: list[Candidate]) -> list[Message]:
    biens = [{
        "id": c.event.listing_id,
        "evenement": "baisse de prix" if c.event.kind == "price_drop" else "nouvelle annonce",
        "detail": c.event.detail,
        "titre": c.card.get("title"),
        **{k: c.card.get(k) for k in ("price", "surface", "rooms", "property_type", "dpe",
                                        "furnished", "city", "zipcode", "price_per_sqm", "excerpt")
           if c.card.get(k) not in (None, "")},
        "decote_pct": c.decote_pct,
        "rendement_brut_commune_pct": c.yield_pct,
        "risques": c.risks,
    } for c in short]
    body = {"recherche": search.name, "criteres": _criteria(cq), "biens": biens}
    return [Message("system", INSTRUCTIONS.format(picks=PICKS)),
            Message("user", json.dumps(body, ensure_ascii=False, default=str))]


def parse_picks(text: str, short: list[Candidate]) -> list[Pick]:
    """The model's picks, kept only when they name a shortlisted ad."""
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return []
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return []
    by_id = {c.event.listing_id: c for c in short}
    out: list[Pick] = []
    for item in (data.get("picks") if isinstance(data, dict) else None) or []:
        if not isinstance(item, dict):
            continue
        c = by_id.pop(str(item.get("id")), None)
        why = " ".join(str(item.get("why") or "").split())
        if c is not None and why:
            out.append(Pick(c, why[:WHY_CHARS]))
        if len(out) == PICKS:
            break
    return out


def fallback(short: list[Candidate]) -> list[Pick]:
    return [Pick(c, figures_line(c)) for c in short[:PICKS]]


async def choose(assistant: Assistant, db: Session, user: User, search: SavedSearch,
                 cq: CacheQuery, short: list[Candidate]) -> list[Pick]:
    """The model's picks, or the top by points when it cannot or should not answer."""
    if not short:
        return []
    if quota.month(db, user).over_budget:  # a veille is no question: only its cost counts
        return fallback(short)
    try:
        model_id, provider, spec = assistant.provider(None)
    except Exception:  # noqa: BLE001 — no model configured: the figures decide
        return fallback(short)
    text: list[str] = []
    try:
        async for ev in provider.stream(prompt(search, cq, short), [], MAX_OUTPUT_TOKENS):
            if isinstance(ev, TextDelta):
                text.append(ev.text)
            elif isinstance(ev, UsageEvent):
                d = {"input_tokens": ev.input_tokens, "output_tokens": ev.output_tokens,
                     "cache_read": ev.cache_read, "cache_write": ev.cache_write,
                     "cost_usd": ev.cost_usd}
                db.add(Usage(user_id=user.id, chat_id=None, model=model_id,
                             input_tokens=ev.input_tokens, output_tokens=ev.output_tokens,
                             cache_read_tokens=ev.cache_read, cache_write_tokens=ev.cache_write,
                             cost_usd=billed(spec, d)))
    except Exception as e:  # noqa: BLE001 — provider down: the figures decide
        log.warning("watch: model failed for %s: %s", search.id, type(e).__name__)
        return fallback(short)
    return parse_picks("".join(text), short) or fallback(short)


# ------------------------------------------------------------- the pass

def already_told(db: Session, user_id: str, events: list[alerts.Event]) -> set[tuple[str, int]]:
    """The events this person heard of: a past pick, or a price drop told by a
    plain search or because the ad is in their favourites (`favorites.py`)."""
    if not events:
        return set()
    rows = db.execute(select(Notification.listing_id, Notification.event_at).where(
        Notification.user_id == user_id, Notification.kind.in_(("ai_pick", "price_drop")),
        # equivalent mutant: naming the ads only spares reading the other notifications
        Notification.listing_id.in_({e.listing_id for e in events})))
    return {(lid, at) for lid, at in rows}


def notify(db: Session, search: SavedSearch, picks: list[Pick]) -> int:
    for p in picks:
        e = p.candidate.event
        db.add(Notification(user_id=search.user_id, search_id=search.id, kind="ai_pick",
                            listing_id=e.listing_id, event_at=e.event_at, title=e.title,
                            detail=p.why, search_name=search.name))
    return len(picks)


def due(db: Session, at: int) -> list[SavedSearch]:
    rows = db.scalars(select(SavedSearch).where(
        SavedSearch.watch, or_(SavedSearch.alert_new, SavedSearch.alert_price_drop))
        .order_by(SavedSearch.watched_at.is_not(None), SavedSearch.watched_at)).all()
    return [s for s in rows
            if (s.watched_at is None or s.watched_at + s.watch_every_h * 3600 <= at)
            and not cars.hidden_search(s.query)]  # no paid run, and nothing to notify


async def watch_one(assistant: Assistant, db: Session, search: SavedSearch,
                    at: int) -> tuple[int, bool]:
    """One search's veille; returns (picks notified, whether it ran live)."""
    user = db.get(User, search.user_id)
    cq = alerts.query_of(search)
    live = False
    if may_search_live(user):
        why_not = await run_live(assistant, cq, search.watch_every_h)
        live = why_not is None
        if why_not:
            log.warning("watch: live run of %s failed: %s", search.id, why_not)
    start = search.checked_at if search.checked_at is not None else search.created_at
    events, mark = alerts.events_for(search, start - alerts.SETTLE_S, at)
    done = already_told(db, search.user_id, events)
    short = await shortlist([e for e in events if (e.listing_id, e.event_at) not in done],
                            cq.furnished)
    picks = await choose(assistant, db, user, search, cq, short) if user else []
    search.checked_at = max(start, mark)
    search.watched_at = at
    return notify(db, search, picks), live


async def run_once(assistant: Assistant, now: Optional[int] = None,
                   session: Callable[[], Session] = appdb.session) -> WatchPass:
    """Every watched search whose rhythm says it is due, oldest first."""
    at = now if now is not None else int(time.time())
    result = WatchPass()
    with session() as db:
        for search in due(db, at)[:SEARCHES_PER_PASS]:
            result.searches += 1
            try:
                picked, live = await watch_one(assistant, db, search, at)
                db.commit()
                result.picked += picked
                result.live += live
            except Exception as e:  # noqa: BLE001 — one bad search must not stop the others
                db.rollback()
                log.warning("watch: search %s failed: %s", search.id, type(e).__name__)
                result.failed.append(search.id)
    return result
