"""Is a cached ad still online? Asked of its photos, for free.

The ad pages and leboncoin's API sit behind DataDome, so asking them costs a
Web Unlocker request (0,0015 $) or proxy bytes for each ad. The photos do not:
`img.leboncoin.fr` is a plain CloudFront, which answers a HEAD from any IP in
a few milliseconds, 404 for a photo it no longer has. No BrightData, no
browser — this module imports neither, so it cannot spend.

What a photo says, and what it does not
---------------------------------------
A photo that is still served proves nothing either way: leboncoin may keep the
files a while after the ad is gone. A photo that is gone is the signal. So:

- **present** — at least one photo answered 200. The ad is not marked anything.
- **missing** — every photo asked answered 404/410. One vote that it is gone.
- **unknown** — anything else (403, 429, 5xx, a timeout, a redirect). No vote.

An ad is marked removed after `VOTES` missing checks in a row, the first and
the last at least `MIN_GAP_H` apart, with no sighting in between: a search
that sees the ad again resets the votes (store.upsert_listings). `removed_at`
is then the first missing check, `gone_since`: the earliest we know it was
gone, which is what the time on market (`store.days_online`) needs.

Only ads no search has seen for `STALE_DAYS` are checked: a search that saw
an ad yesterday already said it was online, for free.

Two guards against a CDN that changes behaviour (a new path, a 404 for
everyone): **canaries** — a few ads a search saw in the last day, certainly
online, are checked with the batch, and one of them missing voids every vote
of the pass; and a **ceiling** — a pass where more than `MAX_MISSING_SHARE` of
the conclusive answers say missing votes nothing either. Both log an error.

An ad stored without any photo has nothing to ask: most date from before the
photos were stored. `retire_without_photos` takes it off the site once no search
has seen it for `NO_PHOTO_DAYS`, and keeps it as market data like any removed
ad. Nobody saw it go, so `removed_at` is its last sighting and `check_status`
says `no_photo`: no time on market is read from it. A search that sees it again
puts it back, with its photos.

How long leboncoin keeps the photos of a removed ad was not measurable when
this was written (the ad pages are walled from a datacenter). Each pass logs
its counts, and `report()` gives the shares over the whole cache, so the
delay shows up in the data: compare `gone_since` to the last sighting.

    python -m arpent.liveness               # one pass of BATCH ads
    python -m arpent.liveness --limit 50 -v # a small one, every answer logged
    python -m arpent.liveness --report      # the counts, no request

The worker runs a pass on each tick (ARPENT_LIVENESS_BATCH ads, 0 = off).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import time
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

import httpx

from . import logs, store

log = logging.getLogger(__name__)

# Hosts whose 404 is known to mean "this photo is gone". Another site's CDN may
# answer differently (a placeholder with 200, a redirect): it is added here
# only once measured.
IMAGE_HOSTS = frozenset({"img.leboncoin.fr"})

PRESENT, MISSING, UNKNOWN = "present", "missing", "unknown"

STALE_DAYS = 2.0          # seen by a search within this: online, not checked
RECHECK_H = 20.0          # an ad is checked at most this often
MIN_GAP_H = 12.0          # between the first and the last missing vote
VOTES = 2                 # missing checks in a row before removed_at
CANARIES = 3
MAX_MISSING_SHARE = 0.8
MIN_FOR_SHARE = 50        # under this many conclusive answers the ceiling is not read
NO_PHOTO_DAYS = 7.0       # an ad without a photo, unseen for this long: off the site
BATCH = 500
CONCURRENCY = 8
HOUR_S = 3600
DAY_S = 86400
TIMEOUT_S = 10.0
USER_AGENT = "arpent-liveness/1.0 (+photo availability check)"
_HEADERS = {"User-Agent": USER_AGENT}


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


def batch_size() -> int:
    """`ARPENT_LIVENESS_BATCH`: ads per worker pass, 0 turns the check off."""
    return max(0, int(_env_float("ARPENT_LIVENESS_BATCH", BATCH)))


def photo_urls(images: Optional[str]) -> list[str]:
    """The photos worth asking: the first and the last, on a known CDN only.

    Two rather than one because a seller who replaces a photo keeps the ad
    online; two rather than all because the answer is the same for every photo
    of a purged ad.
    """
    if not images:
        return []
    try:
        urls = json.loads(images)
    except ValueError:
        return []
    if not isinstance(urls, list):
        return []
    ok = [u for u in urls if isinstance(u, str) and _known(u)]
    if not ok:
        return []
    return list(dict.fromkeys([ok[0], ok[-1]]))


def _known(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.hostname in IMAGE_HOSTS


def photo_verdict(status: Optional[int]) -> str:
    """One photo's HTTP status as a verdict. None is a transport error."""
    if status == 200:
        return PRESENT
    if status in (404, 410):
        return MISSING
    return UNKNOWN


