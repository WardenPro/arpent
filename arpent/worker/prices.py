"""The worker re-reads prices by itself: people's favourites first, then the
areas of the saved searches that have an alert or a veille IA, except the veilles
that search live themselves (an admin's, `watch.may_search_live`): a member's
veille only reads the index, so its area is kept fresh here.

A price drop is only news if someone reads the price again. The indexer's timer
(ops/arpent-refresh.*) reads two hard-coded departments and the containers have
none, so every pass of the worker reads a few pages here, all paid through
BrightData, and all bounded:

- **Its own daily ceiling**, `ARPENT_PRICE_WATCH_USD_PER_DAY` (0.10 $ by default,
  0 = off), under the site-wide one (`budget`). The most a call may cost is
  written down before it leaves (`price_watch_days`), and a call whose most does
  not fit is not made: `search` can walk several pages. Once a clean answer is
  back it is corrected to what the shared ledger moved by. After a timeout, a
  crash or a lost server the most stays: the server may still finish, and pay
  for, a page nobody waits for. If somebody else spends during the call, theirs
  is counted too. Through the Web Unlocker, billed by the page, the count is
  therefore never less than what the ledger holds for these calls, and the ceiling
  cannot be passed (the ledger is itself an estimate of the invoice, `budget`).
  **Through the residential zone, billed by weight, the most is an estimate**: a
  search whose pages all came back full and unreadable on their three tries would
  cost about 0.02 $ more. An answer brings the real cost, so only the day's last
  call can pass the ceiling, by that much; without an answer it goes uncounted.
- **A daily allowance per person**, `ARPENT_PRICE_WATCH_PER_USER` readings (20 by
  default), favourites and areas together: these are readings a member triggers,
  which the site otherwise keeps for its admins (docs/THREAT_MODEL.md, T2).
- **Once a day per ad at most**, oldest reading first, whoever read it last: a
  search, the indexer and the timer all move `last_seen_at`. An ad several people
  keep is read once. A reading that finds nothing doubles the wait for the next.

**The cheapest page.** The Web Unlocker bills a search page (35 ads) what it bills
one ad. Favourites of one commune with close surfaces are read together on a
search page, when the stored ads say the page would hold them all; one it does
not hold is read on its own page for the next `ALONE_DAYS`. An area is one page,
its newest ads, and is skipped when anything read it in the last day
(`freshness.covering_sweeps`).

**Where it runs.** Through the MCP server's `search` and `get_listing`, like the
veille (`watch.run_live`) and under the same tool policy: the server writes what
it read with `store.upsert_listings`, so `price_history` gets its row, and the
backend is pinned so that a refusal never climbs to a dearer one. This module
writes nothing to listings.db: a page that fails leaves the ad's price and its
« removed » state exactly as they were. Whether the ad was read is asked of
listings.db (`last_seen_at` moved), not of the answer.

`FAILURES` refusals in a row end the pass and pause the re-reading `PAUSE_S`.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import os
import re
import time
import uuid
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from .. import brd_secrets, budget, freshness, store
from ..appdb import db as appdb
from ..appdb.models import Favorite, PriceReading, PriceWatchDay, SavedSearch, User
from ..assistant import mcp_bridge
from ..assistant.service import Assistant
from ..filters import SearchFilters
from . import alerts, watch

log = logging.getLogger(__name__)

Stop = Literal["off", "invalid", "unconfigured", "unreachable", "ceiling", "global_ceiling",
               "blocked"]

DAY_S = 86400
EVERY_S = DAY_S  # an ad or an area read less than this ago is left alone
MAX_WAIT_DAYS = 8  # between two readings of an ad that is never found
ALONE_DAYS = 30
KEEP_DAYS = 60  # a reading older than this says nothing any more
CALLS_PER_PASS = 8  # a pass every 15 minutes: the day's readings are spread out
SHARED_MAX = 25  # stored ads a shared page may match: 35 fit, some are not stored yet
SEEN_DAYS = 30  # a stored ad not seen for longer is not counted among them
FAILURES = 3
PAUSE_S = 6 * 3600
CALL_TIMEOUT_S = 240.0
LEASE = "price-watch"
LEASE_S = 2 * CALL_TIMEOUT_S
_CHUNK = 500

# What one call can cost at most, in pages. `get_listing` stops at the first page
# that lands. `search` walks up to 5 pages when none of the ads matches, and the
# unlocker's JSON route may miss once before the HTML one takes over for good
# (`leboncoin._unlocker_page`).
_AD_PAGES = 1
_SEARCH_PAGES = {"unlocker": 6, "proxy": 5}
# A residential page (410 KB at $8.40/GB, see leboncoin._fetch_page), doubled for
# the refused exits before it. An estimate: this route is billed by weight.
_PROXY_PAGE_USD = 0.0066


# ------------------------------------------------------------- settings

def ceiling_usd() -> Optional[float]:
    """The daily ceiling in USD, 0 when off; None when it is not a number, which
    turns the re-reading off too: a typo must not spend."""
    raw = os.getenv("ARPENT_PRICE_WATCH_USD_PER_DAY", "").strip() or "0.10"
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if math.isfinite(value) and value >= 0 else None


def per_user() -> int:
    """Readings one person's favourites and searches may trigger in a day."""
    try:
        return max(0, int(os.getenv("ARPENT_PRICE_WATCH_PER_USER", "").strip() or "20"))
    except ValueError:
        return 0


