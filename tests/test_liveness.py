"""The photo check (arpent/liveness.py): a fake CDN, a real SQLite file.

The CDN is an `httpx.MockTransport` that answers from a set of live photo URLs,
so every rule is exercised offline: the verdicts, the two votes twelve hours
apart, a sighting that cancels them, and the guards against a CDN that changed.
"""
from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import time

import httpx
import pytest

from arpent import liveness, store
from arpent.schemas import Listing, Money

T0 = 1_800_000_000
HOUR = 3600
DAY = 86400
CDN = "https://img.leboncoin.fr/api/v1/lbcpb1/images"


def photos(ad_id: str, n: int = 3) -> list[str]:
    return [f"{CDN}/{ad_id}/{i}.jpg?rule=ad-large" for i in range(n)]


class Cdn:
    """200 for the photos in `live`, 404 for the rest; counts the requests."""

    def __init__(self, live: set[str] = frozenset(), status: int | None = None):
        self.live = set(live)
        self.status = status
        self.asked: list[tuple[str, str]] = []
        self.agents: set[str] = set()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked.append((request.method, str(request.url)))
        self.agents.add(request.headers.get("user-agent", ""))
        if self.status is not None:
            return httpx.Response(self.status)
        return httpx.Response(200 if str(request.url) in self.live else 404)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


@pytest.fixture
def db(tmp_path):
    return tmp_path / "listings.db"


def add(db, ad_id: str, *, seen: int, images: list[str] | None = None,
        posted: str | None = None) -> None:
    """An ad written by a search at `seen`."""
    store.upsert_listings([(Listing(
        site="leboncoin", id=ad_id, url=f"https://www.leboncoin.fr/ad/{ad_id}",
        title=f"Annonce {ad_id}", price=Money(amount=100_000),
        images=photos(ad_id) if images is None else images, posted_at=posted,
    ), {"kind": "for_sale"})], path=db)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE listings SET first_seen_at=?, last_seen_at=? WHERE id=?",
                     (seen, seen, ad_id))


def row(db, ad_id: str) -> dict:
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    try:
        return dict(conn.execute("SELECT * FROM listings WHERE id=?", (ad_id,)).fetchone())
    finally:
        conn.close()


def run(db, cdn: Cdn, now: float, **kw) -> liveness.Pass:
    return asyncio.run(liveness.run_once(kw.pop("limit", 100), now=now, path=db,
                                         transport=cdn.transport, **kw))


# ---------- what one photo, and one ad, say

@pytest.mark.parametrize(("status", "verdict"), [
    (200, "present"), (404, "missing"), (410, "missing"),
    (403, "unknown"), (429, "unknown"), (500, "unknown"), (301, "unknown"), (None, "unknown"),
])
def test_photo_verdict(status, verdict):
    assert liveness.photo_verdict(status) == verdict


@pytest.mark.parametrize(("photos_seen", "verdict"), [
    (["present"], "present"),
    (["missing", "present"], "present"),      # a replaced photo: the ad is still up
    (["missing", "missing"], "missing"),
    (["missing", "unknown"], "unknown"),      # one photo unanswered is no proof
    ([], "unknown"),
])
def test_ad_verdict(photos_seen, verdict):
    assert liveness.ad_verdict(photos_seen) == verdict


def test_photo_urls_first_and_last_on_the_known_cdn_only():
    urls = photos("a", 4)
    assert liveness.photo_urls(json.dumps(urls)) == [urls[0], urls[-1]]
    assert liveness.photo_urls(json.dumps(urls[:1])) == [urls[0]]  # asked once
    assert liveness.photo_urls("") == []
    # Another host, plain http, a look-alike host: never asked.
    assert liveness.photo_urls(json.dumps([
        "https://cdn.example.com/a.jpg", "http://img.leboncoin.fr/a.jpg",
        "https://img.leboncoin.fr.evil.com/a.jpg"])) == []
    assert liveness.photo_urls(None) == []
    assert liveness.photo_urls("not json") == []
    assert liveness.photo_urls('{"a": 1}') == []


# ---------- a pass

