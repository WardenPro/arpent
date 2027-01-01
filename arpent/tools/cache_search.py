"""Search the local listings cache — free, offline, scored against the market.

This is what the web explorer lists and what the assistant should call
before anything that scrapes. `search` (server.py) fetches leboncoin live and
costs BrightData credit on every page; this reads what the indexer and past
searches already stored, so a user can filter and paginate as much as they
like without spending anything.

Distances to the nearest train station and school are stored with each ad
(`arpent.proximity`): the « near a station / a school » filters and sorts read
those columns, and each card carries them in `proximity`.

Two kinds of sort:

* **SQL sorts** (recent, price, €/m², surface) paginate in the database and
  score only the page they return.
* **Ranked sorts** (relevance, discount) order the most recent matches
  (`RANK_POOL`) and report `ranked_within` when the match set is larger.
  For properties for sale, relevance can defer text penalties until a
  listing can reach the page. Discount only needs the rounded gap to DVF.

A filter on `id` is no access by key for DuckDB: reading whole rows that way reads
every column of the file, descriptions included. So its scan only counts the matches
and picks the ads, which `sqlite_query` then reads by their primary key, in DuckDB's
own SQLite (the same side of `dblock` as every other search).
"""
from __future__ import annotations

import heapq
import json
import logging
import math
import re
import time
from functools import lru_cache
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from .. import cars, duck, market, scoring, store
from ..duck import (
    as_bool,
    full_text_sql,
    furnished_sql,
    has_listing_column,
    query,
    unread_sale_sql,
)
from ..proximity import LEVELS as SCHOOL_LEVELS, MAX_M
from ..web import data, ranking
from . import keywords

log = logging.getLogger(__name__)

RANK_POOL = 1000
EXCERPT_CHARS = 280
DESCRIPTION_CHARS = 6000
# "Nouvelle annonce" badge: first seen by us within this window.
NEW_DAYS = 3
DPE_LETTERS = "ABCDEFG"
# lat in [-90, 90], lng in [-180, 180], decimal degrees, "lat,lng".
_LAT = r"-?(?:90(?:\.0+)?|[1-8]?[0-9](?:\.[0-9]+)?)"
_LNG = r"-?(?:180(?:\.0+)?|(?:1[0-7][0-9]|[1-9]?[0-9])(?:\.[0-9]+)?)"
NEAR_PATTERN = rf"^{_LAT},{_LNG}$"

Kind = Literal["for_sale", "for_rent", "car"]
Sort = Literal[
    "recent", "relevance", "discount", "price_asc", "price_desc",
    "ppsqm_asc", "ppsqm_desc", "surface_desc", "station_asc", "school_asc",
]
SchoolLevel = Literal["maternelle", "elementaire", "college", "lycee"]
# Below this the blur of the ad's position (a few hundred metres) is the answer.
MIN_DISTANCE_M = 50
PROXIMITY_COLUMNS = ("station_m", "station_name", "ecole_m",
                     *(f"{lv}_m" for lv in SCHOOL_LEVELS))
_RANKED: frozenset[str] = frozenset({"relevance", "discount"})
# The columns of `_columns` that are not text, by how listings.db declares them.
_REALS = ("price", "surface", "lat", "lng")
_INTEGERS = ("rooms", "bedrooms", "year", "mileage_km", "first_seen_at", "last_seen_at",
             "furnished", "removed_at", *(c for c in PROXIMITY_COLUMNS if c != "station_name"))