def backend_for(site: str) -> Optional[str]:
    """The one paid backend a site's pages are asked of; None = not readable."""
    ready = brd_secrets.backends()
    if site == "leboncoin" and ready["unlocker"]:
        return "unlocker"
    return "proxy" if site in ("leboncoin", "seloger") and ready["residential"] else None


def page_usd(backend: str) -> float:
    return budget.UNLOCKER_USD_PER_REQUEST if backend == "unlocker" else _PROXY_PAGE_USD


def search_usd(backend: str) -> float:
    return page_usd(backend) * _SEARCH_PAGES[backend]


def utc_day(at: float) -> str:
    return datetime.fromtimestamp(at, tz=timezone.utc).strftime("%Y-%m-%d")


# ------------------------------------------------------------- what to read

@dataclass
class Reading:
    """One paid call: an ad's page, a page shared by several ads, or an area."""

    tool: Literal["get_listing", "search"]
    args: dict[str, Any]
    payers: dict[str, str]  # target → whose allowance it is taken from
    area: bool = False

    @property
    def shared(self) -> bool:
        return self.tool == "search" and not self.area

    @property
    def most_usd(self) -> float:
        backend = self.args["backend"]
        return search_usd(backend) if self.tool == "search" else page_usd(backend) * _AD_PAGES


class Allowance:
    """What each person may still trigger today."""

    def __init__(self, used: Iterable[str], cap: int):
        self.used, self.cap = Counter(used), cap

    def payer(self, holders: Iterable[str]) -> Optional[str]:
        """The holder who used the least, charged for one reading; None when
        everyone who keeps this ad has used theirs up."""
        who = min(holders, key=lambda u: (self.used[u], u))
        if self.used[who] >= self.cap:
            return None
        self.used[who] += 1
        return who


def _due(row: Optional[PriceReading], at: int) -> bool:
    if row is None:
        return True
    days = min(2 ** max(0, row.misses - 1), MAX_WAIT_DAYS)
    return row.tried_at + days * EVERY_S <= at


def _ads(ids: list[str], seen_before: int) -> list[dict[str, Any]]:
    """The favourites still online whose price nobody read since, oldest first."""
    out: list[dict[str, Any]] = []
    with store._connect(store._DEFAULT_PATH) as conn:
        for i in range(0, len(ids), _CHUNK):
            chunk = ids[i:i + _CHUNK]
            out += map(dict, conn.execute(
                # equivalent mutant: SQL reads its keywords and names in any case
                "SELECT id, site, kind, url, city, zipcode, surface, last_seen_at FROM listings "
                # equivalent mutant: SQL reads its keywords and names in any case
                "WHERE removed_at IS NULL AND kind IN ('for_sale', 'for_rent') "
                # equivalent mutant: SQL reads its keywords and names in any case
                "AND last_seen_at <= ? "
                f"AND id IN ({','.join('?' * len(chunk))})", (seen_before, *chunk)))  # nosec B608
    return sorted(out, key=lambda a: (a["last_seen_at"], a["id"]))


