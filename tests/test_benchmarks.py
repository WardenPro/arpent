"""Benchmarks of the explorer's hot paths on a 20 000-ad cache.

In the normal test run these execute once, as plain tests (CI passes
`--benchmark-disable`), so a crash still fails the PR. The `benchmark` CI job
runs them for real and keeps the JSON, so a regression shows up as a number
next to the previous one instead of a vague "the page feels slow".
"""
from __future__ import annotations

import random
import sqlite3
import time

import pytest

from arpent import store
from arpent.tools import cache_search, map_communes
from arpent.tools.cache_search import CacheQuery

from .test_web import LAT, LNG, world  # noqa: F401 — fixture re-export

N_ADS = 20_000
WORDS = ["vue", "mer", "balcon", "parking", "lumineux", "calme", "travaux", "jardin",
         "piscine", "cave", "ascenseur", "renove", "terrasse", "proche", "commerces"]


@pytest.fixture
def big_cache(world):  # noqa: F811
    rng = random.Random(7)
    now = int(time.time())
    rows = []
    for i in range(N_ADS):
        desc = " ".join(rng.choice(WORDS) for _ in range(40))
        rows.append((
            f"b{i}", "leboncoin", "for_sale", rng.choice(["apartment", "house"]),
            rng.uniform(20, 150), rng.randint(1, 6), rng.choice("ABCDEFG"),
            rng.uniform(40_000, 400_000), rng.choice(["private", "pro"]),
            f"Bien {i} {rng.choice(WORDS)}", f"https://example.test/b{i}",
            LAT + rng.uniform(-0.05, 0.05), LNG + rng.uniform(-0.05, 0.05),
            "54000", "Nancy", "54", "54395", now - rng.randint(0, 90) * 86400, now, desc,
        ))
    conn = sqlite3.connect(world / "listings.db")
    conn.executemany(
        """INSERT INTO listings (id, site, kind, property_type, surface, rooms, dpe, price,
               seller_kind, title, url, lat, lng, zipcode, city, department, insee_code,
               first_seen_at, last_seen_at, description)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        rows,
    )
    store._read_sales(conn)  # `upsert_listings` does it as it writes the ads
    conn.commit()
    conn.close()
    cache_search._has_images_column.cache_clear()
    cache_search.search(CacheQuery())   # warm the DuckDB connection
    yield
    cache_search._has_images_column.cache_clear()


def test_bench_first_page_recent(benchmark, big_cache):
    out = benchmark(cache_search.search, CacheQuery(page_size=20))
    assert out["total"] >= N_ADS


def test_bench_keywords_and_filters(benchmark, big_cache):
    cq = CacheQuery(q="vue mer, piscine", price_max=300_000, dpe_max="D", page_size=20)
    out = benchmark(cache_search.search, cq)
    assert out["total"] > 0


@pytest.fixture
def french_cache(big_cache, world):  # noqa: F811
    """The same ads written as French is: `big_cache` has no accent, and a search
    folds such a text without reading what it does to « é » or « m² »."""
    with sqlite3.connect(world / "listings.db") as conn:
        conn.execute("""UPDATE listings SET description =
            replace(replace(description, 'renove', 'rénové à neuf, 65 m²'), 'cave', 'cœur de ville')""")
    conn.close()


def test_bench_keywords_in_french_text(benchmark, french_cache):
    cq = CacheQuery(q="vue mer, 65 m2", price_max=300_000, dpe_max="D", page_size=20)
    out = benchmark(cache_search.search, cq)
    assert out["total"] > 0


def test_bench_ranked_by_discount(benchmark, big_cache):
    """The expensive one: scores the whole RANK_POOL against DVF."""
    out = benchmark.pedantic(cache_search.search, args=(CacheQuery(sort="discount"),),
                             rounds=3, iterations=1)
    assert out["ranked_within"] == cache_search.RANK_POOL


def test_bench_map_communes(benchmark, big_cache):
    """The Carte page asks this on every pan: cells, commune values, bubbles."""
    box = (LNG - 0.2, LAT - 0.2, LNG + 0.2, LAT + 0.2)
    out = benchmark(map_communes.communes, box, "for_sale")
    assert out["features"] and out["zone"]["ads"] >= N_ADS
