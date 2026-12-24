"""Re-scrape canonical searches to keep the listings cache warm.

Cron-friendly: runs through a fixed list of (kind, brand/model, department)
combos and persists each result via `store.upsert_listings`. Marks no listing
as removed unless `--mark-missing` is given: the worker does that, from the
photos (`arpent/liveness.py`).

Typical schedule: twice a day (ops/arpent-refresh.timer). Cost ≈ N×pages ×
$0.0015 (Web Unlocker) or ≈ $0.015 (residential proxy).

Usage:
    python scripts/refresh_pool.py                # default search set
    python scripts/refresh_pool.py --pages 5      # broader sweep (default 2)
    python scripts/refresh_pool.py --config path  # JSON override
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import time
from pathlib import Path
from typing import Any, Optional

# Make `arpent` importable when run as a top-level script.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from arpent import cars, store  # noqa: E402
from arpent.adapters import registry  # noqa: E402
from arpent.filters import (  # noqa: E402
    listing_brand,
    listing_dpe,
    listing_fuel,
    listing_furnished,
    listing_gearbox,
    listing_mileage,
    listing_model,
    listing_rooms,
    listing_surface,
    listing_vehicle_type,
    listing_year,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
_log = logging.getLogger("refresh_pool")


# Canonical sweeps. Tune to your usage; cars are national-wide on LBC, but
# pinning a department keeps the cache geo-balanced so `detect_underpriced_*`
# can find local comparables for every search rather than only Paris.
#
# The car searches only run with ARPENT_CARS=1 (see `_without_cars`).
DEFAULT_SEARCHES: list[dict[str, Any]] = [
    # Electric mass-market — high demand, fast price moves.
    {"kind": "car", "brand": "Tesla"},
    {"kind": "car", "brand": "Renault", "model": "Zoe"},
    {"kind": "car", "brand": "Peugeot", "model": "e-208"},
    # Top ICE volume models — broad cohort, stable medians.
    {"kind": "car", "brand": "Peugeot", "model": "208"},
    {"kind": "car", "brand": "Renault", "model": "Clio"},
    {"kind": "car", "brand": "Citroen", "model": "C3"},
    {"kind": "car", "brand": "Dacia", "model": "Sandero"},
    # Premium — fewer listings, but high margin on bargains.
    {"kind": "car", "brand": "BMW", "model": "Serie 3"},
    {"kind": "car", "brand": "Audi", "model": "A3"},
    {"kind": "car", "brand": "Mercedes", "model": "Classe A"},

    # Real estate. Absent until now, which made the whole price-history feature
    # inert for property: `price_cuts` can only pair two observations of the
    # same listing, and nothing was ever re-observing one.
    #
    # Scoped to the departments actually being worked (74 Haute-Savoie, 01 Ain)
    # rather than nationally: a national page 1 is a random slice of France and
    # would re-observe almost nothing twice.
    #
    # Deliberately NOT split by property_type. leboncoin's HTML path cannot
    # filter on type — setting `real_estate_type` trips a GeeTest captcha (see
    # the note in adapters/leboncoin.py), so `property_type` is applied
    # post-fetch. Three typed searches over one department would therefore fetch
    # the identical page three times, pay three times, and each keep only its
    # own slice of the 35 ads. One untyped search per department costs a third
    # as much and stores every type it finds.
    {"kind": "for_sale", "department": "74"},
    {"kind": "for_sale", "department": "01"},
    # Rentals are the only measured basis for a yield, and the cache holds them
    # for exactly one department. Losing that series would cost more than it
    # costs to keep.
    {"kind": "for_rent", "department": "74"},
]


def _kind(search: dict[str, Any]) -> str:
    return search.get("kind") or "car"


def _without_cars(searches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The searches to run: car ones, a --config file's too, wait for ARPENT_CARS=1."""
    kept = [s for s in searches if not cars.hidden(_kind(s))]
    if len(kept) < len(searches):
        _log.info("cars are off (ARPENT_CARS): %d search(es) skipped", len(searches) - len(kept))
    return kept


async def _refresh_one(search: dict[str, Any], pages: int) -> dict:
    """Run a single canonical search and persist results.

    Returns counters {seen_ids: set, upserted: dict, errors: list}.
    """
    adapter = registry.get("leboncoin")
    kind = _kind(search)
    filters: dict[str, Any] = {"kind": kind}
    # `property_type` belongs here too: without it the real-estate sweeps below
    # silently lose their type and each one re-runs the same untyped search.
    for k in ("brand", "model", "city", "department", "zipcode", "fuel",
              "gearbox", "property_type"):
        if search.get(k):
            filters[k] = search[k]

    seen_ids: set[str] = set()
    items: list[tuple] = []
    errors: list[str] = []
    label = (
        f"{kind} {search.get('brand','*')} {search.get('model','*')} "
        f"dept={search.get('department','*')}"
    )

    for page in range(1, pages + 1):
        try:
            # auto: the unlocker answers first, so a page that lands is paid for
            # once, at the flat $0.0015. The residential proxy and the browser
            # are reached only on a miss. Unattended, that fallback is what keeps
            # a miss from becoming a lost page; a pinned unlocker would lose it.
            sr = await adapter.search(filters=filters, page=page, limit=35,
                                      backend="auto")
        except Exception as e:
            errors.append(f"page={page} {e}")
            _log.warning("[%s] page %d failed: %s", label, page, e)
            break

        if not sr.listings:
            _log.info("[%s] page %d empty — stopping pagination", label, page)
            break

        for lst in sr.listings:
            seen_ids.add(lst.id)
            extra = _extract(lst, kind)
            items.append((lst, extra))

        _log.info("[%s] page %d ok ads=%d (cum=%d)", label, page, len(sr.listings), len(seen_ids))

    upserted = {"inserted": 0, "updated": 0, "price_changed": 0}
    if items:
        upserted = await asyncio.to_thread(store.upsert_listings, items)
    return {"seen_ids": seen_ids, "upserted": upserted, "errors": errors, "label": label}