def _town(ad: dict[str, Any]) -> str:
    """« Nantes 44000 » → « Nantes »: leboncoin's label carries the postcode."""
    return re.sub(r"\s+\d{5}$", "", str(ad["city"] or "")).strip()


def _page_filters(ads: list[dict[str, Any]]) -> dict[str, Any]:
    # equivalent mutant: `_groups` only puts together ads of one kind, town and postcode
    return {"kind": ads[0]["kind"], "city": _town(ads[0]), "zipcode": str(ads[0]["zipcode"]),
            "surface_min": math.floor(min(a["surface"] for a in ads)),
            "surface_max": math.ceil(max(a["surface"] for a in ads))}


def _request(filters: dict[str, Any], query: Optional[str] = None) -> Optional[freshness.Request]:
    # equivalent mutant: nothing here reads the page nor the size asked for, only what matches
    return freshness.request_of("leboncoin", query, SearchFilters.model_validate(filters), 1, 1)


def _fits_one_page(ads: list[dict[str, Any]], at: int) -> bool:
    req = _request(_page_filters(ads))
    return req is not None and freshness.stored(req, at - SEEN_DAYS * DAY_S)[0] <= SHARED_MAX


def _split(ads: list[dict[str, Any]], at: int) -> list[list[dict[str, Any]]]:
    """Ads of one commune, by surface, cut in halves until each fits a page."""
    if len(ads) < 2 or _fits_one_page(ads, at):
        return [ads]
    half = len(ads) // 2
    return _split(ads[:half], at) + _split(ads[half:], at)


def _groups(ads: list[dict[str, Any]], alone: set[str], at: int) -> list[list[dict[str, Any]]]:
    """The ads to read together, the group with the oldest reading first."""
    by_town: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    out: list[list[dict[str, Any]]] = []
    for ad in ads:
        if (ad["site"] == "leboncoin" and ad["id"] not in alone and _town(ad)
                and ad["zipcode"] and ad["surface"]):
            by_town[ad["kind"], str(ad["zipcode"]), _town(ad)].append(ad)
        else:
            out.append([ad])
    for town in by_town.values():
        out += _split(sorted(town, key=lambda a: (a["surface"], a["id"])), at)
    return sorted(out, key=lambda g: min((a["last_seen_at"], a["id"]) for a in g))


def favourite_readings(db: Session, allowance: Allowance, at: int) -> list[Reading]:
    holders: dict[str, list[str]] = defaultdict(list)
    for lid, uid in db.execute(select(Favorite.listing_id, Favorite.user_id)
                               # equivalent mutant: left out, SQLAlchemy joins on the only foreign key
                               .join(User, User.id == Favorite.user_id)
                               .where(User.disabled.is_(False))):
        holders[lid].append(uid)
    # Every reading ever made is a few hundred rows (`KEEP_DAYS`): read them all.
    rows = {r.target: r for r in db.scalars(select(PriceReading))}
    payers: dict[str, str] = {}
    ads = []
    for ad in _ads(sorted(holders), at - EVERY_S):
        if backend_for(ad["site"]) is None or not ad["url"] or not _due(rows.get(ad["id"]), at):
            continue
        if (who := allowance.payer(holders[ad["id"]])) is not None:
            payers[ad["id"]] = who
            ads.append(ad)
    alone = {t for t, r in rows.items() if r.alone_until is not None and r.alone_until > at}
    shared_by = backend_for("leboncoin")
    # equivalent mutant: `run_once` plans nothing without a ceiling, so this 0 is for the type
    if shared_by and search_usd(shared_by) > (ceiling_usd() or 0.0):
        alone |= {a["id"] for a in ads}  # no search page will ever fit: one by one
    out = []
    for group in _groups(ads, alone, at):
        who_pays = {a["id"]: payers[a["id"]] for a in group}
        if len(group) == 1:
            ad = group[0]
            out.append(Reading("get_listing", {"url": ad["url"], "backend": backend_for(ad["site"])},
                               who_pays))
        else:
            # limit=1: one page is read, and every ad on it is stored whatever the limit.
            out.append(Reading("search", {
                "site": "leboncoin", "filters": _page_filters(group), "limit": 1,
                "backend": backend_for("leboncoin"), "max_age_days": 0}, who_pays))
    return out