def ad_verdict(photo_verdicts: Iterable[str]) -> str:
    """One present photo is enough to say present; every one missing to say missing."""
    seen = list(photo_verdicts)
    if PRESENT in seen:
        return PRESENT
    if seen and all(v == MISSING for v in seen):
        return MISSING
    return UNKNOWN


async def _head(client: httpx.AsyncClient, url: str) -> Optional[int]:
    try:
        r = await client.head(url)  # httpx follows no redirect unless told to
    except httpx.HTTPError as e:
        log.debug("liveness: %s on %s", type(e).__name__, url)
        return None
    return r.status_code


async def check_ad(client: httpx.AsyncClient, urls: list[str]) -> str:
    """Ask the photos in order, stopping at the first present one."""
    verdicts: list[str] = []
    for url in urls:
        v = photo_verdict(await _head(client, url))
        verdicts.append(v)
        if v == PRESENT:
            break
    return ad_verdict(verdicts)


# ------------------------------------------------------------------ the store
#
# The SQL lives here, as constants: values are always bound, and the statements
# read the same in one place as the rules they apply. B608: the f-strings only
# join these fixed fragments.

_COLUMNS = "id, images, last_seen_at, gone_votes, gone_since"
_DUE = ("FROM listings WHERE removed_at IS NULL AND images LIKE '%img.leboncoin.fr%' "
        "AND last_seen_at < ? AND (checked_at IS NULL OR checked_at < ?)")
_SUSPECTS_SQL = f"SELECT {_COLUMNS} {_DUE} AND gone_votes > 0 ORDER BY gone_since LIMIT ?"
_PRIORITY_SQL = f"SELECT {_COLUMNS} {_DUE} AND gone_votes = 0 AND id IN ({{ph}}) LIMIT ?"
_OLDEST_SQL = (f"SELECT {_COLUMNS} {_DUE} AND gone_votes = 0 "
               "ORDER BY checked_at IS NOT NULL, checked_at, last_seen_at LIMIT ?")
_CANARIES_SQL = (f"SELECT {_COLUMNS} FROM listings WHERE removed_at IS NULL "  # nosec B608
                 "AND images LIKE '%img.leboncoin.fr%' AND last_seen_at >= ? "
                 "ORDER BY last_seen_at DESC LIMIT ?")
# Every write is guarded on the `last_seen_at` read at selection: a search that
# saw the ad meanwhile wins.
_GUARD = "WHERE id=? AND last_seen_at=? AND removed_at IS NULL"
_PRESENT_SQL = ("UPDATE listings SET checked_at=?, check_status=?, gone_votes=0, "  # nosec B608
                f"gone_since=NULL {_GUARD}")
_MISSING_SQL = ("UPDATE listings SET checked_at=?, check_status=?, "  # nosec B608
                f"gone_votes=gone_votes+1, gone_since=COALESCE(gone_since, ?) {_GUARD}")
_REMOVE_SQL = ("UPDATE listings SET removed_at=gone_since WHERE id=? AND removed_at IS NULL "
               "AND gone_votes >= ? AND ? - gone_since >= ?")
_UNKNOWN_SQL = f"UPDATE listings SET checked_at=?, check_status=? {_GUARD}"  # nosec B608
# json_each: one bound value however many ids are kept.
_NO_PHOTO_SQL = ("UPDATE listings SET removed_at=last_seen_at, check_status=? "
                 "WHERE removed_at IS NULL AND images IS NULL AND last_seen_at < ? "
                 "AND id NOT IN (SELECT value FROM json_each(?))")
_NO_PHOTO_COUNT_SQL = ("SELECT COUNT(*) FILTER (WHERE removed_at IS NULL AND images IS NULL), "
                       "COUNT(*) FILTER (WHERE removed_at IS NOT NULL AND check_status = ?) "
                       "FROM listings")
_BY_STATUS_SQL = ("SELECT check_status s, COUNT(*) n FROM listings "
                  "WHERE removed_at IS NULL GROUP BY check_status")
_SUSPECT_COUNT_SQL = "SELECT COUNT(*) FROM listings WHERE removed_at IS NULL AND gone_votes > 0"
# Removed by the photo check: gone_since is set and is the removal date.
_LAG_SQL = ("SELECT COUNT(*) n, AVG((gone_since - last_seen_at) / 86400.0) d "
            "FROM listings WHERE removed_at IS NOT NULL AND removed_at = gone_since")
_CHUNK = 500  # ids per IN (...), under SQLite's bound-parameter limit