def _extract(lst, kind: str) -> dict:
    """Pre-extract typed fields so the store can index without re-parsing."""
    extra: dict[str, Any] = {"kind": kind}
    if kind == "car":
        extra.update({
            "brand": (listing_brand(lst) or "").upper() or None,
            "model": listing_model(lst),
            "year": listing_year(lst),
            "mileage_km": listing_mileage(lst),
            "fuel": listing_fuel(lst),
            "gearbox": listing_gearbox(lst),
            "vehicle_type": listing_vehicle_type(lst),
        })
    elif kind in ("for_sale", "for_rent"):
        extra.update({
            "surface": listing_surface(lst),
            "rooms": listing_rooms(lst),
            "dpe": listing_dpe(lst),
            "furnished": listing_furnished(lst),
        })
    return extra


def _load_config(path: Optional[str]) -> list[dict]:
    if not path:
        return DEFAULT_SEARCHES
    p = Path(path)
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"{path}: expected a JSON list of search dicts")
    return data


async def main_async(args) -> int:
    searches = _without_cars(_load_config(args.config))
    t0 = time.time()
    _log.info("starting refresh: %d searches, pages=%d", len(searches), args.pages)

    all_seen: dict[str, set[str]] = {}  # keyed by (kind, department or '*')
    total_up = {"inserted": 0, "updated": 0, "price_changed": 0}
    failures = 0

    for search in searches:
        try:
            r = await _refresh_one(search, pages=args.pages)
        except Exception as e:
            failures += 1
            _log.exception("search failed: %s — %s", search, e)
            continue
        bucket = f"{_kind(search)}|{search.get('department','*')}"
        all_seen.setdefault(bucket, set()).update(r["seen_ids"])
        for k in total_up:
            total_up[k] += r["upserted"][k]

    # Mark removals scoped to (kind, department) so we never flag listings
    # outside the sweep — that would corrupt cohorts for other searches.
    if args.mark_missing:
        removed_total = 0
        for bucket, seen in all_seen.items():
            kind, dept = bucket.split("|")
            dept_arg = dept if dept != "*" else None
            n = await asyncio.to_thread(
                store.mark_missing, seen,
                kind=kind, department=dept_arg, older_than_hours=args.stale_hours,
            )
            removed_total += n
            _log.info("marked removed: bucket=%s n=%d", bucket, n)
        _log.info("total removed: %d", removed_total)

    elapsed = time.time() - t0
    final = await asyncio.to_thread(store.stats)
    _log.info(
        "done in %.1fs — upserts=%s failures=%d active=%d kinds=%s",
        elapsed, total_up, failures, final["total_active"], final["by_kind"],
    )

    # Close the warm browser pool cleanly so the asyncio loop exit doesn't
    # complain about the orphan Chromium subprocess transport.
    try:
        from arpent.browser import get_pool
        await get_pool().stop()
    except Exception:
        pass

    return 0 if failures == 0 else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="Refresh the listings cache.")
    ap.add_argument("--pages", type=int, default=2,
                    help="pages per search (default 2 ≈ 70 ads/search)")
    ap.add_argument("--config", type=str, default=None,
                    help="path to a JSON list of search dicts (overrides defaults)")
    # Off by default. This sweep reads 2 pages (~70 ads) per search, against
    # 11 553 active for_sale rows in a single department — absence from it is no
    # evidence at all, and with the old default of True the first scheduled run
    # would have marked ~11 340 of them removed. `store.mark_missing` now
    # refuses a mass-marking on its own, but a scheduled job should not be
    # asking for one in the first place. Turn it on only with enough --pages to
    # enumerate each search's scope.
    ap.add_argument("--mark-missing", action="store_true", default=False,
                    help="flag listings absent from the sweep as removed — only "
                         "sound if this sweep enumerated its whole scope")
    ap.add_argument("--no-mark-missing", dest="mark_missing", action="store_false")
    ap.add_argument("--stale-hours", type=int, default=12,
                    help="last_seen_at threshold below which a missing listing is flagged")
    args = ap.parse_args()
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    sys.exit(main())
