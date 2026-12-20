"""Exhaustive area sweep: every leboncoin listing of one kind in one department.

Why this is not just "loop over pages":

1. **A deep page is refused unless you walked to it.** Asked cold — a fresh
   session per page, which is what the fetch path does today — a department
   search gives up its first page and refuses page 10 onward (DataDome 403,
   or 502 through Web Unlocker). Asked the way a browser produces it, one
   session throughout with the Referer chained, the same band reads p1 to p18
   before leboncoin answers 429. Either way a department of 13 000 listings
   cannot be swept with one query: it has to be cut into slices each shallow
   enough to stay inside `DEPTH_CAP`. We cut on **price**, because it is the only
   filter leboncoin accepts in the URL without DataDome answering with a
   GeeTest captcha (see the NOTE in `leboncoin._build_url`). The cut is
   adaptive: probe a band, read its `total`, split it in two while it is over
   the cap. A band that is still over the cap after `MAX_SPLIT_DEPTH` splits
   is swept as deep as it goes and reported as truncated rather than silently
   short.

2. **Pages come back empty when a tier is walled.** The unlocker leads and the
   residential proxy is reached only on a miss, but that pool degrades under
   sustained load too (measured on one afternoon: ~50-70 % of pages usable at
   first, 0/20 after ~150 requests through one zone). So the sweep paces itself,
   counts every page that no tier served as a gap, and stops rather than
   burning credit on a wall.

3. **It therefore has to be resumable.** Progress is checkpointed per
   (slice, page) to a JSON file, so a stopped sweep resumes where it left off
   instead of re-paying for what it already has. Re-running a finished sweep
   is a cheap no-op; delete the checkpoint to force a full re-scrape.

Fetching itself is *not* reimplemented here: `backend="auto"` in the adapter
chains Web Unlocker → residential proxy (3 attempts on fresh exit IPs) → local
browser, each tier reached only on a miss of the one before (see
`adapters.leboncoin._fetch_page`). The sweep asks only for pages inside the
count it has read, so an empty answer there is a miss the chain has already
escalated, and the sweep counts it as a gap.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .. import budget, freshness, paths, store
from ..adapters.leboncoin import LeboncoinAdapter
from ..filters import (
    SearchFilters,
    listing_brand,
    listing_dpe,
    listing_fuel,
    listing_gearbox,
    listing_mileage,
    listing_model,
    listing_property_type,
    listing_rooms,
    listing_surface,
    listing_vehicle_type,
    listing_year,
)
from ..schemas import Listing

log = logging.getLogger(__name__)

# One SSR search page holds 40 ads.
PAGE_SIZE = 40
# How deep we are willing to ask for a page, expressed in ads. NOT leboncoin's
# own pagination limit — that turned out to be the wrong model entirely.
#
# Measured 28/07/2026, one band (300-399 k€, 2 394 ads announced):
#   * asked cold, one fresh session per page, as this sweep does: p1 fine,
#     p10/p12/p15/p18/p22 all refused (403 DataDome, or 502 via Web Unlocker).
#   * asked as a browser does — homepage first for the cookie, then contiguous
#     p1→p2→…, Referer chained, one session throughout: p1 to p18 all fine,
#     35-40 ads each, then HTTP 429 (a quota, not a block).
#
# So depth is not refused, *arriving* at depth without a session is. The old
# value of 4 000 (100 pages) came from a session that had walked there and it
# planned 60 pages per band, of which ~25 landed; the rest became the 5 800-ad
# hole in Haute-Savoie. Until the fetch path can walk (one session per band,
# warmed, Referer chained) the honest fix is to never ask deep: 320 ads is
# 8 pages, inside what a cold Web Unlocker request has actually delivered.
# Raise it only together with a walking fetch path.
DEPTH_CAP = 320
# A band is split at most this many times. 2^6 = 64 bands is already finer
# than the price resolution of the market; past that the cap is not the
# problem and something else is (a single price point with 4 000 ads).
MAX_SPLIT_DEPTH = 6

# Opening cut. Chosen so the busy part of the French market (100-400 k€) is
# already in narrow bands before any adaptive splitting happens. `None` = open
# ended. Bands are [lo, hi) except the last, which is [lo, ∞).
SEED_EDGES: tuple[Optional[int], ...] = (
    0, 50_000, 100_000, 150_000, 200_000, 250_000,
    300_000, 400_000, 500_000, 750_000, 1_000_000, None,
)

# Cars need their own cut: the whole market fits inside the *first* property
# band. Probed 10/08/2026 on department 57 (15 334 ads, the band totals sum to
# exactly that, so the price partition is exhaustive):
#
#   0-1k 170 | 1-2k 460 | 2-3k 669 | 3-5k 1 433 | 5-7.5k 1 425 | 7.5-10k 1 519
#   10-15k 2 305 | 15-20k 2 134 | 20-30k 2 657 | 30-50k 1 872 | 50k+ 690
#
# With SEED_EDGES that is 14 644 ads in one band; MAX_SPLIT_DEPTH halvings only
# get it to 781 €-wide slices holding ~230 on average but well over DEPTH_CAP
# around the round prices (9 990, 10 990…), so those slices truncate. With the
# edges below the densest seed band is 2 657 and splitting takes it to ~42.
SEED_EDGES_CAR: tuple[Optional[int], ...] = (
    0, 1_000, 2_000, 3_000, 5_000, 7_500, 10_000,
    15_000, 20_000, 30_000, 50_000, None,
)

CHECKPOINT_DIR = paths.data_home()

# Pages between checkpoint writes. The file is rewritten whole, so saving on
# every page is quadratic on a long sweep; a crash costs at most this many
# pages of re-scraping (~$0.06), which is cheaper than the I/O.
SAVE_EVERY = 20


@dataclass
class Band:
    """One price slice of the sweep."""
    lo: Optional[int]
    hi: Optional[int]
    total: Optional[int] = None      # ads leboncoin claims for this band
    depth: int = 0                   # how many times it was split to get here

    @property
    def key(self) -> str:
        return f"{self.lo if self.lo is not None else ''}-{self.hi if self.hi is not None else ''}"

    def filters(self, base: dict) -> SearchFilters:
        f = dict(base)
        if self.lo is not None:
            f["price_min"] = self.lo
        if self.hi is not None:
            f["price_max"] = self.hi - 1     # leboncoin's price range is inclusive
        return SearchFilters(**f)

    def split(self) -> Optional[tuple[Band, Band]]:
        """Cut in two. Returns None when there is nothing left to cut."""
        if self.depth >= MAX_SPLIT_DEPTH:
            return None
        lo = self.lo or 0
        if self.hi is None:
            # Open-ended top band: push the edge up instead of halving to
            # infinity. Doubling converges on the few very expensive ads.
            mid = max(lo * 2, lo + 100_000)
        else:
            mid = (lo + self.hi) // 2
            if mid <= lo or mid >= self.hi:
                return None              # band is one euro wide, cannot cut
        d = self.depth + 1
        return Band(self.lo, mid, depth=d), Band(mid, self.hi, depth=d)


@dataclass
class Progress:
    """Checkpoint: which (band, page) pairs are already in the database."""
    path: Path
    done: set[str] = field(default_factory=set)
    ads: int = 0
    inserted: int = 0
    updated: int = 0

    @classmethod
    def load(cls, path: Path) -> Progress:
        try:
            raw = json.loads(path.read_text())
            return cls(path, set(raw.get("done", [])), raw.get("ads", 0),
                       raw.get("inserted", 0), raw.get("updated", 0))
        except (OSError, ValueError):
            return cls(path)

    def save(self) -> None:
        # A lost checkpoint costs money (re-scraping), so write it atomically:
        # a sweep killed mid-write must not come back to a truncated file.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({
            "done": sorted(self.done), "ads": self.ads,
            "inserted": self.inserted, "updated": self.updated,
        }))
        tmp.replace(self.path)


def _extra(listing: Listing, kind: str, department: str) -> dict:
    """Typed fields for `store.upsert_listings`, same shape the MCP tool sends.

    The store never re-parses a Listing, so anything not put here stays NULL
    and the listing is invisible to the map's scoring (which needs surface).

    Which fields matter depends on the kind, and getting that wrong is silent:
    a `--kind car` sweep used to record only the real-estate set, so every car
    it swept landed with brand/year/mileage_km NULL — and `query_cohort_cars`
    requires year AND mileage_km, so none of them ever joined a cohort. The
    sweep reported thousands of rows inserted while `detect_underpriced_cars`
    kept falling back to its self-pool.
    """
    base = {"kind": kind, "department": department}
    if kind == "car":
        brand = listing_brand(listing)
        model = listing_model(listing)
        return {
            **base,
            # Brand is upper-cased to match what `search` and the scripts
            # write; the cohort query folds both sides anyway.
            "brand": brand.upper() if brand else None,
            "model": model.upper() if model else None,
            "year": listing_year(listing),
            "mileage_km": listing_mileage(listing),
            "fuel": listing_fuel(listing),
            "gearbox": listing_gearbox(listing),
            "vehicle_type": listing_vehicle_type(listing),
        }
    return {
        **base,
        "property_type": listing_property_type(listing),
        "surface": listing_surface(listing),
        "rooms": listing_rooms(listing),
        "dpe": listing_dpe(listing),
    }


class Sweeper:
    def __init__(
        self,
        *,
        department: str,
        kind: str = "for_sale",
        backend: str = "auto",
        concurrency: int = 3,
        pause: float = 1.5,
        max_empty_streak: int = 8,
        checkpoint: Optional[Path] = None,
    ):
        self.department = department
        self.kind = kind
        self.backend = backend
        self.pause = pause
        self.max_empty_streak = max_empty_streak
        self.adapter = LeboncoinAdapter()
        self.sem = asyncio.Semaphore(concurrency)
        self.base = {"kind": kind, "department": department}
        self.progress = Progress.load(
            checkpoint or CHECKPOINT_DIR / f"sweep-leboncoin-{kind}-{department}.json"
        )
        # A run resumed from a checkpoint read part of the department earlier,
        # possibly days ago: it is not recorded as a fresh sweep (see run()).
        self.resumed = bool(self.progress.done)
        self.stopped: Optional[str] = None
        self.truncated: list[str] = []
        self.failed: list[str] = []
        # Every page fetched in this run, by the tier that served it. `failed`
        # is a page no tier answered with ads, after the whole chain.
        self.served: dict[str, int] = {"unlocker": 0, "proxy": 0, "browser": 0, "failed": 0}
        # Pages answered past the last ad: the count dropped during the sweep.
        self.past_end = 0
        self._since_save = 0

    def _checkpoint(self, force: bool = False) -> None:
        self._since_save += 1
        if force or self._since_save >= SAVE_EVERY:
            self._since_save = 0
            self.progress.save()

    # ---------------------------------------------------------------- fetch

    async def _page(
        self, band: Band, page: int,
    ) -> tuple[list[Listing], Optional[int], Optional[str]]:
        """One search page. `max_pages=1` is the point: the public `search()`
        walks forward until it has `limit` matches, which would re-fetch pages
        the sweep is about to ask for itself and pay twice for them.

        Returns `(listings, total, tier)`. `tier` is the backend that answered,
        `miss` when the whole chain gave nothing usable, or None when the spend
        ceiling stopped the sweep before this page was asked for."""
        async with self.sem:
            if self.stopped:
                return [], None, None
            served: list[str] = []
            try:
                res = await self.adapter._search_with(
                    query=None, filters=band.filters(self.base), start_page=page,
                    limit=PAGE_SIZE, backend=self.backend, max_pages=1,
                    served=served,
                )
            except budget.BudgetExceeded as e:
                self.stopped = f"plafond de dépense atteint ({e})"
                return [], None, None
            except Exception as e:
                # Every tier raised (or the pinned one did): a failure of the
                # chain, not of the unlocker alone.
                log.warning("band %s page %d failed: %s: %s", band.key, page,
                            type(e).__name__, e)
                return [], None, "miss"
            await asyncio.sleep(random.uniform(self.pause, self.pause * 2))
            tier = served[-1] if served else "miss"
            # The whole page, even the ads the band's price bounds rejected
            # (no price, a price edited since): it was paid for whole.
            listings = res.everything_read()
            if listings:
                log.info("band %s page %d served by %s (%d ads)",
                         band.key, page, tier, len(listings))
            return listings, res.total, tier

    def _tally(self, tier: Optional[str]) -> None:
        """Count one fetched page under the backend that served it, or as failed."""
        self.served[tier if tier in ("unlocker", "proxy", "browser") else "failed"] += 1

    def _store(self, listings: list[Listing]) -> None:
        if not listings:
            return
        stats = store.upsert_listings(
            (l, _extra(l, self.kind, self.department)) for l in listings
        )
        self.progress.ads += len(listings)
        self.progress.inserted += stats["inserted"]
        self.progress.updated += stats["updated"]

    # ----------------------------------------------------------------- plan

    async def plan(self) -> list[Band]:
        """Probe the seed bands, splitting any that cannot be paginated fully.

        Each probe is a real page-1 fetch, so its listings are kept — planning
        is not a tax, it is the first page of every band.
        """
        edges = SEED_EDGES_CAR if self.kind == "car" else SEED_EDGES
        queue = [Band(lo, hi) for lo, hi in zip(edges, edges[1:], strict=False)]
        bands: list[Band] = []
        while queue:
            band = queue.pop(0)
            listings, total, tier = await self._page(band, 1)
            if self.stopped:
                break
            self._store(listings)
            if total is None or tier == "miss":
                # No count, or no answer the chain accepted: the band's size is
                # unknown, so it is neither swept nor checkpointed. Read as "empty", it
                # would vanish from the report and the run would still say
                # complete; counted as failed, a rerun probes it again.
                self._tally("miss")
                self.failed.append(f"{band.key}:1")
                log.warning("band %s: page 1 unusable (total=%s, ads=%d) — "
                            "not swept, rerun to retry it", band.key, total, len(listings))
                self._checkpoint()
                continue
            self._tally(tier)
            self.progress.done.add(f"{band.key}:1")
            band.total = total
            if band.total > DEPTH_CAP:
                halves = band.split()
                if halves:
                    log.info("band %s: %d ads > cap, splitting", band.key, band.total)
                    queue[:0] = list(halves)
                    continue
                self.truncated.append(band.key)
                log.warning("band %s: %d ads and cannot be split further — "
                            "only the first %d will be reachable",
                            band.key, band.total, DEPTH_CAP)
            if band.total:
                bands.append(band)
            self._checkpoint()
        self._checkpoint(force=True)
        return bands

    # ---------------------------------------------------------------- sweep

    async def _band_pages(self, band: Band) -> None:
        last = min(band.total or 0, DEPTH_CAP)
        pages = range(2, (last + PAGE_SIZE - 1) // PAGE_SIZE + 1)
        # Per band, not global: bands run concurrently, so a global counter
        # would read one unlucky page in each of eight bands as "the site is
        # blocking" and abandon a sweep that is merely patchy. A band that
        # really is walled gives up on its own, and if the whole site is down
        # every band gives up in turn — same outcome, no false positive.
        streak = 0
        for page in pages:
            if self.stopped:
                return
            key = f"{band.key}:{page}"
            if key in self.progress.done:
                continue
            # Inside the announced count: the chain has already judged an empty
            # answer here a miss (see `_is_hit`), so the gap is counted below.
            listings, _, tier = await self._page(band, page)
            if tier is None:            # ceiling reached before the page was asked for
                return
            if listings:
                self._tally(tier)
                streak = 0
                self._store(listings)
                self.progress.done.add(key)
            elif tier != "miss":
                # An empty answer the chain accepted: the page starts past the
                # last ad. The announced count dropped while the sweep ran (ads
                # were removed since the probe), so the page is complete, not a
                # gap. It is checkpointed, so a rerun does not ask for it again,
                # and counted under the tier that gave it, apart from the gaps.
                self._tally(tier)
                self.past_end += 1
                streak = 0
                self.progress.done.add(key)
            else:
                # Empty means every tier failed (proxy retries, unlocker,
                # browser). The page is NOT checkpointed, so the next run
                # retries it — but the report has to say the gap exists, or a
                # sweep that finished 96 ads short reads as complete.
                self._tally("miss")
                self.failed.append(key)
                streak += 1
                if streak >= self.max_empty_streak:
                    log.warning("band %s: %d empty pages in a row from page %d "
                                "— abandoning it, rerun to pick it up",
                                band.key, streak, page)
                    self.failed.extend(f"{band.key}:{p}" for p in pages if p > page)
                    self._checkpoint(force=True)
                    return
            self._checkpoint()

    async def run(self) -> dict:
        t0 = time.monotonic()
        spend0 = budget.spent_usd()
        bands = await self.plan()
        log.info("plan: %d bands, %d ads announced",
                 len(bands), sum(b.total or 0 for b in bands))
        await asyncio.gather(*(self._band_pages(b) for b in bands))
        self._checkpoint(force=True)
        complete = not self.stopped and not self.failed and not self.truncated
        # The sweep is what lets `search` answer this department's searches
        # from the store for the next few days (freshness.py). A stopped or
        # partial sweep is recorded too, as partial: it can still answer a
        # search the stored ads are enough to fill. A resumed run is not: the
        # pages its checkpoint skipped were read at some earlier date.
        if self.progress.ads and not self.resumed:
            try:
                freshness.record_department_sweep(
                    site=LeboncoinAdapter.id, kind=self.kind, department=self.department,
                    announced=sum(b.total or 0 for b in bands),
                    seen=self.progress.ads, complete=complete,
                )
            except Exception as e:  # bookkeeping must never fail a paid sweep
                log.warning("could not record the sweep of %s: %s", self.department, e)
        return {
            "department": self.department,
            "kind": self.kind,
            "bands": len(bands),
            "announced": sum(b.total or 0 for b in bands),
            "ads_seen": self.progress.ads,
            "inserted": self.progress.inserted,
            "updated": self.progress.updated,
            "pages_done": len(self.progress.done),
            # Pages no tier could fetch. They are not checkpointed, so another
            # run picks them up; until then the department is short by up to
            # 40 ads each.
            "pages_failed": len(self.failed),
            # Pages fetched in this run (planning probes included) by the tier
            # that served them: unlocker, proxy, browser — or `failed`, which no
            # tier answered. Measures the throughput each tier really delivers.
            "pages_by_backend": dict(self.served),
            # Pages past the last ad, answered rather than missing: a band whose
            # count shrank mid-sweep. Counted in pages_by_backend, never a gap.
            "pages_past_end": self.past_end,
            "complete": complete,
            "truncated_bands": self.truncated,
            "stopped": self.stopped,
            "usd": round(budget.spent_usd() - spend0, 4),
            "elapsed_s": round(time.monotonic() - t0),
            "checkpoint": str(self.progress.path),
        }


async def sweep(department: str, **kw) -> dict:
    """Index every leboncoin listing of one kind in one department."""
    return await Sweeper(department=department, **kw).run()