class CacheFilters(BaseModel):
    """Every filter the explorer and the assistant can apply. All optional.

    What is searched, not how it is shown: the map's pins (`map_communes.listings`)
    take the same filters without a sort or a page."""

    kind: Kind = "for_sale"
    q: Optional[str] = Field(None, max_length=200, description="Mots-clés, termes séparés par des virgules (« vue mer, piscine »)")
    property_type: Optional[Literal["apartment", "house", "immeuble", "land", "parking", "other"]] = None
    city: Optional[str] = Field(None, max_length=80)
    zipcode: Optional[str] = Field(None, pattern=r"^[0-9]{5}$")
    department: Optional[str] = Field(None, pattern=r"^(?:[0-9]{2,3}|2[ABab])$")
    price_min: Optional[float] = Field(None, ge=0)
    price_max: Optional[float] = Field(None, ge=0)
    surface_min: Optional[float] = Field(None, ge=0)
    surface_max: Optional[float] = Field(None, ge=0)
    rooms_min: Optional[int] = Field(None, ge=0, le=50)
    furnished: Optional[bool] = Field(
        None, description="true : meublé, false : non meublé. Une annonce qui ne le dit pas "
                          "n'est retenue par aucun des deux")
    dpe_max: Optional[Literal["A", "B", "C", "D", "E", "F", "G"]] = None
    seller_kind: Optional[Literal["private", "pro"]] = None
    brand: Optional[str] = Field(None, max_length=40)
    model: Optional[str] = Field(None, max_length=60)
    year_min: Optional[int] = Field(None, ge=1900, le=2100)
    year_max: Optional[int] = Field(None, ge=1900, le=2100)
    mileage_max: Optional[int] = Field(None, ge=0)
    fuel: Optional[str] = Field(None, max_length=30)
    gearbox: Optional[str] = Field(None, max_length=30)
    # One "lat,lng" parameter rather than two: a pair is all-or-nothing, and a
    # single field lets the schema itself say so (the fuzzer flagged the
    # two-field version — a schema-valid request the server then refused).
    near: Optional[str] = Field(None, pattern=NEAR_PATTERN, description="Centre du cercle, « lat,lng »")
    radius_km: float = Field(10.0, gt=0, le=100)
    seen_days: Optional[float] = Field(None, gt=0, le=3650)
    station_max_m: Optional[int] = Field(
        None, ge=MIN_DISTANCE_M, le=MAX_M,
        description="Gare SNCF la plus proche à moins de N mètres (à vol d'oiseau)")
    school_max_m: Optional[int] = Field(
        None, ge=MIN_DISTANCE_M, le=MAX_M,
        description="École la plus proche à moins de N mètres (du niveau `school_level`)")
    school_level: Optional[SchoolLevel] = Field(
        None, description="Niveau de l'école des filtres et du tri ; sans lui, une "
                          "maternelle ou une élémentaire")

    def near_point(self) -> Optional[tuple[float, float]]:
        if not self.near:
            return None
        lat, lng = (float(x) for x in self.near.split(","))
        return lat, lng

    def legacy_filters(self) -> dict:
        """The subset `web.data.filter_sql` already knows, in its own keys."""
        return self.model_dump(include=data.FILTER_KEYS, exclude_none=True)

    def school_column(self) -> str:
        """The stored distance the school filter and sort read — a whitelist."""
        return f"{self.school_level}_m" if self.school_level in SCHOOL_LEVELS else "ecole_m"


class CacheQuery(CacheFilters):
    """The filters, plus the explorer's order and page."""

    sort: Sort = "recent"
    page: int = Field(1, ge=1, le=500)
    page_size: int = Field(20, ge=1, le=100)
    offset: Optional[int] = Field(
        None, ge=0, le=2_147_483_647,
        description="Pour l’immobilier, nombre d’annonces à sauter. Prioritaire sur page.",
    )


# ------------------------------------------------------------------ SQL

def where_clause(cq: CacheFilters) -> tuple[str, list]:
    """WHERE body (without the keyword) and its params, for count and rows alike."""
    where = "removed_at IS NULL AND kind = ?"
    params: list[Any] = [cq.kind]
    fsql, fparams = data.filter_sql(cq.legacy_filters(), kind=cq.kind)
    where += fsql
    params += fparams
    if cq.department:
        where += " AND upper(department) = ?"
        params.append(cq.department.upper())
    if cq.dpe_max:
        allowed = DPE_LETTERS[: DPE_LETTERS.index(cq.dpe_max) + 1]
        where += f" AND upper(dpe) IN ({','.join('?' * len(allowed))})"
        params += list(allowed)
    ksql, kparams = keywords.keyword_sql(cq.q)
    where += ksql
    params += kparams
    point = cq.near_point()
    if point:
        nsql, nparams = _near_sql(point[0], point[1], cq.radius_km)
        where += nsql
        params += nparams
    for column, limit in (("station_m", cq.station_max_m),
                          (cq.school_column(), cq.school_max_m)):
        if limit is None:
            continue
        if not _has_proximity_columns():
            # A cache not migrated yet knows no distance: no ad is known to be near.
            where += " AND FALSE"
            continue
        where += f" AND {column} <= ?"
        params.append(limit)
    return where, params


