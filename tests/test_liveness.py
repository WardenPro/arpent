"""The photo check (arpent/liveness.py): a fake CDN, a real SQLite file.

The CDN is an `httpx.MockTransport` that answers from a set of live photo URLs,
so every rule is exercised offline: the verdicts, the two votes twelve hours
apart, a sighting that cancels them, and the guards against a CDN that changed.
"""
from __future__ import annotations

import asyncio
import json
import sqlite3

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

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked.append((request.method, str(request.url)))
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
    assert liveness.photo_urls(json.dumps(urls[:1])) == [urls[0]]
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