def area_readings(db: Session, allowance: Allowance, at: int) -> list[Reading]:
    """One page, the newest ads, of each saved search nobody read in a day.

    A veille that searches live is left to `watch.py`. One that cannot reads the
    index only: left out, ticking it would make the area less fresh than a plain
    alert does."""
    backend = backend_for("leboncoin")
    if backend is None:
        return []
    searches = db.execute(
        # equivalent mutant: left out, SQLAlchemy joins on the only foreign key
        select(SavedSearch, User).join(User, User.id == SavedSearch.user_id)
        .where(User.disabled.is_(False),
               or_(SavedSearch.alert_new, SavedSearch.alert_price_drop, SavedSearch.watch))
        .order_by(SavedSearch.created_at, SavedSearch.id)).all()
    holders: dict[str, list[str]] = defaultdict(list)
    asked: dict[str, dict[str, Any]] = {}
    for search, user in searches:
        if search.watch and watch.may_search_live(user):
            continue
        try:
            cq = alerts.query_of(search)
        except ValueError:  # a filter this version no longer knows
            continue
        if cq.kind not in ("for_sale", "for_rent"):
            continue
        args = watch.live_arguments(cq)
        # Checked on each ad after the page is paid: kept, it could walk several
        # pages to find one match. The page's other ads are stored either way.
        args["filters"].pop("dpe", None)
        req = _request(args["filters"], args.get("query"))
        # No place at all, or read since by a search, a veille or the indexer.
        if req is None or freshness.covering_sweeps(req, at - EVERY_S):
            continue
        digest = hashlib.sha256(f"{req.lease_key}|{req.scope_json}|{req.query}".encode())
        target = f"search:{digest.hexdigest()[:40]}"
        holders[target].append(search.user_id)
        asked[target] = {**args, "limit": 1, "backend": backend,
                         "max_age_days": watch.FRESH_SHARE}
    rows = {r.target: r for r in db.scalars(
        select(PriceReading).where(PriceReading.target.in_(asked)))}
    out = []
    # equivalent mutant: an area's row holds the time of a reading, never 0 nor 1
    for target in sorted(asked, key=lambda t: rows[t].tried_at if t in rows else 0):
        if _due(rows.get(target), at) and (who := allowance.payer(holders[target])) is not None:
            out.append(Reading("search", asked[target], {target: who}, area=True))
    return out


def plan(session: Callable[[], Session], at: int) -> list[Reading]:
    """The next readings, favourites first, at most `CALLS_PER_PASS`."""
    midnight = at - at % DAY_S
    with session() as db:
        db.execute(delete(PriceReading).where(
            PriceReading.tried_at < at - KEEP_DAYS * DAY_S,
            or_(PriceReading.alone_until.is_(None), PriceReading.alone_until <= at)))
        db.commit()
        # One row per target read today: who it was charged to.
        allowance = Allowance(db.scalars(select(PriceReading.user_id).where(
            PriceReading.tried_at >= midnight)), per_user())
        out = favourite_readings(db, allowance, at)[:CALLS_PER_PASS]
        # equivalent mutant: areas added to a full list are cut off just below
        if len(out) < CALLS_PER_PASS:
            out += area_readings(db, allowance, at)
        return out[:CALLS_PER_PASS]


# ------------------------------------------------------------- the ledger

def _day(db: Session, at: int) -> PriceWatchDay:
    row = db.get(PriceWatchDay, utc_day(at))
    if row is None:
        row = PriceWatchDay(day=utc_day(at), usd=0.0, favorites=0, areas=0, last_pass_at=at,
                            ceiling_usd=0.0)
        db.add(row)
    return row