def _near_sql(lat: float, lng: float, radius_km: float) -> tuple[str, list]:
    """Bounding box (index-friendly) then the exact equirectangular distance."""
    r_m = radius_km * 1000
    k_lng = market.M_PER_DEG_LAT * max(math.cos(math.radians(lat)), 0.01)
    dlat, dlng = r_m / market.M_PER_DEG_LAT, r_m / k_lng
    sql = (" AND lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?"
           " AND pow((lat - ?) * ?, 2) + pow((lng - ?) * ?, 2) <= ?")
    return sql, [lat - dlat, lat + dlat, lng - dlng, lng + dlng,
                 lat, market.M_PER_DEG_LAT, lng, k_lng, r_m * r_m]


@lru_cache(maxsize=1)
def _has_images_column() -> bool:
    """Whether listings.db is at schema v5 yet.

    The searches of the site read the file through DuckDB, attached read-only,
    and cannot migrate it. A writer does, the first time it opens the file
    (the MCP server, the indexer, the worker; in the API process, only the
    BrightData spend ledger of the admin pages goes through the store), so a
    v4 file can be live for a while.
    """
    rows = query(
        "SELECT 1 FROM duckdb_columns() WHERE database_name = 'lbc' "
        "AND table_name = 'listings' AND column_name = 'images'"
    )
    return bool(rows)


def _has_proximity_columns() -> bool:
    """Schema v7 adds the distances and their timestamp together."""
    return has_listing_column("proximity_at")


def _proximity_select() -> str:
    if _has_proximity_columns():
        return ", ".join(PROXIMITY_COLUMNS)
    return ", ".join(f"NULL AS {c}" for c in PROXIMITY_COLUMNS)


def _columns() -> str:
    images = "images" if _has_images_column() else "NULL AS images"
    return f"{data.listing_columns()}, {images}, {_proximity_select()}, removed_at"


def _order(cq: CacheQuery) -> str:
    """The ORDER BY of a SQL sort, from fixed fragments only."""
    if cq.sort in ("station_asc", "school_asc"):
        if not _has_proximity_columns():
            return data.SORTS["recent"]
        column = "station_m" if cq.sort == "station_asc" else cq.school_column()
        return f"{column} ASC NULLS LAST"
    return data.sort_sql(cq.sort)


# B608 below: `where` is assembled only from fixed fragments (`where_clause`,
# `data.filter_sql`'s whitelist, `keywords.keyword_sql`), every value goes
# through a `?` binding, and `order` comes from the SORTS whitelist.
_TOTALS = """count(*) AS total,
             median(price) FILTER (WHERE {comparable}) AS median_price,
             median(price / surface) FILTER (WHERE surface > 0 AND {comparable}) AS median_ppsqm,
             count(*) FILTER (WHERE {unread}) AS unread_sales"""


def _summary(where: str, params: list, order: str, limit: int, offset: int) -> tuple[dict, list[dict]]:
    """The totals, and the id and the reals of the matches at `offset` in `order`, from one read."""
    # An order is « expression direction »: the expression is computed once, on the matches.
    key, way = re.split(r" (?=ASC|DESC)", order)
    # equivalent mutant (2): DuckDB resolves column names whatever their case.
    totals = _TOTALS.format(comparable="comparable", unread="unread")
    picked = ("id", *_REALS)  # what `_by_key` takes from this read
    sql = f"""WITH matches AS MATERIALIZED (
            SELECT {", ".join(picked)}, {data.comparable_sql()} AS comparable,
                   {unread_sale_sql()} AS unread, {key} AS sort_key
            FROM lbc.listings WHERE {where}
        ), totals AS (SELECT {totals} FROM matches),
        page AS (SELECT * FROM matches ORDER BY sort_key {way}, id
                 LIMIT {int(limit)} OFFSET {int(offset)})
        SELECT totals.*, (SELECT list(struct_pack({", ".join(f"{c} := {c}" for c in picked)})
                                      ORDER BY sort_key {way}, id) FROM page) AS picked
        FROM totals"""  # nosec B608
    row = query(sql, tuple(params))[0]
    return {
        "total": int(row["total"]),
        "median_price": _round(row["median_price"]),
        "median_ppsqm": _round(row["median_ppsqm"]),
        "unread_sales": int(row["unread_sales"]),
    }, row["picked"] or []