def test_a_head_on_the_first_photo_only_when_it_is_there(db):
    add(db, "up", seen=T0 - 3 * DAY)
    cdn = Cdn(live=set(photos("up")))
    result = run(db, cdn, T0)
    assert result.as_dict()["present"] == 1
    assert cdn.asked == [("HEAD", photos("up")[0])]
    r = row(db, "up")
    assert (r["check_status"], r["checked_at"], r["gone_votes"], r["removed_at"]) == \
        ("present", T0, 0, None)


def test_removed_after_two_missing_checks_twelve_hours_apart(db):
    add(db, "gone", seen=T0 - 3 * DAY)
    cdn = Cdn()
    first = run(db, cdn, T0)
    assert (first.counts["missing"], first.removed) == (1, [])
    assert (row(db, "gone")["gone_votes"], row(db, "gone")["gone_since"]) == (1, T0)
    # Asked again too soon: not due, nothing asked.
    cdn.asked.clear()
    assert run(db, cdn, T0 + 6 * HOUR).checked == 0
    assert cdn.asked == []
    second = run(db, cdn, T0 + 21 * HOUR)
    assert second.removed == ["gone"]
    r = row(db, "gone")
    # Removed as of the first missing check: the earliest we knew.
    assert (r["removed_at"], r["gone_votes"]) == (T0, 2)


def test_a_present_check_between_two_missing_ones_starts_the_count_again(db):
    add(db, "flaky", seen=T0 - 3 * DAY)
    run(db, Cdn(), T0)
    run(db, Cdn(live=set(photos("flaky"))), T0 + 21 * HOUR)
    assert (row(db, "flaky")["gone_votes"], row(db, "flaky")["gone_since"]) == (0, None)
    run(db, Cdn(), T0 + 42 * HOUR)
    assert row(db, "flaky")["removed_at"] is None


def test_an_unknown_answer_neither_votes_nor_clears(db):
    add(db, "walled", seen=T0 - 3 * DAY)
    run(db, Cdn(), T0)
    run(db, Cdn(status=403), T0 + 21 * HOUR)
    r = row(db, "walled")
    assert (r["check_status"], r["gone_votes"], r["removed_at"]) == ("unknown", 1, None)


def test_a_search_that_sees_the_ad_again_cancels_the_votes(db):
    add(db, "back", seen=T0 - 3 * DAY)
    run(db, Cdn(), T0)
    assert row(db, "back")["gone_votes"] == 1
    store.upsert_listings([(Listing(site="leboncoin", id="back", url="u", title="t",
                                    price=Money(amount=100_000)), {"kind": "for_sale"})],
                          path=db)
    r = row(db, "back")
    assert (r["gone_votes"], r["gone_since"], r["check_status"], r["removed_at"]) == \
        (0, None, None, None)


def test_a_sighting_during_the_pass_wins_over_its_verdict(db, monkeypatch):
    """The ad selected at one `last_seen_at`, seen by a search before the write."""
    add(db, "race", seen=T0 - 3 * DAY)
    real = liveness.record

    def seen_meanwhile(results, seen, **kw):
        with sqlite3.connect(db) as conn:
            conn.execute("UPDATE listings SET last_seen_at=? WHERE id='race'", (T0,))
        return real(results, seen, **kw)

    monkeypatch.setattr(liveness, "record", seen_meanwhile)
    run(db, Cdn(), T0)
    assert (row(db, "race")["gone_votes"], row(db, "race")["checked_at"]) == (0, None)


def test_ads_seen_recently_or_without_photos_are_not_asked(db):
    add(db, "fresh", seen=T0 - DAY)                 # a search saw it yesterday
    add(db, "bare", seen=T0 - 3 * DAY, images=[])   # nothing to ask
    add(db, "elsewhere", seen=T0 - 3 * DAY, images=["https://cdn.example.com/a.jpg"])
    cdn = Cdn()
    assert run(db, cdn, T0).checked == 0
    assert cdn.asked == []