def _open_pass(session: Callable[[], Session], at: int, ceiling: float) -> Optional[int]:
    """Note that a pass started; returns until when the re-reading is paused."""
    with session() as db:
        paused = db.scalar(select(func.max(PriceWatchDay.paused_until)))
        row = _day(db, at)
        row.last_pass_at, row.ceiling_usd = at, ceiling
        db.commit()
    return paused if paused is not None and paused > at else None


def _close_pass(session: Callable[[], Session], at: int, stopped: Optional[Stop],
                paused_until: Optional[int]) -> None:
    with session() as db:
        row = _day(db, at)
        row.stopped, row.paused_until = stopped, paused_until
        db.commit()


def _before(session: Callable[[], Session], r: Reading, at: int, ceiling: float) -> bool:
    """Book the most the call may cost before it leaves; False when that does not
    fit under the day's ceiling."""
    with session() as db:
        day = _day(db, at)
        # equivalent mutant: the 1e-9 is there so that no sum of prices ever falls on the limit
        if day.usd + r.most_usd > ceiling + 1e-9:
            return False
        day.usd += r.most_usd
        if not r.shared:  # a shared page's ads are marked once we know which it held
            for target, who in r.payers.items():
                # equivalent mutant: SQLAlchemy writes the column's default, 0, in place of None
                row = db.get(PriceReading, target) or PriceReading(target=target, misses=0)
                row.user_id, row.tried_at = who, at
                db.add(row)
        db.commit()
    return True


def _after(session: Callable[[], Session], r: Reading, at: int, cost: float,
           found: set[str]) -> None:
    with session() as db:
        day = _day(db, at)
        day.usd = max(0.0, day.usd + cost - r.most_usd)
        if r.area:
            day.areas += len(found)
        else:
            day.favorites += len(found)
        for target, who in r.payers.items():
            row = db.get(PriceReading, target) or PriceReading(
                target=target, user_id=who,
                # equivalent mutant: SQLAlchemy writes the columns' default, 0, in place of None
                tried_at=0, misses=0)
            if target in found:
                row.user_id, row.tried_at, row.misses = who, at, 0
            elif r.shared:
                row.alone_until = at + ALONE_DAYS * DAY_S
            else:
                row.misses += 1
            db.add(row)
        db.commit()


# ------------------------------------------------------------- the pass

@dataclass
class PricePass:
    calls: int = 0
    favorites: int = 0
    areas: int = 0
    usd: float = 0.0
    stopped: Optional[Stop] = None


def _read_since(ids: Iterable[str], since: int) -> set[str]:
    wanted = list(ids)
    with store._connect(store._DEFAULT_PATH) as conn:
        # equivalent mutant: SQLite reads its keywords and the names of its columns in any case
        return {row["id"] for row in conn.execute(
            f"SELECT id FROM listings WHERE id IN ({','.join('?' * len(wanted))}) "  # nosec B608
            # equivalent mutant: likewise
            "AND last_seen_at >= ?", (*wanted, since))}


def _found(r: Reading, started: int) -> set[str]:
    """The targets this call read. Not what the answer says: what listings.db
    now holds, the ad under the right id or the area's sweep (`freshness.record`
    keeps none of a search that read nothing)."""
    if not r.area:
        return _read_since(r.payers, started)
    req = _request(r.args["filters"], r.args.get("query"))
    # `search` may have answered from a sweep made since the plan: read, and free.
    fresh = req is not None and freshness.covering_sweeps(req, started - EVERY_S)
    return set(r.payers) if fresh else set()


class ServerDown(Exception):
    """No MCP server at all: nothing was asked, so nothing was paid."""