def _rows(where: str, params: list, order: str, limit: int, offset: int) -> list[dict]:
    return query(
        f"""SELECT {_columns()} FROM lbc.listings WHERE {where}
            ORDER BY {order}, id LIMIT {int(limit)} OFFSET {int(offset)}""",  # nosec B608
        tuple(params),
    )


@lru_cache(maxsize=1)
def _has_sqlite_query() -> bool:
    """Whether DuckDB's sqlite extension can run a statement of SQLite (not in 1.1)."""
    return bool(query("SELECT 1 FROM duckdb_functions() WHERE function_name = 'sqlite_query'"))


def _by_key(picked: list[dict]) -> list[dict]:
    """The ads `picked` by `_summary`, whole, in that order; those gone are left out."""
    if not _has_sqlite_query():
        return []  # the caller then reads them through the scan
    # Ids as the hex of their bytes: nothing in an id can be read as SQL. `sqlite_query`
    # of DuckDB 1.2 and 1.3 binds no parameter.
    keys = ",".join(f"CAST(X'{ad['id'].encode().hex()}' AS TEXT)" for ad in picked)
    inner = f"SELECT {_columns()} FROM listings WHERE id IN ({keys})"  # nosec B608
    # It returns every column as text: the integers are cast back, and the reals, which
    # text would round, are those the scan read with the ids.
    casts = ", ".join(f"CAST({c} AS BIGINT) AS {c}" for c in _INTEGERS)
    rows = query(f"SELECT * REPLACE ({casts}) FROM sqlite_query('lbc', ?)", (inner,))  # nosec B608
    found = {row["id"]: row for row in rows}
    return [found[ad["id"]] | ad for ad in picked if ad["id"] in found]


# ------------------------------------------------------------ assembly

def search(cq: CacheQuery, *, for_assistant: bool = False) -> dict:
    """One page of matches, each with its market position, plus a summary."""
    where, params = where_clause(cq)
    offset = (cq.page - 1) * cq.page_size
    if cq.kind in ("for_sale", "for_rent") and cq.offset is not None:
        offset = cq.offset
    ranked = cq.sort in _RANKED
    order = _order(cq)  # the latest first for a ranked sort
    limit, start = cq.page_size, offset
    if ranked:  # its pool, unless the page starts past it
        limit, start = (RANK_POOL if offset < RANK_POOL else 0), 0
    seen = duck._listings_stamp()  # before the first read
    summary, picked = _summary(where, params, order, limit, start)
    ranked_within = RANK_POOL if ranked and summary["total"] > RANK_POOL else None
    # An offset outside the set we just counted has no ads to read.
    if offset >= (ranked_within or summary["total"]):
        rows: list[dict] = []
        scores: dict[str, dict] = {}  # equivalent mutant: an empty page never reads scores
    else:
        rows = _by_key(picked)
        # Another program may have written between the two reads: an ad picked may be
        # gone, or no longer match. The ads are then read again as one scan,
        # which only returns what matches as it reads it. The totals stay those counted.
        if len(rows) != len(picked) or duck._listings_stamp() != seen:
            rows = _rows(where, params, order, limit, start)
        if ranked:
            rows, scores = _ranked_page(rows, cq, offset)
        else:
            scores = ranking.score_rows(rows)
    return {
        **summary,
        "page": offset // cq.page_size + 1,
        "page_size": cq.page_size,
        "ranked_within": ranked_within,
        "listings": [card(r, scores.get(r["id"]), assistant=cq if for_assistant else None)
                     for r in rows],
    }


def _ranked_page(pool: list[dict], cq: CacheQuery, offset: int) -> tuple[list[dict], dict[str, dict]]:
    page = slice(offset, offset + cq.page_size)
    if cq.kind == "for_sale" and cq.sort == "relevance":
        return _relevant_properties(pool, cq.q, page)
    if cq.kind != "for_sale" or cq.sort != "discount":
        scores = ranking.score_rows(pool)
        return _rank(pool, scores, cq)[page], scores

    if offset >= len(pool):
        return [], {}
    discounts, markets = ranking.property_discounts(pool)
    rows = _rank(pool, discounts, cq)[page]
    scores = {r["id"]: ranking.score_one(r, markets[r["id"]])
              for r in rows if r["id"] in markets}
    return rows, scores