def _clock(now: Optional[float]) -> float:
    return time.time() if now is None else now


def due(limit: int, *, now: Optional[float] = None,
        priority: Iterable[str] = (), path: Optional[Path] = None) -> list[dict]:
    """The ads to check this pass: suspects first, then the priority ids
    (favourites), then the never-checked, then the longest unchecked.

    Due means active, with photos, unseen for `STALE_DAYS` and unchecked for
    `RECHECK_H`. The photo host is filtered in SQL on its name only; `photo_urls`
    checks the scheme and host properly before anything is asked.
    """
    t = _clock(now)
    params = (int(t - STALE_DAYS * DAY_S), int(t - RECHECK_H * HOUR_S))
    prio = list(dict.fromkeys(priority))
    with store._connect(path or store._DEFAULT_PATH) as conn:
        rows = [dict(r) for r in conn.execute(_SUSPECTS_SQL, (*params, limit))]
        for i in range(0, len(prio), _CHUNK):
            # equivalent mutant: with >, the next chunk asks with LIMIT 0 and adds nothing
            if len(rows) >= limit:
                break
            chunk = prio[i:i + _CHUNK]
            sql = _PRIORITY_SQL.format(ph=",".join("?" * len(chunk)))
            rows += [dict(r) for r in conn.execute(sql, (*params, *chunk, limit - len(rows)))]
        # equivalent mutant: with <=, the slice added is [:0]
        if len(rows) < limit:
            taken = {r["id"] for r in rows}
            more = conn.execute(_OLDEST_SQL, (*params, limit)).fetchall()
            rows += [d for d in map(dict, more) if d["id"] not in taken][:limit - len(rows)]
    return rows


def canaries(n: int = CANARIES, *, now: Optional[float] = None,
             path: Optional[Path] = None) -> list[dict]:
    """Ads a search saw in the last day: online, so their photos must be there."""
    since = int(_clock(now) - DAY_S)
    with store._connect(path or store._DEFAULT_PATH) as conn:
        return [dict(r) for r in conn.execute(_CANARIES_SQL, (since, n))]

def retire_without_photos(keep: Iterable[str] = (), *, now: Optional[float] = None,
                          path: Optional[Path] = None) -> int:
    """Take off the site the ads nothing can check; returns how many.

    `keep` is the favourites: their price is read again one by one (worker/prices.py),
    which brings their photos, and that reading skips a removed ad.
    """
    before = int(_clock(now) - NO_PHOTO_DAYS * DAY_S)
    with store._connect(path or store._DEFAULT_PATH, write=True) as conn:
        return conn.execute(_NO_PHOTO_SQL,
                            (store.NO_PHOTO, before, json.dumps(list(keep)))).rowcount


def record(results: dict[str, str], seen: dict[str, int], *, votes_allowed: bool,
           now: Optional[float] = None, path: Optional[Path] = None) -> list[str]:
    """Write a pass's verdicts; returns the ids marked removed.

    `seen` is each ad's `last_seen_at` when it was selected: a search that saw
    the ad since then wins, and the row is left alone. With `votes_allowed`
    False (a guard tripped) the missing verdicts are written as unknown.
    """
    t = int(_clock(now))
    removed: list[str] = []
    with store._connect(path or store._DEFAULT_PATH, write=True) as conn:
        for ad_id, verdict in results.items():
            guard = (ad_id, seen[ad_id])
            if verdict == PRESENT:
                conn.execute(_PRESENT_SQL, (t, PRESENT, *guard))
            elif verdict == MISSING and votes_allowed:
                conn.execute(_MISSING_SQL, (t, MISSING, t, *guard))
                if conn.execute(_REMOVE_SQL, (ad_id, VOTES, t, MIN_GAP_H * HOUR_S)).rowcount:
                    removed.append(ad_id)
            else:
                conn.execute(_UNKNOWN_SQL, (t, UNKNOWN, *guard))
    return removed


# ------------------------------------------------------------------ one pass

@dataclass
class Pass:
    checked: int = 0
    counts: Counter[str] = field(default_factory=Counter)
    removed: list[str] = field(default_factory=list)
    tripped: Optional[str] = None
    elapsed_s: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {"checked": self.checked, **{k: self.counts.get(k, 0)
                                            for k in (PRESENT, MISSING, UNKNOWN)},
                "removed": len(self.removed), "tripped": self.tripped,
                "elapsed_s": round(self.elapsed_s, 1)}