def test_suspects_then_favourites_then_the_never_checked(db):
    for i in range(4):
        add(db, f"ad{i}", seen=T0 - (10 - i) * DAY)
    run(db, Cdn(), T0 - DAY, limit=1)                # ad0 (oldest) gets a vote
    order = [r["id"] for r in liveness.due(3, now=T0, priority=["ad3"], path=db)]
    assert order == ["ad0", "ad3", "ad1"]


# ---------- the guards

def test_a_canary_without_photos_voids_every_vote(db, caplog):
    add(db, "old", seen=T0 - 3 * DAY)
    add(db, "today", seen=T0 - HOUR)   # a search saw it: its photos must answer
    result = run(db, Cdn(), T0)
    assert result.tripped and "canary" in result.tripped
    r = row(db, "old")
    assert (r["check_status"], r["gone_votes"]) == ("unknown", 0)
    assert "no vote this pass" in caplog.text
    # The canary itself is not written.
    assert row(db, "today")["checked_at"] is None


def test_too_many_missing_photos_voids_every_vote(db, monkeypatch):
    monkeypatch.setattr(liveness, "MIN_FOR_SHARE", 5)
    for i in range(6):
        add(db, f"ad{i}", seen=T0 - 3 * DAY)
    result = run(db, Cdn(), T0)
    assert result.tripped and "missing" in result.tripped
    assert all(row(db, f"ad{i}")["gone_votes"] == 0 for i in range(6))


def test_under_the_ceiling_the_votes_count(db, monkeypatch):
    monkeypatch.setattr(liveness, "MIN_FOR_SHARE", 5)
    live: set[str] = set()
    for i in range(6):
        add(db, f"ad{i}", seen=T0 - 3 * DAY)
        if i < 3:
            live |= set(photos(f"ad{i}"))
    result = run(db, Cdn(live=live), T0)
    assert result.tripped is None
    assert result.counts == {"present": 3, "missing": 3}


def test_batch_zero_asks_nothing(db, monkeypatch):
    add(db, "a", seen=T0 - 3 * DAY)
    monkeypatch.setenv("ARPENT_LIVENESS_BATCH", "0")
    cdn = Cdn()
    assert asyncio.run(liveness.run_once(now=T0, path=db, transport=cdn.transport)).checked == 0
    assert cdn.asked == []


def test_report_counts_without_asking(db):
    add(db, "gone", seen=T0 - 3 * DAY)
    add(db, "up", seen=T0 - 3 * DAY)
    cdn = Cdn(live=set(photos("up")))
    run(db, cdn, T0)
    run(db, cdn, T0 + 21 * HOUR)
    rep = liveness.report(path=db)
    assert rep["active_by_last_check"] == {"present": 1}
    assert rep["removed_by_photos"] == 1
    assert rep["mean_days_last_seen_to_missing"] == 3.0


def test_the_module_never_imports_a_paid_transport():
    """No BrightData client, no browser: the check cannot spend."""
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(liveness))
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    imported |= {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                 for a in n.names}
    assert not imported & {"brd", "proxy_client", "browser", "budget", "curl_cffi"}


# ---------- the exact edges of each delay

def test_stale_and_recheck_edges(db):
    stale = int(T0 - liveness.STALE_DAYS * DAY)
    add(db, "just-stale", seen=stale - 1)
    add(db, "not-yet", seen=stale)                 # strictly older is due
    assert [r["id"] for r in liveness.due(10, now=T0, path=db)] == ["just-stale"]
    recheck = int(T0 - liveness.RECHECK_H * HOUR)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE listings SET last_seen_at=?, checked_at=? WHERE id='just-stale'",
                     (stale - 1, recheck))
        conn.execute("UPDATE listings SET last_seen_at=?, checked_at=? WHERE id='not-yet'",
                     (stale - 1, recheck - 1))
    assert [r["id"] for r in liveness.due(10, now=T0, path=db)] == ["not-yet"]