def _relevant_properties(pool: list[dict], q: Optional[str], page: slice) -> tuple[list[dict], dict[str, dict]]:
    """Confirm only candidates that can still enter the page, in the same order as _rank."""
    hits = {}
    only_keys = None
    if q:
        # A score can only reorder ties on title hits. Include every tie crossing a page edge.
        hits = {r["id"]: keywords.title_hits(r.get("title"), q) for r in pool}
        levels = set(sorted(hits.values(), reverse=True)[page])
        only_keys = {key for key, n in hits.items() if n in levels}
    pending = ranking.property_estimates(pool, only_keys)
    queue = []
    for i, row in enumerate(pool):
        estimate = pending.get(row["id"])
        ceiling = round(estimate[1].score, 4) if estimate else -math.inf
        # equivalent mutant: with a query every id has a hit count, without one all ids tie.
        queue.append((-hits.get(row["id"], 0), -ceiling, i))  # i breaks ties by recency, then id.
    heapq.heapify(queue)
    ranked: list[dict] = []
    scores = {}
    while queue and len(ranked) < page.stop:
        title_key, _, i = queue[0]
        row = pool[i]
        key = row["id"]
        if key in pending:
            scores[key] = ranking.score_one(row, *pending.pop(key))
            # Text can only lower this score. Let the next best candidate overtake it.
            heapq.heapreplace(queue, (title_key, -scores[key]["score"], i))
        else:
            heapq.heappop(queue)
            ranked.append(row)
    return ranked[page], scores


def _rank(rows: list[dict], scores: dict[str, dict], cq: CacheQuery) -> list[dict]:
    """Discount: biggest gap under the market first. Relevance: title hits on
    the keywords, then deal score, then recency (the pool is already recent-first,
    and `sorted` is stable)."""
    def discount(r: dict) -> float:
        d = (scores.get(r["id"]) or {}).get("decote_pct")
        return -d if d is not None else math.inf

    def relevance(r: dict) -> tuple:
        s = (scores.get(r["id"]) or {}).get("score")
        return (-keywords.title_hits(r.get("title"), cq.q), -(s if s is not None else -1.0))

    return sorted(rows, key=discount if cq.sort == "discount" else relevance)


def card(row: dict, scored: Optional[dict], *, assistant: Optional[CacheQuery] = None) -> dict:
    """The explorer card's payload: listing fields, photos, excerpt, market."""
    desc = row.get("description") or ""
    first_seen = row.get("first_seen_at") or 0
    price, surface = row.get("price"), row.get("surface")
    out: dict[str, Any] = {
        k: row.get(k) for k in (
            "id", "site", "kind", "title", "url", "price", "surface", "rooms",
            "bedrooms", "property_type", "dpe", "ges", "seller_kind", "city",
            "zipcode", "insee_code", "lat", "lng", "brand", "model", "year",
            "mileage_km", "fuel", "gearbox", "first_seen_at", "last_seen_at",
        )
    }
    out["furnished"] = as_bool(row.get("furnished"))
    out["images"] = parse_images(row.get("images"))
    out["excerpt"] = (keywords.excerpt(desc, assistant.q, DESCRIPTION_CHARS)
                      if assistant else _excerpt(desc))
    warning = scoring.sale_warning(row)
    if warning:
        out["price_warning"] = warning
    out["price_per_sqm"] = _round(price / surface) if price and surface and not warning else None
    out["is_new"] = bool(first_seen) and time.time() - first_seen < NEW_DAYS * 86400
    out["market"] = None if warning else _market(scored)
    out["proximity"] = proximity(row)
    # Only when it says something: a search never returns a removed ad, and the
    # assistant reads these cards.
    if row.get("removed_at"):
        out["removed_at"] = row["removed_at"]
    return out


def proximity(row: dict) -> Optional[dict]:
    """The stored distances, or None when none was computed or none is in reach."""
    found = {c: row.get(c) for c in PROXIMITY_COLUMNS}
    if all(v is None for k, v in found.items() if k != "station_name"):
        return None
    for k, v in found.items():
        if v is not None and k != "station_name":
            found[k] = int(v)
    return found


def _market(scored: Optional[dict]) -> Optional[dict]:
    if not scored:
        return None
    keep = ("score", "decote_pct", "robust_z", "confidence", "penalties", "market",
            "reference_model", "expected_price")
    return {k: scored[k] for k in keep if k in scored}