def _guard(results: dict[str, str], canary_ids: set[str]) -> Optional[str]:
    """Why this pass's missing verdicts cannot be trusted, or None."""
    dead = [i for i in canary_ids if results.get(i) == MISSING]
    if dead:
        return f"{len(dead)} canary ad(s) seen online today have no photos left"
    ads = [v for i, v in results.items() if i not in canary_ids]
    conclusive = [v for v in ads if v != UNKNOWN]
    if len(conclusive) >= MIN_FOR_SHARE:
        share = conclusive.count(MISSING) / len(conclusive)
        if share > MAX_MISSING_SHARE:
            return f"{share:.0%} of the photos asked are missing, over {MAX_MISSING_SHARE:.0%}"
    return None


async def run_once(limit: Optional[int] = None, *, priority: Iterable[str] = (),
                   now: Optional[float] = None, path: Optional[Path] = None,
                   transport: Optional[httpx.AsyncBaseTransport] = None) -> Pass:
    """One pass: select, ask the photos, guard, record."""
    started = time.monotonic()
    n = batch_size() if limit is None else max(0, limit)
    result = Pass()
    if n == 0:
        return result
    # SQLite in a thread: the worker's loop also answers the agents' runs, and a
    # write lock held by the MCP server must not stall them.
    rows = await asyncio.to_thread(due, n, now=now, priority=priority, path=path)
    if not rows:
        return result
    canary_rows = await asyncio.to_thread(canaries, now=now, path=path)
    canary_ids = {r["id"] for r in canary_rows} - {r["id"] for r in rows}
    todo = {r["id"]: photo_urls(r["images"]) for r in rows}
    todo.update({r["id"]: photo_urls(r["images"]) for r in canary_rows if r["id"] in canary_ids})
    # An ad whose photos are on no known CDN is written as unknown, so its
    # checked_at moves and it stops coming back at the head of every pass.
    results: dict[str, str] = {k: UNKNOWN for k, v in todo.items() if not v}
    todo = {k: v for k, v in todo.items() if v}

    sem = asyncio.Semaphore(CONCURRENCY)
    async with httpx.AsyncClient(timeout=TIMEOUT_S, transport=transport,
                                 headers=_HEADERS) as client:
        async def one(ad_id: str, urls: list[str]) -> None:
            async with sem:
                results[ad_id] = await check_ad(client, urls)
                log.debug("liveness: %s %s", ad_id, results[ad_id])
        await asyncio.gather(*(one(k, v) for k, v in todo.items()))

    result.tripped = _guard(results, canary_ids)
    if result.tripped:
        log.error("liveness: no vote this pass — %s. Has the photo CDN changed?",
                  result.tripped)
    ads = {k: v for k, v in results.items() if k not in canary_ids}
    seen = {r["id"]: int(r["last_seen_at"]) for r in rows}
    result.removed = await asyncio.to_thread(
        record, ads, seen, votes_allowed=result.tripped is None, now=now, path=path)
    result.checked = len(ads)
    result.counts = Counter(ads.values())
    result.elapsed_s = time.monotonic() - started
    log.info("liveness: %s", result.as_dict())
    return result


def report(*, path: Optional[Path] = None) -> dict[str, Any]:
    """Counts over the whole cache, no request: what the checks have found."""
    with store._connect(path or store._DEFAULT_PATH) as conn:
        by_status = {s or "never": n for s, n in conn.execute(_BY_STATUS_SQL)}
        suspects = conn.execute(_SUSPECT_COUNT_SQL).fetchone()[0]
        removed, days = conn.execute(_LAG_SQL).fetchone()
        bare, retired = conn.execute(_NO_PHOTO_COUNT_SQL, (store.NO_PHOTO,)).fetchone()
    return {"active_by_last_check": by_status, "suspects": suspects,
            "removed_by_photos": removed,
            "active_without_photos": bare, "removed_without_photos": retired,
            "mean_days_last_seen_to_missing": None if days is None else round(days, 1)}


DESCRIPTION = "Is a cached ad still online? Asked of its photos, for free."


def main(argv: Optional[list[str]] = None) -> int:
    """The CLI: one pass (exit 1 when a guard voided its votes), or `--report`."""
    p = argparse.ArgumentParser(prog="arpent.liveness", description=DESCRIPTION)
    p.add_argument("--limit", type=int, help="ads to check (ARPENT_LIVENESS_BATCH)")
    p.add_argument("--report", action="store_true", help="the counts only, no request")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)
    # equivalent mutant: logs.setup upper-cases the level
    logs.setup("DEBUG" if args.verbose else None)
    if args.report:
        print(json.dumps(report(), indent=2))
        return 0
    result = asyncio.run(run_once(args.limit))
    print(json.dumps(result.as_dict()))
    return 1 if result.tripped else 0


if __name__ == "__main__":
    raise SystemExit(main())
