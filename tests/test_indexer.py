"""Offline tests for the area sweep.

No network, no BrightData: a fake leboncoin whose page count is driven by a
per-band `total` exercises the three things the sweeper actually decides —
where to cut the price axis, which pages it may skip on resume, and when to
give up. The fetch chain itself is the adapter's job and is not retested here.
"""
from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from arpent.indexer import area as sw
from arpent.schemas import Listing, Location, Money, SearchResult


def _listing(i: int) -> Listing:
    return Listing(
        site="leboncoin", id=str(i), url=f"https://example.test/{i}",
        title=f"Appartement {i}", price=Money(amount=100_000 + i),
        location=Location(city="Annecy", zipcode="74000"),
    )


class FakeLBC:
    """Serves `totals(band) -> int` ads, 40 per page, capped like leboncoin.

    `tier_of` names the tier that serves a given page number (default: the
    unlocker), so the per-backend count can be checked. Past the announced count
    an empty answer is the truth, as in the adapter.
    """

    def __init__(self, totals, fail_pages=(), tier_of=None):
        self.totals = totals
        self.fail_pages = set(fail_pages)
        self.tier_of = dict(tier_of or {})
        self.calls: list[tuple[float | None, float | None, int]] = []
        self._next_id = 0

    async def _search_with(self, *, query, filters, start_page, limit, backend, max_pages,
                           served=None):
        lo, hi = filters.price_min, filters.price_max
        self.calls.append((lo, hi, start_page))
        total = self.totals(lo, hi)
        tier = self.tier_of.get(start_page, "unlocker")
        if start_page in self.fail_pages:
            if served is not None:
                served.append("miss")
            return SearchResult(site="leboncoin", query={}, total=None, page=start_page)
        offset = (start_page - 1) * sw.PAGE_SIZE
        if offset >= min(total, sw.DEPTH_CAP):
            if served is not None:
                served.append(tier)
            return SearchResult(site="leboncoin", query={}, total=total, page=start_page)
        n = min(sw.PAGE_SIZE, total - offset)
        out = []
        for _ in range(n):
            self._next_id += 1
            out.append(_listing(self._next_id))
        if served is not None:
            served.append(tier)
        return SearchResult(site="leboncoin", query={}, total=total,
                            page=start_page, listings=out)


@pytest.fixture
def sweeper(tmp_path, monkeypatch):
    """Sweeper wired to a fake adapter and a stubbed store."""
    stored: list[tuple[Listing, dict]] = []

    def fake_upsert(items, **kw):
        rows = list(items)
        stored.extend(rows)
        return {"inserted": len(rows), "updated": 0, "price_changed": 0}

    monkeypatch.setattr(sw.store, "upsert_listings", fake_upsert)
    recorded: list[dict] = []
    monkeypatch.setattr(sw.freshness, "record_department_sweep",
                        lambda **kw: recorded.append(kw))

    def build(totals, **kw):
        s = sw.Sweeper(department="74", pause=0.0,
                       checkpoint=tmp_path / "cp.json", **kw)
        s.adapter = FakeLBC(totals)
        return s

    build.stored = stored
    build.recorded = recorded
    return build


def test_a_rental_sweep_keeps_the_property_fields_and_department(sweeper):
    ad = _listing(1)
    ad.attributes = {"Type de bien": "Appartement", "Surface habitable": "48 m²",
                     "Nombre de pièces": "2", "Classe énergie": "B"}
    sweeper(lambda lo, hi: 1, kind="for_rent")._store([ad])
    assert sweeper.stored == [(ad, {
        "kind": "for_rent", "department": "74", "property_type": "apartment",
        "surface": 48, "rooms": 2, "dpe": "B", "furnished": None,
    })]