def parse_images(raw: Any) -> list[str]:
    """Stored JSON → list of https URLs; anything malformed reads as no photo."""
    if not raw:
        return []
    try:
        urls = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return []
    if not isinstance(urls, list):
        return []
    return [u for u in urls if isinstance(u, str) and u.startswith("https://")]


def _excerpt(text: str) -> str:
    flat = " ".join(text.split())
    if len(flat) <= EXCERPT_CHARS:
        return flat
    cut = flat[:EXCERPT_CHARS].rsplit(" ", 1)[0]
    return cut + "…"


def _round(v: Any) -> Optional[float]:
    return round(float(v), 2) if v is not None and math.isfinite(float(v)) else None


def detail(listing_id: str) -> Optional[dict]:
    """One listing as the detail page shows it: the card with its whole body,
    plus the market evidence `web.data.listing` already assembles (DVF sales
    and H3 price stack for a flat, comparable ads for a car)."""
    d = data.listing(listing_id)
    if d is None:
        return None
    row = d.pop("listing")
    images = "images" if _has_images_column() else "NULL AS images"
    # equivalent mutant: SQL keywords and column names are case-insensitive; a column reference
    # keeps its stored name, and the missing column reads None under any alias
    posted = "posted_at" if has_listing_column("posted_at") else "NULL AS posted_at"
    # equivalent mutant: SQL keywords and column names are case-insensitive, and an absent
    # status reads None under any alias
    status = "check_status" if has_listing_column("check_status") else "NULL AS check_status"
    # B608: `images`, `posted`, `status` and the distances are fixed fragments (see above).
    found = query(
        f"SELECT {images}, {posted}, {status}, {_proximity_select()}, department, region, "  # nosec B608
        # equivalent mutant: SQL keywords and column names are case-insensitive
        "removed_at FROM lbc.listings WHERE id = ?",
        (listing_id,),
    )
    extra = found[0] if found else {}
    row["images"] = extra.get("images")
    for c in PROXIMITY_COLUMNS:
        row[c] = extra.get(c)
    full = card(row, d.pop("scoring", None))
    full["description"] = row.get("description")
    # What only the detail page shows: where the ad sits administratively, the
    # vehicle's body type, and when it was last seen taken down.
    full["vehicle_type"] = row.get("vehicle_type")
    for k in ("department", "region", "removed_at", "posted_at"):
        full[k] = extra.get(k)
    # On the market since the site's publication date (our first sighting when
    # unknown), to its removal or to now.
    full["days_online"] = store.days_online({**row, **extra})
    return {"listing": full, "price_history": price_levels(listing_id), **d}


def price_levels(listing_id: str) -> list[dict]:
    """The asking prices the ad went through, oldest first: each with the
    first and the last time we saw it stand (unix seconds). One level is an
    ad whose price never moved under our watch; none, an ad never priced."""
    return query(
        # equivalent mutant: SQL keywords and column names are case-insensitive; a column reference
        # keeps its stored name
        "SELECT observed_at, price, last_observed_at FROM lbc.price_history "
        # rowid: two levels can share a second (see the `price_cuts` view).
        # equivalent mutant: SQL keywords and column names are case-insensitive
        "WHERE listing_id = ? ORDER BY observed_at, rowid",
        (listing_id,),
    )


# As many as the assistant may show in one deck (`ui_tools.MAX_IDS` is this).
MAX_CARDS = 50


def cards(ids: list[str]) -> list[dict]:
    """The cards of these listings, in the order asked, unknown ids skipped —
    what the assistant's « Annonces à … » block draws."""
    ids = list(dict.fromkeys(ids))[:MAX_CARDS]
    if not ids:
        return []
    marks = ", ".join("?" for _ in ids)
    rows = query(f"SELECT {_columns()} FROM lbc.listings WHERE id IN ({marks}){cars.sql()}",  # nosec B608 — placeholders only
                 tuple(ids))
    scores = ranking.score_rows(rows)
    by_id = {r["id"]: r for r in rows}
    return [card(by_id[i], scores.get(i)) for i in ids if i in by_id]


def existing_ids(ids: list[str]) -> set[str]:
    """The ids among `ids` that are in the cache (the assistant may not show
    an ad it made up)."""
    if not ids:
        return set()
    marks = ", ".join("?" for _ in ids)
    rows = query(f"SELECT id FROM lbc.listings WHERE id IN ({marks}){cars.sql()}",  # nosec B608 — placeholders only
                 tuple(ids))
    return {r["id"] for r in rows}


