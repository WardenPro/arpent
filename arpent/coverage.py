"""« Votre ville est-elle suivie ? » — the proof, commune by commune.

People will not pay for a site that may miss half of their town's ads, and it
does miss some: only what somebody follows or searched is read. This module
says how well one commune is read, from what the readings left behind, for the
map's commune panel and the explorer:

- its active ads, by site, and those that appeared in the last week;
- when anything there was last read: an ad seen again (`last_seen_at`), or a
  search of the town that found nothing (`area_sweeps`);
- the last time the whole of it was read, and how many ads the site announced;
- how long after they went online its recent ads were seen (`posted_at`);
- what its prices can be compared with: DVF sales, or a year of rents.

`status` is `followed` when the whole commune was read in the last
`FULL_READ_DAYS` and something of it in the last `FRESH_HOURS`; `none` when
there is no ad and no reading; else `partial`, and `missing` says which half is.

**It under-claims on purpose.** A reading counts only when it surely covered the
commune: its department read to the end, its one postcode, or its name when no
town elsewhere bears it. A search with a filter, a circle, or one postcode of a
town that has several proves nothing here, and is ignored.

Read-only and offline.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Literal, Optional

from . import insee
from .commune_names import usual
from .duck import commune_key, commune_match, has_listing_column, query

DAY = 86400
FULL_READ_DAYS = 30
FRESH_HOURS = 48
NEW_DAYS = 7
DELAY_DAYS = 30  # the ads the delay is measured on: posted since
MIN_DELAYS = 5  # under this many, a median is one ad's luck
RENT_DAYS = 365

SITES = {"leboncoin": "Leboncoin", "seloger": "SeLoger"}
CAVEAT = ("le suivi est mesuré sur Leboncoin : les annonces publiées seulement ailleurs "
          "(agences, autres sites) ne sont pas toutes ici")

Kind = Literal["for_sale", "for_rent"]


@dataclass(frozen=True)
class Commune:
    """One commune, and what a reading must have covered to have covered it."""

    name: str
    codes: frozenset[str]  # INSEE; several for a name borne by several communes
    where: str  # its ads, over lbc.listings
    params: tuple[str, ...]


def _codes_of(name: str) -> frozenset[str]:
    """Every commune of that name, wherever it is (Paris: its arrondissements)."""
    index = insee.index()
    wanted = insee.normalize_name(name)
    return frozenset(code for (_, known), codes in (index.by_dept_name if index else {}).items()
                     if known == wanted for code in codes)


def _postcodes(codes: frozenset[str]) -> set[str]:
    index = insee.index()
    return {cp for cp, communes in (index.by_postcode if index else {}).items()
            if codes & communes.keys()}


def by_name(city: str) -> Commune:
    """The town as the explorer's `city` filter reads it."""
    # equivalent mutant: SQL column names are case-insensitive
    return Commune(city, _codes_of(city), commune_match("city"), (commune_key(city),) * 2)


def by_code(code: str) -> Commune:
    # equivalent mutant: SQL keywords and column names are case-insensitive
    # equivalent mutant: DuckDB ignores identifier case
    grid, town = usual("commune"), usual("city")
    rows = query(f"SELECT {grid} AS name FROM dvf_h3 WHERE code_commune = ?", (code,))  # nosec B608
    name = rows[0]["name"] or query(
        # equivalent mutant: SQL keywords and column names are case-insensitive
        f"SELECT {town} AS name FROM lbc.listings WHERE insee_code = ?",  # nosec B608
        (code,))[0]["name"]
    # equivalent mutant: SQL keywords and column names are case-insensitive
    return Commune(name or code, frozenset({code}), "insee_code = ?", (code,))


# ------------------------------------------------------------- readings

def _readings(commune: Commune, kind: Kind) -> list[dict[str, Any]]:
    """The unfiltered searches that surely covered the commune, whole or its newest ads."""
    named = insee.normalize_name(commune.name)
    departments = {insee.department_of(code) for code in commune.codes}
    postcodes = _postcodes(commune.codes)
    # Two towns of one name are in two departments (Saint-Denis): a search of the
    # name may have read the other one. Paris and its arrondissements are in one.
    one_town = len({insee.department_of(code) for code in _codes_of(commune.name)}) <= 1

    def covered(row: dict[str, Any]) -> bool:
        if row["area_kind"] == "department":
            return departments == {row["area_value"]}
        if row["area_kind"] == "zipcode":
            return postcodes == {row["area_value"]}
        return one_town and insee.normalize_name(row["area_value"]) == named

    # `*`: the site opens the file read-only, maybe before another program has
    # added `full_at` (store.py, v12).
    rows = query(
        # equivalent mutant: SQL keywords and column names are case-insensitive
        "SELECT * FROM lbc.area_sweeps WHERE site = 'leboncoin' AND kind = ? "
        # equivalent mutant: SQL keywords and column names are case-insensitive
        "AND scope = '{}' AND query = '' AND area_kind IN ('department', 'zipcode', 'city')",
        (kind,))
    return [r for r in rows if covered(r)]


