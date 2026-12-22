"""Favourites and saved searches: one set of rules for the site and the assistant.

The routes of `/api/v1/me` and the assistant's actions (`assistant/actions.py`)
write the same rows. What may be written — the caps, the queries accepted, when
an alert starts to count — is decided here, so that asking in the chat never
allows more than clicking does. Nothing here commits: the caller does.
"""
from __future__ import annotations

from typing import Any, Optional
from urllib.parse import parse_qsl, quote_plus

from pydantic import ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .. import cars
from ..tools.cache_search import CacheFilters, CacheQuery
from .models import Favorite, SavedSearch, now

MAX_FAVORITES = 500
MAX_SEARCHES = 100
# Explorer URL keys that are display state, not filters.
VIEW_KEYS = {"vue"}


class SavedError(ValueError):
    """A refusal to show the user as is; `status` is its HTTP answer."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


# ------------------------------------------------------------ favourites

def favorite(db: Session, user_id: str, listing_id: str) -> Optional[Favorite]:
    # Read again, never from the session: a chat turn keeps its session open for
    # minutes, and the person may click « Annuler » meanwhile.
    return db.get(Favorite, (user_id, listing_id), populate_existing=True)


def add_favorite(db: Session, user_id: str, listing_id: str, snapshot: str) -> bool:
    """Keep the ad; False when it already was a favourite (its snapshot is refreshed)."""
    found = favorite(db, user_id, listing_id)
    if found:
        found.snapshot = snapshot
        return False
    count = db.scalar(select(func.count()).select_from(Favorite).where(Favorite.user_id == user_id))
    # equivalent mutant: a count is a number, never None; « or » is for the type checker
    if (count or 0) >= MAX_FAVORITES:
        raise SavedError(f"au plus {MAX_FAVORITES} favoris", 409)
    db.add(Favorite(user_id=user_id, listing_id=listing_id, snapshot=snapshot))
    return True


def remove_favorite(db: Session, user_id: str, listing_id: str) -> None:
    db.execute(delete(Favorite).where(Favorite.user_id == user_id, Favorite.listing_id == listing_id))


# -------------------------------------------------------- saved searches

def validate_query(query: str) -> str:
    """The saved query must be one the explorer (and the alert worker) can run."""
    if cars.hidden_search(query):
        raise SavedError(cars.REFUSED, 409)
    pairs = parse_qsl(query)
    filters = {k: v for k, v in pairs if k not in VIEW_KEYS}
    unknown = set(filters) - set(CacheQuery.model_fields)
    if unknown or len(pairs) != len({k for k, _ in pairs}):
        raise SavedError("paramètres de recherche inconnus ou répétés")
    try:
        CacheQuery.model_validate(filters)
    except ValidationError as e:
        raise SavedError("filtres invalides") from e
    return query


def explorer_query(filters: CacheFilters) -> str:
    """The filters as the explorer writes them in its URL (`paramsFromFilters`,
    frontend/src/lib/searchParams.ts): only those set, « for_sale » left out,
    sorted, encoded as the browser's URLSearchParams does. The same search then
    has the same query whether it is saved from the page or from the chat."""
    given = filters.model_dump(exclude_none=True, exclude_unset=True)
    if given.get("kind") == "for_sale":
        del given["kind"]
    return "&".join(f"{k}={_encoded(given[k])}" for k in sorted(given) if given[k] != "")


def _encoded(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        value = int(value)  # JavaScript writes 250000, not 250000.0
    # `quote_plus` differs from URLSearchParams on these two characters only.
    # equivalent mutant: « XX*XX »: a letter is always safe
    return quote_plus(str(value), safe="*").replace("~", "%7E")


def search_key(query: str) -> Optional[dict[str, Any]]:
    """What a saved query looks for, whatever its order, sort, view or letter
    case: equal keys are the same alert. None for a query no longer runnable."""
    fields = {k: v for k, v in parse_qsl(query) if k in CacheFilters.model_fields}
    try:
        key = CacheFilters.model_validate(fields).model_dump(exclude_defaults=True)
    except ValidationError:
        return None
    if "near" not in key:
        key.pop("radius_km", None)  # a radius around nothing filters nothing
    return {k: " ".join(v.casefold().split()) if isinstance(v, str) else v for k, v in key.items()}


def searches(db: Session, user_id: str) -> list[SavedSearch]:
    """The person's saved searches, the latest first, read again (see `favorite`).
    Those for cars stay stored, unseen, while cars are switched off."""
    rows = db.scalars(select(SavedSearch).where(SavedSearch.user_id == user_id)
                      .order_by(SavedSearch.created_at.desc())
                      .execution_options(populate_existing=True))
    return [r for r in rows if not cars.hidden_search(r.query)]


def find_search(db: Session, user_id: str, search_id: str) -> SavedSearch:
    row = db.scalar(select(SavedSearch).where(SavedSearch.user_id == user_id,
                                              SavedSearch.id == search_id)
                    .execution_options(populate_existing=True))
    if row is None or cars.hidden_search(row.query):
        raise SavedError("recherche introuvable", 404)
    return row


def save_search(db: Session, user_id: str, name: str, query: str, **options: Any) -> SavedSearch:
    """`options`: the alerts and the veille, by column name (`SavedSearchIn`)."""
    query = validate_query(query)
    count = db.scalar(select(func.count()).select_from(SavedSearch).where(SavedSearch.user_id == user_id))
    # equivalent mutant: a count is a number, never None; « or » is for the type checker
    if (count or 0) >= MAX_SEARCHES:
        raise SavedError(f"au plus {MAX_SEARCHES} recherches", 409)
    row = SavedSearch(user_id=user_id, name=name.strip(), query=query, **options)
    if row.alert_new or row.alert_price_drop:
        row.checked_at = now()  # alerts start from now, as when switched on later
    db.add(row)
    return row


def set_alerts(row: SavedSearch, changes: dict[str, Any]) -> None:
    """Switch a search's alerts and veille, by column name; those absent stay."""
    was_on = row.alert_new or row.alert_price_drop
    for field, value in changes.items():
        setattr(row, field, value)
    if changes.get("watch") or "watch_every_h" in changes:
        row.watched_at = None  # a veille switched on or re-timed runs at the next pass
    if not was_on and (row.alert_new or row.alert_price_drop):
        # Alerts start from now: switching them on must not flood the page
        # with every ad the search ever matched.
        row.checked_at = now()