def test_the_removal_waits_exactly_the_gap(db):
    gap = int(liveness.MIN_GAP_H * HOUR)
    for ad_id in ("on-time", "too-soon"):
        add(db, ad_id, seen=T0 - 10 * DAY)
    seen = {"on-time": T0 - 10 * DAY, "too-soon": T0 - 10 * DAY}
    liveness.record({"on-time": "missing"}, seen, votes_allowed=True, now=T0, path=db)
    liveness.record({"too-soon": "missing"}, seen, votes_allowed=True, now=T0 + 1, path=db)
    removed = liveness.record({"on-time": "missing", "too-soon": "missing"}, seen,
                              votes_allowed=True, now=T0 + gap, path=db)
    assert removed == ["on-time"]
    assert row(db, "too-soon")["removed_at"] is None


def test_canaries_are_the_ads_seen_within_a_day_newest_first(db):
    add(db, "edge", seen=T0 - DAY)
    add(db, "older", seen=T0 - DAY - 1)
    for i in range(4):
        add(db, f"fresh{i}", seen=T0 - 100 + i)
    got = [r["id"] for r in liveness.canaries(now=T0, path=db)]
    assert got == ["fresh3", "fresh2", "fresh1"]
    assert [r["id"] for r in liveness.canaries(10, now=T0, path=db)][-1] == "edge"


def test_the_real_clock_when_none_is_given(db):
    now = time.time()
    add(db, "old", seen=int(now - 3 * DAY))
    add(db, "today", seen=int(now - HOUR))
    assert [r["id"] for r in liveness.due(10, path=db)] == ["old"]
    assert [r["id"] for r in liveness.canaries(path=db)] == ["today"]
    liveness.record({"old": "present"}, {"old": int(now - 3 * DAY)}, votes_allowed=True, path=db)
    assert abs(row(db, "old")["checked_at"] - now) < 60


def test_favourites_are_read_in_chunks_and_stop_at_the_limit(db, monkeypatch):
    monkeypatch.setattr(liveness, "_CHUNK", 2)
    for i in range(6):
        add(db, f"ad{i}", seen=T0 - (10 - i) * DAY)
    got = [r["id"] for r in liveness.due(3, now=T0, priority=["ad5", "ad4", "ad3", "ad2"],
                                         path=db)]
    # The first chunk whole, then what the limit leaves of the second.
    assert sorted(got[:2]) == ["ad4", "ad5"] and got[2] in {"ad2", "ad3"}
    # Fewer favourites than the limit: the oldest unchecked fill the rest.
    got = [r["id"] for r in liveness.due(3, now=T0, priority=["ad5"], path=db)]
    assert got == ["ad5", "ad0", "ad1"]


# ---------- what a pass sends, and what it logs

def test_a_redirect_is_not_followed(db):
    add(db, "moved", seen=T0 - 3 * DAY)
    target = photos("moved")[1]

    def cdn(request: httpx.Request) -> httpx.Response:
        if str(request.url) == target:
            return httpx.Response(200)
        return httpx.Response(301, headers={"Location": target})

    asked = asyncio.run(liveness.run_once(10, now=T0, path=db,
                                          transport=httpx.MockTransport(cdn)))
    assert asked.counts == {"unknown": 1}


def test_a_pass_says_who_asks_and_logs_each_answer(db, caplog):
    add(db, "up", seen=T0 - 3 * DAY)
    add(db, "gone", seen=T0 - 3 * DAY)
    cdn = Cdn(live=set(photos("up")))
    with caplog.at_level(logging.DEBUG, logger="arpent.liveness"):
        result = run(db, cdn, T0)
    assert cdn.agents == {liveness.USER_AGENT}
    tuples = caplog.record_tuples
    assert ("arpent.liveness", logging.DEBUG, "liveness: up present") in tuples
    assert ("arpent.liveness", logging.DEBUG, "liveness: gone missing") in tuples
    assert ("arpent.liveness", logging.INFO, f"liveness: {result.as_dict()}") in tuples


def test_a_transport_error_is_unknown_and_logged(db, caplog):
    add(db, "a", seen=T0 - 3 * DAY)

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    with caplog.at_level(logging.DEBUG, logger="arpent.liveness"):
        result = asyncio.run(liveness.run_once(10, now=T0, path=db,
                                               transport=httpx.MockTransport(down)))
    assert result.counts == {"unknown": 1}
    url = photos("a")[0]
    assert ("arpent.liveness", logging.DEBUG, f"liveness: ConnectError on {url}") \
        in caplog.record_tuples