def car_ids(ids: list[str]) -> set[str]:
    """The ids among `ids` that are car ads, whether or not cars are shown."""
    if not ids:
        return set()
    marks = ", ".join("?" for _ in ids)
    rows = query(f"SELECT id FROM lbc.listings WHERE kind = 'car' AND id IN ({marks})",  # nosec B608 — placeholders only
                 tuple(ids))
    return {r["id"] for r in rows}


def prices_now(ids: list[str]) -> dict[str, dict[str, Any]]:
    """id → its stored price and when it was last read (`last_seen_at`), for the
    ads a person kept with the price of that day. Straight from listings.db: the
    sidebar asks this on every page, and needs nothing from DVF. Read-only: it
    neither waits for a writer nor migrates the file."""
    if not ids or not store._DEFAULT_PATH.is_file():  # no ad stored yet
        return {}
    marks = ",".join("?" for _ in ids)
    sql = f"SELECT id, price, last_seen_at FROM listings WHERE id IN ({marks})"  # nosec B608 — placeholders only
    with store.reading(store._DEFAULT_PATH) as conn:
        # equivalent mutant: SQLite's rows read the names of their columns in any case
        return {r["id"]: dict(r) for r in conn.execute(sql, ids)}


def texts(ids: list[str]) -> dict[str, str]:
    """id → the ad's title and description, as one text: what a rent said to
    come from the ad is checked against (`listing_facts.verify_lots`)."""
    if not ids:
        return {}
    marks = ", ".join("?" for _ in ids)
    rows = query(f"SELECT id, title, description FROM lbc.listings WHERE id IN ({marks}){cars.sql()}",  # nosec B608 — placeholders only
                 tuple(ids))
    return {r["id"]: "\n".join(t for t in (r.get("title"), r.get("description")) if t)
            for r in rows}


def cut_short(ids: list[str]) -> set[str]:
    """Those of the ads `ids` whose whole text may not be stored."""
    from ..listing_facts import cut_short as short

    if not ids:
        return set()
    marks = ", ".join("?" for _ in ids)
    rows = query(f"SELECT id, description, {full_text_sql()} AS full_text FROM lbc.listings "  # nosec B608 — placeholders only
                 f"WHERE id IN ({marks})", tuple(ids))
    return {r["id"] for r in rows if short(r["description"], r["full_text"])}


INCOMPLETE = ("Notre base n'a peut-être que le début du texte de cette annonce : ce qui n'y est pas n'est pas "
              "absent de l'annonce. Si get_listing t'est proposé, lis sa page (listing.url) puis "
              "rappelle listing_facts, avant tout cash-flow ; sinon dis que l'annonce n'a été lue "
              "qu'en partie, et n'en conclus jamais qu'elle n'annonce pas de travaux.")

# The fields `listing_facts` answers with, beside the facts: enough to name
# the ad and read its quotes in their place.
FACTS_FIELDS = ("id", "site", "title", "url", "price", "surface", "rooms", "property_type", "dpe",
                "city", "zipcode", "insee_code", "furnished")


def facts(listing_id: str, part: int = 1) -> Optional[dict]:
    """Read the whole ad for rental facts, returning one part of its original text."""
    from ..listing_facts import cut_short as short, extract

    columns = ", ".join(FACTS_FIELDS[:-1])
    sql = f"SELECT {columns}, {furnished_sql()} AS furnished, {full_text_sql()} AS full_text, description FROM lbc.listings WHERE id = ?{cars.sql()}"  # nosec B608 — fixed columns
    rows = query(sql, (listing_id,))
    if not rows:
        return None
    row = rows[0]
    desc = row.pop("description") or ""
    incomplete = {"incomplete": INCOMPLETE} if short(desc, row.pop("full_text")) else {}
    row["furnished"] = as_bool(row["furnished"])
    parts = max(1, math.ceil(len(desc) / DESCRIPTION_CHARS))
    if not 1 <= part <= parts:
        return {"error": f"description : partie hors limites (1 à {parts})"}
    start = (part - 1) * DESCRIPTION_CHARS
    return {"listing": row, "description": desc[start:start + DESCRIPTION_CHARS],
            "part": part, "parts": parts, **incomplete,
            "facts": extract(row.get("title"), desc, dpe=row.get("dpe"))}