async def _call(assistant: Assistant, r: Reading) -> tuple[bool, bool, str]:
    """(went through, the server answered, the start of the answer). Without an
    answer the server may still be working, and paying, after we stopped waiting."""
    policy = mcp_bridge.ToolPolicy(allow_paid=True, allowlist=frozenset({r.tool}))
    async with assistant.tools(policy) as box:
        if box is None:
            raise ServerDown
        try:
            text, is_error = await asyncio.wait_for(box.call(r.tool, r.args), CALL_TIMEOUT_S)
        except Exception as e:  # noqa: BLE001 — a failed page is a miss, never a crash
            return False, False, type(e).__name__
        return not is_error, not box.lost_calls, text[:200]


async def _read(assistant: Assistant, r: Reading) -> tuple[bool, set[str], float]:
    """Whether the call went through, the targets it read, and what it cost."""
    spent = await asyncio.to_thread(budget.spent_usd)
    started = int(time.time())
    ok, answered, why = await _call(assistant, r)
    cost = max(0.0, await asyncio.to_thread(budget.spent_usd) - spent)
    if not answered:  # what it still spends reaches the ledger after this
        cost = max(cost, r.most_usd)
    if r.args["backend"] == "unlocker":
        # A flat price: anything above is somebody else's. By weight, no telling.
        cost = min(cost, r.most_usd)
    found = await asyncio.to_thread(_found, r, started) if ok else set()
    if not found:
        log.warning("prices: %s read nothing: %s", r.tool, "not on the page" if ok else why)
    return ok, found, cost


async def _run(assistant: Assistant, result: PricePass, at: int, ceiling: float, owner: str,
               session: Callable[[], Session]) -> Optional[Stop]:
    refused = 0
    full = False  # equivalent mutant: only its truth is read, and None is as false
    for r in await asyncio.to_thread(plan, session, at):
        try:
            await asyncio.to_thread(budget.check)
        except budget.BudgetExceeded:
            return "global_ceiling"
        if not await asyncio.to_thread(store.lease_acquire, LEASE, owner, LEASE_S):
            return None  # another worker took over
        if not await asyncio.to_thread(_before, session, r, at, ceiling):
            full = True  # a cheaper reading may still fit: an ad's page after a search
            continue
        try:
            ok, found, cost = await _read(assistant, r)
        except ServerDown:
            await asyncio.to_thread(_undo, session, r, at)
            return "unreachable"
        await asyncio.to_thread(_after, session, r, at, cost, found)
        result.calls += 1
        result.usd += cost
        if r.area:
            result.areas += len(found)
        else:
            result.favorites += len(found)
        refused = 0 if ok else refused + 1
        if refused >= FAILURES:
            return "blocked"
    return "ceiling" if full else None


def _undo(session: Callable[[], Session], r: Reading, at: int) -> None:
    """The server was not there: nothing was asked, nothing was paid."""
    with session() as db:
        day = _day(db, at)
        day.usd = max(0.0, day.usd - r.most_usd)
        for row in db.scalars(select(PriceReading).where(
                PriceReading.target.in_(r.payers), PriceReading.tried_at == at)):
            row.tried_at = 0
        db.commit()


async def run_once(assistant: Callable[[], Assistant], now: Optional[int] = None,
                   session: Callable[[], Session] = appdb.session) -> PricePass:
    """One pass. `assistant` is a thunk: nothing is configured for nothing."""
    at = now if now is not None else int(time.time())
    result = PricePass()
    ceiling = ceiling_usd()
    paused = await asyncio.to_thread(_open_pass, session, at, ceiling or 0.0)
    if ceiling is None:
        result.stopped = "invalid"
    elif ceiling == 0:
        result.stopped = "off"
    elif not brd_secrets.search_ready():
        result.stopped = "unconfigured"
    elif paused is not None:
        result.stopped = "blocked"
    else:
        owner = uuid.uuid4().hex
        if not await asyncio.to_thread(store.lease_acquire, LEASE, owner, LEASE_S):
            return result  # another worker is reading: the state is its to write
        try:
            result.stopped = await _run(assistant(), result, at, ceiling, owner, session)
        finally:
            await asyncio.to_thread(store.lease_release, LEASE, owner)
        if result.stopped == "blocked":
            paused = at + PAUSE_S
    await asyncio.to_thread(_close_pass, session, at, result.stopped, paused)
    return result