def test_a_tripped_guard_is_logged_as_an_error(db, caplog):
    add(db, "old", seen=T0 - 3 * DAY)
    add(db, "today", seen=T0 - HOUR)
    result = run(db, Cdn(), T0)
    assert ("arpent.liveness", logging.ERROR,
            f"liveness: no vote this pass — {result.tripped}. Has the photo CDN changed?") \
        in caplog.record_tuples
    assert result.tripped == "1 canary ad(s) seen online today have no photos left"


def test_photos_on_no_known_cdn_are_written_unknown(db):
    add(db, "http", seen=T0 - 3 * DAY, images=["http://img.leboncoin.fr/a.jpg"])
    cdn = Cdn()
    result = run(db, cdn, T0)
    assert (result.checked, result.counts, cdn.asked) == (1, {"unknown": 1}, [])
    assert (row(db, "http")["check_status"], row(db, "http")["checked_at"]) == ("unknown", T0)


def test_the_batch_size_comes_from_the_environment(db, monkeypatch):
    for i in range(3):
        add(db, f"ad{i}", seen=T0 - 3 * DAY)
    monkeypatch.setenv("ARPENT_LIVENESS_BATCH", "2")
    assert liveness.batch_size() == 2
    cdn = Cdn()
    assert asyncio.run(liveness.run_once(now=T0, path=db, transport=cdn.transport)).checked == 2
    monkeypatch.setenv("ARPENT_LIVENESS_BATCH", "beaucoup")
    assert liveness.batch_size() == liveness.BATCH
    monkeypatch.setenv("ARPENT_LIVENESS_BATCH", "-5")
    assert liveness.batch_size() == 0
    assert run(db, cdn, T0, limit=-1).checked == 0


def test_nothing_due_asks_nothing(db):
    cdn = Cdn()
    assert run(db, cdn, T0).as_dict() == {"checked": 0, "present": 0, "missing": 0,
                                          "unknown": 0, "removed": 0, "tripped": None,
                                          "elapsed_s": 0.0}
    assert cdn.asked == []


@pytest.mark.parametrize(("missing", "present", "tripped"), [
    (8, 2, False),    # 80 %: at the ceiling, not over it
    (9, 1, True),
])
def test_the_ceiling_is_strict(monkeypatch, missing, present, tripped):
    monkeypatch.setattr(liveness, "MIN_FOR_SHARE", 10)
    results = {f"m{i}": "missing" for i in range(missing)}
    results |= {f"p{i}": "present" for i in range(present)}
    results["u"] = "unknown"  # not conclusive: not counted
    got = liveness._guard(results, set())
    assert (got is not None) == tripped
    if tripped:
        assert got == "90% of the photos asked are missing, over 80%"


def test_the_ceiling_needs_enough_answers(monkeypatch):
    monkeypatch.setattr(liveness, "MIN_FOR_SHARE", 10)
    assert liveness._guard({f"m{i}": "missing" for i in range(9)}, set()) is None
    assert liveness._guard({f"m{i}": "missing" for i in range(10)}, set()) is not None
    # A canary that answered present trips nothing; its answer is not counted.
    assert liveness._guard({"c": "present", "a": "missing"}, {"c"}) is None


# ---------- the ads without a photo

def test_an_old_ad_without_a_photo_leaves_the_site(db):
    add(db, "bare", seen=T0 - 8 * DAY, images=[])
    add(db, "pictured", seen=T0 - 8 * DAY)
    add(db, "recent", seen=T0 - 6 * DAY, images=[])
    assert liveness.retire_without_photos(now=T0, path=db) == 1
    gone = row(db, "bare")
    # Nobody saw it go: its last sighting is all we know. Its price stays.
    assert (gone["removed_at"], gone["check_status"]) == (T0 - 8 * DAY, "no_photo")
    assert (gone["gone_since"], gone["price"]) == (None, 100_000)
    assert store.days_online(gone) is None
    assert row(db, "pictured")["removed_at"] is None
    assert row(db, "recent")["removed_at"] is None
    assert liveness.retire_without_photos(now=T0, path=db) == 0  # once