def _full_read(readings: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """The newest reading that saw every ad of its area."""
    whole = [r for r in readings if r.get("full_at") is not None]
    if not whole:
        return None
    last = max(whole, key=lambda r: float(r["full_at"]))
    return {"at": int(last["full_at"]), "area": last["area_kind"],
            "area_value": last["area_value"], "read": last["full_scanned"],
            "announced": last["full_total"]}


# ------------------------------------------------------------------ ads

# B608 below: `where` is one of the two fixed fragments of `by_name` and
# `by_code`, every value is bound.
def _ads(commune: Commune, kind: Kind, now: int) -> list[dict[str, Any]]:
    return query(
        f"""SELECT site, count(*) FILTER (WHERE removed_at IS NULL) AS ads,
                   count(*) FILTER (WHERE removed_at IS NULL AND first_seen_at >= ?) AS recent,
                   count(*) FILTER (WHERE last_seen_at >= ? AND price > 0 AND surface > 0) AS year,
                   max(last_seen_at) AS seen_at
            FROM lbc.listings WHERE kind = ? AND {commune.where}
            GROUP BY site ORDER BY ads DESC, site""",  # nosec B608
        (now - NEW_DAYS * DAY, now - RENT_DAYS * DAY, kind, *commune.params))


def _delay_hours(commune: Commune, kind: Kind, now: int) -> Optional[float]:
    if not has_listing_column("posted_at"):
        return None
    row = query(
        f"""SELECT count(*) AS n, median(greatest(first_seen_at - posted_at, 0)) AS seconds
            FROM lbc.listings WHERE kind = ? AND posted_at >= ? AND {commune.where}""",  # nosec B608
        (kind, now - DELAY_DAYS * DAY, *commune.params))[0]
    return round(row["seconds"] / 3600, 1) if row["n"] >= MIN_DELAYS else None


def _sales(codes: frozenset[str]) -> int:
    # equivalent mutant: SQL keywords and column names are case-insensitive
    return int(query("SELECT coalesce(sum(n), 0) AS n FROM dvf_h3 "
                     # equivalent mutant: SQL keywords and column names are case-insensitive
                     "WHERE res = 8 AND code_commune IN (SELECT unnest(?))",
                     (sorted(codes),))[0]["n"])


# ---------------------------------------------------------------- answer

def of(commune: Commune, kind: Kind = "for_sale", now: Optional[int] = None) -> dict[str, Any]:
    at = int(time.time()) if now is None else now
    sites = _ads(commune, kind, at)
    readings = _readings(commune, kind)
    full = _full_read(readings)
    # The first page of a department says nothing of one of its communes: such a
    # reading counts only for the day it was whole.
    seen = [int(s["seen_at"]) for s in sites] + [
        int(r["swept_at"]) for r in readings if r["area_kind"] != "department"]
    seen += [full["at"]] if full else []
    read_at = max(seen, default=None)
    ads = sum(int(s["ads"]) for s in sites)

    missing = []
    if full is None or full["at"] < at - FULL_READ_DAYS * DAY:
        missing.append("full_read")
    if read_at is None or read_at < at - FRESH_HOURS * 3600:
        missing.append("fresh")
    known = ads > 0 or (read_at is not None and read_at >= at - FULL_READ_DAYS * DAY)
    status = "none" if not known else "partial" if missing else "followed"
    return {
        "name": commune.name, "kind": kind, "status": status, "missing": missing,
        "ads": ads, "new_ads": sum(int(s["recent"]) for s in sites),
        "sources": [{"site": s["site"], "label": SITES.get(s["site"], s["site"]),
                     "ads": int(s["ads"])} for s in sites if s["ads"]],
        "read_at": read_at, "full_read": full, "delay_hours": _delay_hours(commune, kind, at),
        "comparables": (_sales(commune.codes) if kind == "for_sale"
                        else sum(int(s["year"]) for s in sites)),
        "caveats": [CAVEAT],
    }
