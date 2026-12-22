"""Bulk one-shot scrape of a brand/model on LBC into the local cache.

Used to seed the cache with a full make/model footprint before running
`detect_underpriced_cars` so the cohort is large enough for high-confidence
medians.

Conservative defaults: backend=auto (the unlocker answers first, the cheapest
page that lands; the proxy and the browser only on a miss), max_pages caps
the spend, stops early on empty/duplicate pages.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Load .env (BRD_TOKEN etc.) before importing the scraper modules so the
# adapters see the credentials. Same minimal loader as `arpent.server`.
import os  # noqa: E402

for _cand in (Path.cwd() / ".env", Path(__file__).resolve().parent.parent / ".env"):
    if _cand.is_file():
        for _raw in _cand.read_text().splitlines():
            _line = _raw.strip()
            if not _line or _line.startswith("#") or "=" not in _line:
                continue
            _k, _, _v = _line.partition("=")
            _key = _k.strip()
            _val = _v.strip().strip('"').strip("'")
            if not os.environ.get(_key):
                os.environ[_key] = _val
        break

from arpent import cars, store  # noqa: E402
from arpent.adapters import registry  # noqa: E402
from arpent.filters import (  # noqa: E402
    listing_brand,
    listing_fuel,
    listing_gearbox,
    listing_mileage,
    listing_model,
    listing_vehicle_type,
    listing_year,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")
_log = logging.getLogger("bulk_scrape")


async def main_async(args) -> int:
    adapter = registry.get("leboncoin")
    filters: dict[str, Any] = {"kind": "car", "brand": args.brand}
    if args.model:        filters["model"] = args.model
    if args.year_min:     filters["year_min"] = args.year_min
    if args.fuel:         filters["fuel"] = args.fuel
    if args.price_max:    filters["price_max"] = args.price_max
    if args.price_min:    filters["price_min"] = args.price_min

    seen_ids: set[str] = set()
    total_inserted = total_updated = total_changed = 0
    empty_streak = 0
    fail_streak = 0
    t0 = time.time()

    for page in range(args.start_page, args.start_page + args.max_pages):
        try:
            sr = await adapter.search(
                filters=filters, page=page, limit=35, backend=args.backend,
            )
            fail_streak = 0
        except Exception as e:
            fail_streak += 1
            _log.warning("page %d: %s (fail_streak=%d)", page, e, fail_streak)
            if fail_streak >= args.max_failures:
                _log.warning("too many consecutive failures (%d) — stopping", fail_streak)
                break
            continue

        if not sr.listings:
            empty_streak += 1
            _log.info("page %d: empty (streak=%d)", page, empty_streak)
            if empty_streak >= 2:
                _log.info("two consecutive empty pages — done.")
                break
            continue
        empty_streak = 0

        # Pre-extract typed fields once, then bulk upsert.
        items: list[tuple] = []
        new_on_page = 0
        for lst in sr.listings:
            if lst.id in seen_ids:
                continue
            seen_ids.add(lst.id)
            new_on_page += 1
            items.append((lst, {
                "kind": "car",
                "brand": (listing_brand(lst) or args.brand).upper(),
                "model": listing_model(lst) or (args.model.upper() if args.model else None),
                "year": listing_year(lst),
                "mileage_km": listing_mileage(lst),
                "fuel": listing_fuel(lst),
                "gearbox": listing_gearbox(lst),
                # Omitting this left vehicle_type NULL on every car this script
                # wrote, while the sweeper filled it — same DB, two shapes.
                "vehicle_type": listing_vehicle_type(lst),
            }))
        if items:
            r = await asyncio.to_thread(store.upsert_listings, items)
            total_inserted += r["inserted"]
            total_updated += r["updated"]
            total_changed += r["price_changed"]

        _log.info(
            "page %2d ok new=%d  cum_seen=%d  inserted=%d  updated=%d  reported_total=%s",
            page, new_on_page, len(seen_ids),
            total_inserted, total_updated, sr.total,
        )

        # Stop when we've covered the reported total.
        if sr.total and len(seen_ids) >= sr.total:
            _log.info("covered reported total (%d) — done.", sr.total)
            break

        # Stop when a page returns no NEW ids (pagination loop / dedup wall).
        if new_on_page == 0:
            _log.info("page %d returned only duplicates — done.", page)
            break

    elapsed = time.time() - t0
    final = await asyncio.to_thread(store.stats)
    _log.info(
        "FINISHED in %.1fs — seen=%d inserted=%d updated=%d price_changed=%d  "
        "DB active=%d",
        elapsed, len(seen_ids), total_inserted, total_updated, total_changed,
        final["total_active"],
    )

    # Clean up the warm browser if backend chains hit it.
    try:
        from arpent.browser import get_pool
        await get_pool().stop()
    except Exception:
        pass

    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="One-shot bulk scrape into the cache.")
    ap.add_argument("--brand", required=True)
    ap.add_argument("--model", default=None)
    ap.add_argument("--year-min", type=int, default=None)
    ap.add_argument("--fuel", default=None,
                    help="essence|diesel|electrique|hybride|hybride rechargeable|gpl")
    ap.add_argument("--price-max", type=float, default=None)
    ap.add_argument("--price-min", type=float, default=None)
    ap.add_argument("--max-pages", type=int, default=60,
                    help="hard cap on pagination (safety/budget)")
    ap.add_argument("--start-page", type=int, default=1,
                    help="resume from this page (useful after a timeout)")
    ap.add_argument("--max-failures", type=int, default=4,
                    help="stop after N consecutive page fetch failures")
    ap.add_argument("--backend", default="auto",
                    choices=["auto", "proxy", "unlocker", "browser"],
                    help="auto (default): unlocker first (cheapest, ~$0.0015/req), "
                         "then proxy, then browser, each only on a miss")
    args = ap.parse_args()
    if not cars.enabled():  # this script only fetches cars
        ap.error(cars.REFUSED)
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    sys.exit(main())