def test_seven_days_unseen_is_not_yet_over_seven(db):
    add(db, "edge", seen=T0 - 7 * DAY, images=[])
    assert liveness.retire_without_photos(now=T0, path=db) == 0
    assert liveness.retire_without_photos(now=T0 + 1, path=db) == 1


def test_a_favourite_without_a_photo_stays(db):
    for ad_id in ("kept", "other"):
        add(db, ad_id, seen=T0 - 30 * DAY, images=[])
    assert liveness.retire_without_photos(iter(["kept", "unknown"]), now=T0, path=db) == 1
    assert row(db, "kept")["removed_at"] is None
    assert row(db, "other")["removed_at"] == T0 - 30 * DAY


def test_an_ad_already_removed_keeps_its_date(db):
    add(db, "swept", seen=T0 - 30 * DAY, images=[])
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE listings SET removed_at=? WHERE id='swept'", (T0 - 9 * DAY,))
    assert liveness.retire_without_photos(now=T0, path=db) == 0
    assert (row(db, "swept")["removed_at"], row(db, "swept")["check_status"]) == (T0 - 9 * DAY, None)


def test_a_search_that_sees_it_again_puts_it_back_with_its_photos(db):
    add(db, "back", seen=T0 - 30 * DAY, images=[])
    liveness.retire_without_photos(now=T0, path=db)
    add(db, "back", seen=T0)
    again = row(db, "back")
    assert (again["removed_at"], again["check_status"]) == (None, None)
    assert json.loads(again["images"]) == photos("back")


def test_retiring_uses_the_real_clock_and_the_default_file(db, monkeypatch):
    monkeypatch.setattr(store, "_DEFAULT_PATH", db)
    now = int(time.time())
    add(db, "old", seen=now - 8 * DAY, images=[])
    add(db, "new", seen=now - 6 * DAY, images=[])
    assert liveness.retire_without_photos() == 1
    assert row(db, "new")["removed_at"] is None


# ---------- the report and the CLI

def test_the_report_in_full(db):
    for ad_id, status in (("p", "present"), ("u", "unknown"), ("never", None)):
        add(db, ad_id, seen=T0 - 3 * DAY)
        with sqlite3.connect(db) as conn:
            conn.execute("UPDATE listings SET check_status=? WHERE id=?", (status, ad_id))
    add(db, "suspect", seen=T0 - 3 * DAY)
    add(db, "gone", seen=T0 - 3 * DAY)
    add(db, "swept", seen=T0 - 3 * DAY)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE listings SET check_status='missing', gone_votes=1, gone_since=? "
                     "WHERE id='suspect'", (T0,))
        # Removed by the photos 1,23456 days after its last sighting.
        conn.execute("UPDATE listings SET gone_since=?, removed_at=? WHERE id='gone'",
                     (T0 - 3 * DAY + 106666, T0 - 3 * DAY + 106666))
        # Removed by a sweep: not counted as removed by the photos.
        conn.execute("UPDATE listings SET removed_at=? WHERE id='swept'", (T0,))
    # Without a photo: two leave the site, one is still on it.
    add(db, "bare-1", seen=T0 - 8 * DAY, images=[])
    add(db, "bare-2", seen=T0 - 9 * DAY, images=[])
    liveness.retire_without_photos(now=T0, path=db)
    add(db, "bare-3", seen=T0 - DAY, images=[])
    assert liveness.report(path=db) == {
        "active_by_last_check": {"never": 2, "present": 1, "unknown": 1, "missing": 1},
        "suspects": 1, "removed_by_photos": 1,
        "active_without_photos": 1, "removed_without_photos": 2,
        "mean_days_last_seen_to_missing": 1.2,
    }


def test_the_report_of_an_empty_cache(db):
    assert liveness.report(path=db) == {
        "active_by_last_check": {}, "suspects": 0, "removed_by_photos": 0,
        "active_without_photos": 0, "removed_without_photos": 0,
        "mean_days_last_seen_to_missing": None}


