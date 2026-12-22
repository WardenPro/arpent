"""Alerts on saved searches (lot 9): new ads and price drops since the last pass.

These alerts never scrape (the veille IA does, see watch.py, and takes the
searches it watches out of this pass). They read what the indexer and the refresh timer
already stored in listings.db — `first_seen_at` for new ads, the
`price_cuts` view for drops — through the same read-only DuckDB connection
and the same filters as the explorer (`cache_search.where_clause`), so an
alert matches exactly what the saved search shows.

Each search keeps a watermark (`checked_at`): a pass looks at events in
`(checked_at, now - SETTLE_S]`, then moves it. `SETTLE_S` leaves the indexer
time to commit a row stamped just before the pass. A pass that fails on one
search leaves its watermark alone, so the next pass catches up; and a
notification is unique per person and event, so catching up — or a pass run
twice — never notifies twice.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.parse import parse_qsl

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import cars
from ..appdb import db as appdb
from ..appdb.models import Notification, SavedSearch
from ..duck import query
from ..scoring import SYMBOLIC_PRICE
from ..tools import cache_search
from ..tools.cache_search import CacheQuery

log = logging.getLogger(__name__)

MAX_EVENTS = 50  # per search, per kind, per pass: the rest waits for the next one
SETTLE_S = 120
FILTER_KEYS = set(cache_search.CacheFilters.model_fields)


@dataclass(frozen=True)
class Event:
    kind: str  # new_listing | price_drop
    listing_id: str
    event_at: int
    title: str
    detail: str


@dataclass
class Pass:
    searches: int = 0
    created: int = 0
    failed: list[str] = field(default_factory=list)


def euros(value: Any) -> str:
    return f"{round(float(value)):,}".replace(",", " ") + " €"


def percent(value: Any) -> str:
    """French style, one decimal at most: 9.09 → « 9,1 », 10.0 → « 10 »."""
    return f"{float(value):.1f}".removesuffix(".0").replace(".", ",")


def query_of(search: SavedSearch) -> CacheQuery:
    """The saved explorer URL as filters (view and paging keys dropped)."""
    return CacheQuery.model_validate({k: v for k, v in parse_qsl(search.query) if k in FILTER_KEYS})


def _place(row: dict[str, Any]) -> str:
    return f" · {row['city']}" if row.get("city") else ""


# B608 below: `where` comes from cache_search.where_clause (fixed fragments,
# every value bound), the limit is an int constant.
def new_listings(cq: CacheQuery, since: int, until: int) -> list[Event]:
    where, params = cache_search.where_clause(cq)
    rows = query(
        f"""SELECT id, title, price, city, first_seen_at FROM lbc.listings
            WHERE {where} AND first_seen_at > ? AND first_seen_at <= ?
            ORDER BY first_seen_at, id LIMIT {MAX_EVENTS}""",  # nosec B608
        (*params, since, until))
    return [Event("new_listing", r["id"], int(r["first_seen_at"]), str(r["title"] or "")[:200],
                  (euros(r["price"]) if r["price"] else "Prix non indiqué") + _place(r))
            for r in rows]


def price_drops(cq: CacheQuery, since: int, until: int) -> list[Event]:
    where, params = cache_search.where_clause(cq)
    rows = query(
        f"""SELECT id, title, city, c.old_price, c.new_price, c.cut_pct,
                   c.new_price_first_seen_at AS cut_at
            FROM lbc.listings JOIN lbc.price_cuts c ON c.listing_id = id
            WHERE {where} AND c.cut_abs > 0 AND c.new_price > {SYMBOLIC_PRICE}
              AND c.new_price_first_seen_at > ? AND c.new_price_first_seen_at <= ?
            ORDER BY cut_at, id LIMIT {MAX_EVENTS}""",  # nosec B608
        (*params, since, until))
    return [Event("price_drop", r["id"], int(r["cut_at"]), str(r["title"] or "")[:200],
                  f"−{percent(r['cut_pct'])} % : {euros(r['old_price'])} → "
                  f"{euros(r['new_price'])}{_place(r)}")
            for r in rows]


def events_for(search: SavedSearch, since: int, until: int) -> tuple[list[Event], int]:
    """The search's events, and the watermark to keep: `until`, or the last
    event read when a kind hit `MAX_EVENTS` — the rest comes next pass. (An
    event sharing that very second but past the cap is skipped: the price of
    a watermark that always moves forward.)"""
    cq = query_of(search)
    found: list[Event] = []
    mark = until
    for wanted, read in ((search.alert_new, new_listings), (search.alert_price_drop, price_drops)):
        if not wanted:
            continue
        batch = read(cq, since, until)
        found += batch
        if len(batch) >= MAX_EVENTS:
            mark = min(mark, batch[-1].event_at)
    return found, mark


def store(db: Session, search: SavedSearch, events: list[Event]) -> int:
    """Insert the events this person was not yet told about; returns how many."""
    if not events:
        return 0
    seen = {(k, lid, at) for k, lid, at in db.execute(
        select(Notification.kind, Notification.listing_id, Notification.event_at).where(
            Notification.user_id == search.user_id,
            Notification.listing_id.in_({e.listing_id for e in events})))}
    fresh = {(e.kind, e.listing_id, e.event_at): e for e in events}
    added = 0
    for key, e in fresh.items():
        if key in seen:
            continue
        db.add(Notification(user_id=search.user_id, search_id=search.id, kind=e.kind,
                            listing_id=e.listing_id, event_at=e.event_at, title=e.title,
                            detail=e.detail, search_name=search.name))
        added += 1
    return added


def run_once(now: Optional[int] = None,
             session: Callable[[], Session] = appdb.session) -> Pass:
    """One pass over every search with an alert on and no veille."""
    until = (now if now is not None else int(time.time())) - SETTLE_S
    result = Pass()
    with session() as db:
        # A watched search is the veille's (worker/watch.py): it notifies only its picks.
        searches = db.scalars(select(SavedSearch).where(
            SavedSearch.watch.is_(False),
            or_(SavedSearch.alert_new, SavedSearch.alert_price_drop))).all()
        for search in searches:
            if cars.hidden_search(search.query):
                continue  # its watermark waits too: the search resumes with the cars
            result.searches += 1
            since = search.checked_at if search.checked_at is not None else search.created_at
            try:
                events, mark = events_for(search, since, until)
                result.created += store(db, search, events)
                search.checked_at = max(since, mark)
                db.commit()
            except IntegrityError:  # another worker stored the same event first
                db.rollback()
                result.failed.append(search.id)
            except Exception as e:  # noqa: BLE001 — one bad search must not stop the others
                db.rollback()
                log.warning("alerts: search %s failed: %s", search.id, type(e).__name__)
                result.failed.append(search.id)
    return result