@pytest.mark.parametrize("args", [[], ["-v"]])
def test_cli_keeps_progress_off_stdout_and_only_shows_it_in_verbose_mode(tmp_path, args):
    # A fresh process matters here: the first logging configuration wins.
    script = """
import logging
from arpent.indexer import __main__ as cli

async def sweep(department, **kwargs):
    log = logging.getLogger("arpent.indexer.area")
    log.info("collecte en cours")
    log.warning("avertissement")
    return {"stopped": None, "complete": True}

cli.sweep = sweep
raise SystemExit(cli.main())
"""
    env = {"HOME": str(tmp_path), "ARPENT_DOTENV": "0",
           "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
    result = subprocess.run([sys.executable, "-c", script, "--department", "54", *args],
                            cwd=tmp_path, env=env, text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"stopped": None, "complete": True}
    assert "avertissement" in result.stderr
    assert ("collecte en cours" in result.stderr) == bool(args)


async def test_progress_and_report_count_the_same_announced_ads(sweeper, monkeypatch, caplog):
    s = sweeper(lambda lo, hi: 0)
    bands = [sw.Band(0, 50_000, total=0), sw.Band(50_000, 100_000, total=7)]
    monkeypatch.setattr(s, "plan", AsyncMock(return_value=bands))
    with caplog.at_level(logging.INFO, logger=sw.__name__):
        report = await s.run()
    assert (report["bands"], report["announced"]) == (2, 7)
    assert "plan: 2 bands, 7 ads announced" in caplog.messages


def test_small_bands_are_not_split(sweeper):
    s = sweeper(lambda lo, hi: 100)
    report = asyncio.run(s.run())
    # 11 seed bands × 100 ads, none over the cap → nothing split.
    assert report["bands"] == len(sw.SEED_EDGES) - 1
    assert report["ads_seen"] == report["announced"] == 1100
    assert report["stopped"] is None
    assert report["truncated_bands"] == []


def test_band_over_the_cap_is_split_until_it_fits(sweeper):
    # One fat band: everything between 100k and 150k holds 9 000 ads, far more
    # than can be asked for in one query. Ads are spread evenly across it, so a
    # narrower slice holds proportionally fewer — which is what makes splitting
    # converge at all. A fake that returned a constant total for every slice
    # would only ever converge by luck of the cap's magnitude, and quietly
    # stopped converging the day DEPTH_CAP dropped.
    WIDTH = 49_999

    def totals(lo, hi):
        if lo is None or hi is None or not 100_000 <= lo < 150_000:
            return 50
        return round(9_000 * (hi - lo) / WIDTH)

    s = sweeper(totals)
    report = asyncio.run(s.run())
    swept = {(lo, hi) for lo, hi, _ in s.adapter.calls}
    assert (100_000, 149_999) in swept          # probed
    assert (100_000, 124_999) in swept          # and split
    assert (125_000, 149_999) in swept
    # The fat band itself must not be paginated — only its halves.
    assert not any(lo == 100_000 and hi == 149_999 and p > 1
                   for lo, hi, p in s.adapter.calls)
    assert report["truncated_bands"] == []


def test_uncuttable_band_is_reported_not_silently_short(sweeper):
    # Every split still comes back over the cap: the sweeper must give up
    # splitting and say so rather than pretend the department is covered.
    # `plan()` alone, because a run would then paginate 700 uncuttable bands.
    s = sweeper(lambda lo, hi: 9_000)
    bands = asyncio.run(s.plan())
    assert s.truncated, "an over-cap band must be reported"
    assert all(b.depth == sw.MAX_SPLIT_DEPTH for b in bands)


def test_resume_skips_pages_already_stored(sweeper, tmp_path):
    s1 = sweeper(lambda lo, hi: 200)
    asyncio.run(s1.run())
    first_pass = len(s1.adapter.calls)
    assert s1.progress.path.exists()

    s2 = sweeper(lambda lo, hi: 200)
    report = asyncio.run(s2.run())
    # Page 1 of each band is always re-probed (it is how `total` is read);
    # pages 2+ are checkpointed and must not be paid for twice.
    bands = len(sw.SEED_EDGES) - 1
    assert len(s2.adapter.calls) == bands < first_pass
    assert report["pages_done"] == len(s1.progress.done)


def test_a_sweep_is_recorded_as_fresh_coverage_unless_resumed(sweeper):
    """`search` answers the department from the store for the next days on the
    strength of this record (freshness.py) — so a resumed run, whose skipped
    pages were read at some earlier date, must not stamp it fresh."""
    asyncio.run(sweeper(lambda lo, hi: 100).run())
    assert sweeper.recorded == [{
        "site": "leboncoin", "kind": "for_sale", "department": "74",
        "announced": 1100, "seen": 1100, "complete": True,
    }]
    asyncio.run(sweeper(lambda lo, hi: 100).run())
    assert len(sweeper.recorded) == 1


def test_a_page_no_tier_could_fetch_is_reported_not_hidden(sweeper):
    # 200 ads = 5 pages per band; page 3 never comes back. The sweep still
    # finishes, but `complete` must be false and the gap counted — a run that
    # is 40 ads short must not look like a full one.
    s = sweeper(lambda lo, hi: 200)
    s.adapter.fail_pages = {3}
    report = asyncio.run(s.run())
    bands = len(sw.SEED_EDGES) - 1
    assert report["pages_failed"] == bands
    assert report["complete"] is False
    assert report["stopped"] is None
    assert report["ads_seen"] == report["announced"] - bands * sw.PAGE_SIZE
    # Not checkpointed → the next run retries exactly those pages.
    assert not any(k.endswith(":3") for k in s.progress.done)


def test_a_walled_band_is_abandoned_without_grinding_through_it(sweeper):
    # Every page after the probe is blocked. Each band gives up after
    # `max_empty_streak` tries instead of paying for all its remaining pages,
    # and the whole run is reported incomplete.
    #
    # Exactly at the cap on purpose: this test is about giving up on a walled
    # band, not about splitting. A total above the cap would make `plan()` cut
    # the band first, and since the fake reports the same total whatever the
    # width it would cut to MAX_SPLIT_DEPTH — 704 bands, and an assertion on
    # `bands` that no longer means anything.
    s = sweeper(lambda lo, hi: sw.DEPTH_CAP)
    s.max_empty_streak = 3
    s.adapter.fail_pages = set(range(2, 500))
    report = asyncio.run(s.run())
    bands = len(sw.SEED_EDGES) - 1
    assert report["complete"] is False
    # 3 attempts per band, not 99 pages × 11 bands.
    attempts = [p for _, _, p in s.adapter.calls if p > 1]
    assert len(attempts) == 3 * bands
    # Everything it did not try is still named as missing.
    assert report["pages_failed"] == bands * (sw.DEPTH_CAP // sw.PAGE_SIZE - 1)


def test_budget_ceiling_stops_the_sweep(sweeper, monkeypatch):
    s = sweeper(lambda lo, hi: 200)
    calls = {"n": 0}
    real = s.adapter._search_with

    async def blow_up(**kw):
        calls["n"] += 1
        if calls["n"] > 3:
            raise sw.budget.BudgetExceeded("ceiling reached")
        return await real(**kw)

    s.adapter._search_with = blow_up
    report = asyncio.run(s.run())
    assert report["stopped"] and "plafond" in report["stopped"]
    assert calls["n"] == 4
    assert report["bands"] == 3 and report["pages_failed"] == 0
    # Whatever was fetched before the ceiling is still checkpointed.
    assert s.progress.path.exists()


def test_an_unusable_page_one_is_not_read_as_an_empty_band(sweeper):
    # Page 1 of every band comes back without a count. Read as "empty", the
    # bands would vanish and the run would still say complete. They must be
    # reported, not swept, and not checkpointed, so a rerun probes them again.
    s = sweeper(lambda lo, hi: 200)
    s.adapter.fail_pages = {1}
    report = asyncio.run(s.run())
    bands = len(sw.SEED_EDGES) - 1
    assert report["bands"] == 0
    assert report["pages_failed"] == bands
    assert report["complete"] is False
    assert not any(k.endswith(":1") for k in s.progress.done)
    assert report["pages_by_backend"]["failed"] == bands


def test_a_band_leboncoin_reports_empty_is_an_answer_not_a_gap(sweeper):
    # `total: 0` on page 1 is leboncoin saying there is no match: nothing to
    # sweep, and nothing missing either.
    s = sweeper(lambda lo, hi: 0)
    report = asyncio.run(s.run())
    assert report["bands"] == 0
    assert report["pages_failed"] == 0
    assert report["complete"] is True


def test_the_report_names_each_tier_that_served_a_page(sweeper):
    # 200 ads = 5 pages per band, all inside the count: p1 and p4-p5 unlocker,
    # p2 proxy, p3 browser.
    s = sweeper(lambda lo, hi: 200)
    s.adapter.tier_of = {2: "proxy", 3: "browser"}
    report = asyncio.run(s.run())
    bands = len(sw.SEED_EDGES) - 1
    assert report["pages_by_backend"] == {
        "unlocker": 3 * bands, "proxy": bands, "browser": bands, "failed": 0,
    }


def test_a_page_no_tier_served_counts_as_failed_not_as_a_tier(sweeper):
    s = sweeper(lambda lo, hi: 200)
    s.adapter.fail_pages = {3}
    report = asyncio.run(s.run())
    bands = len(sw.SEED_EDGES) - 1
    assert report["pages_by_backend"] == {
        "unlocker": 4 * bands, "proxy": 0, "browser": 0, "failed": bands,
    }


def test_a_count_that_shrinks_mid_sweep_leaves_complete_pages_not_gaps(sweeper):
    # The probe reads 200 ads per band. By the time the pages are read, the
    # count has dropped to 80: pages 3 to 5 start past the last ad. Those are
    # answers, not gaps, so the run is complete, and a rerun does not ask for
    # them again.
    seen: dict = {}

    def totals(lo, hi):
        seen[(lo, hi)] = seen.get((lo, hi), 0) + 1
        return 200 if seen[(lo, hi)] == 1 else 80

    s = sweeper(totals)
    report = asyncio.run(s.run())
    bands = len(sw.SEED_EDGES) - 1
    assert report["complete"] is True
    assert report["pages_failed"] == 0
    assert report["pages_past_end"] == 3 * bands
    # Per band: the probe and page 2 served, pages 3 to 5 answered past the end.
    assert report["pages_by_backend"] == {
        "unlocker": 5 * bands, "proxy": 0, "browser": 0, "failed": 0,
    }

    again = sweeper(lambda lo, hi: 80)  # same checkpoint, the count stays at 80
    rerun = asyncio.run(again.run())
    assert rerun["complete"] is True
    assert [p for _, _, p in again.adapter.calls if p > 1] == []


def test_split_stops_at_max_depth():
    b = sw.Band(0, 1_000)
    for _ in range(sw.MAX_SPLIT_DEPTH):
        halves = b.split()
        assert halves is not None
        b = halves[0]
    assert b.split() is None


def test_open_ended_top_band_grows_instead_of_halving():
    lower, upper = sw.Band(1_000_000, None).split()
    assert lower.lo == 1_000_000 and lower.hi == 2_000_000
    assert upper.lo == 2_000_000 and upper.hi is None