@pytest.fixture
def root_logging(monkeypatch):
    """`main` replaces the root handlers (logs.setup): put them back."""
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield root
    root.handlers[:] = handlers
    root.setLevel(level)


def test_cli_report(db, monkeypatch, capsys, root_logging):
    monkeypatch.setattr(store, "_DEFAULT_PATH", db)
    assert liveness.main(["--report"]) == 0
    assert capsys.readouterr().out == json.dumps(liveness.report(path=db), indent=2) + "\n"
    assert root_logging.level == logging.INFO


def test_cli_pass(monkeypatch, capsys, root_logging):
    asked: list[object] = []

    async def fake(limit=None, **kw):
        asked.append(limit)
        return liveness.Pass(checked=2, tripped="why")

    monkeypatch.setattr(liveness, "run_once", fake)
    assert liveness.main(["--limit", "7", "-v"]) == 1
    assert asked == [7]
    out = capsys.readouterr().out
    assert out == json.dumps(liveness.Pass(checked=2, tripped="why").as_dict()) + "\n"
    assert root_logging.level == logging.DEBUG

    async def calm(limit=None, **kw):
        return liveness.Pass()

    monkeypatch.setattr(liveness, "run_once", calm)
    assert liveness.main([]) == 0


def test_favourites_fill_the_pass_in_whole_chunks_without_repeats(db, monkeypatch):
    monkeypatch.setattr(liveness, "_CHUNK", 2)
    for i in range(7):
        add(db, f"ad{i}", seen=T0 - (10 - i) * DAY)
    prio = ["ad6", "ad5", "ad4", "ad3", "ad2"]
    got = [r["id"] for r in liveness.due(10, now=T0, priority=prio, path=db)]
    assert sorted(got[:5]) == sorted(prio) and got[5:] == ["ad0", "ad1"]
    # A limit reached on a chunk's edge stops there, with a list.
    got = [r["id"] for r in liveness.due(2, now=T0, priority=prio, path=db)]
    assert sorted(got) == ["ad5", "ad6"]
    # Never more than the limit, whichever chunk fills it.
    assert len(liveness.due(3, now=T0, priority=prio, path=db)) == 3


def test_a_pass_checks_the_favourites_first(db):
    add(db, "oldest", seen=T0 - 9 * DAY)
    add(db, "favourite", seen=T0 - 3 * DAY)
    cdn = Cdn()
    asyncio.run(liveness.run_once(1, now=T0, priority=["favourite"], path=db,
                                  transport=cdn.transport))
    assert {url.split("/")[-2] for _, url in cdn.asked} == {"favourite"}


def test_a_pass_bounds_each_request_and_times_itself(db):
    add(db, "a", seen=T0 - 3 * DAY)
    timeouts: list[dict] = []

    def cdn(request: httpx.Request) -> httpx.Response:
        timeouts.append(request.extensions["timeout"])
        return httpx.Response(200)

    result = asyncio.run(liveness.run_once(10, now=T0, path=db,
                                           transport=httpx.MockTransport(cdn)))
    assert timeouts == [dict.fromkeys(("connect", "read", "write", "pool"),
                                      float(liveness.TIMEOUT_S))]
    assert 0 <= result.elapsed_s < 60


def test_elapsed_is_rounded_to_a_tenth():
    assert liveness.Pass(elapsed_s=1.26).as_dict()["elapsed_s"] == 1.3
    assert liveness.Pass(elapsed_s=1.24).as_dict()["elapsed_s"] == 1.2


def test_cli_help(capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "200")
    with pytest.raises(SystemExit):
        liveness.main(["--help"])
    out = capsys.readouterr().out
    assert out.startswith("usage: arpent.liveness ")
    lines = [line.strip() for line in out.splitlines()]
    assert liveness.DESCRIPTION in lines
    assert "--limit LIMIT  ads to check (ARPENT_LIVENESS_BATCH)" in lines
    assert "--report       the counts only, no request" in lines
