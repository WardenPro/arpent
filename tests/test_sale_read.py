"""What the words of a sale say of its price, read once and stored (`listings.sale_read`):
a search used to read the words of every ad again. The stored answer must never outlive
the words, nor the rules that read them."""
from __future__ import annotations

import sqlite3

import pytest

from arpent import duck, scoring, store
from arpent.sale_sql import ordinary_sql
from arpent.schemas import Listing, Money
from arpent.tools import cache_search
from arpent.tools.cache_search import CacheQuery
from arpent.web import data

from .test_cache_search import explorer  # noqa: F401 — fixture re-export
from .test_regression_listings import _insert, _row
from .test_store import v9_file
from .test_web import world  # noqa: F401 — fixture re-export

ORDINARY, WARNED = f"{scoring.SALE_RULES}:0", f"{scoring.SALE_RULES}:1"


def ad(lid: str, title: str = "T3", description: str | None = None, price: float = 100_000) -> Listing:
    return Listing(id=lid, site="leboncoin", title=title, url=f"https://example.test/{lid}",
                   description=description, price=Money(amount=price))


def marks(path) -> dict:
    with store._connect(path) as conn:
        return {r["id"]: r["sale_read"] for r in conn.execute("SELECT id, sale_read FROM listings")}


def test_a_sale_is_read_as_it_is_written(tmp_path):
    path = tmp_path / "l.db"
    store.upsert_listings([
        (ad("plain", description="Balcon"), {"kind": "for_sale"}),
        (ad("viager", description="Viager occupé"), {"kind": "for_sale"}),
        (ad("wanted", title="Cherche appartement"), {"kind": "for_sale"}),
        (ad("one-euro", price=1), {"kind": "for_sale"}),  # the price is not in the words
        (ad("rent", description="Viager"), {"kind": "for_rent"}),
    ], path=path)
    assert marks(path) == {"plain": ORDINARY, "viager": WARNED, "wanted": WARNED,
                           "one-euro": ORDINARY, "rent": None}


def test_an_ad_seen_again_is_read_on_the_words_it_keeps(tmp_path):
    path = tmp_path / "l.db"

    def seen(**words) -> str:
        store.upsert_listings([(ad("a", **words), {"kind": "for_sale"})], path=path)
        return marks(path)["a"]

    assert seen(description="Viager occupé") == WARNED
    assert seen(title="T3 lumineux") == WARNED  # a results page has no body: the old one stays
    assert seen(title="T3 lumineux", description="Vente classique") == ORDINARY
    assert seen(title="Viager : T3 lumineux") == WARNED


def test_only_the_ads_written_are_read(tmp_path):
    path = tmp_path / "l.db"
    store.upsert_listings([(ad("a"), {"kind": "for_sale"}), (ad("b"), {"kind": "for_sale"})], path=path)
    with store._connect(path) as conn:
        conn.execute("UPDATE listings SET sale_read = NULL")
    store.upsert_listings([(ad("b"), {"kind": "for_sale"})], path=path)
    assert marks(path) == {"a": None, "b": ORDINARY}


@pytest.mark.parametrize(("change", "kept"), [
    ("title = 'Viager'", False), ("description = 'Viager'", False), ("description = NULL", False),
    ("title = title, description = description", True), ("price = 90000", True)])
def test_words_changed_by_anyone_are_no_longer_read(tmp_path, change, kept):
    """An older build still running, say, which knows nothing of the column."""
    path = tmp_path / "l.db"
    store.upsert_listings([(ad(i, description="Balcon"), {"kind": "for_sale"}) for i in "ab"], path=path)
    conn = sqlite3.connect(path)
    conn.execute(f"UPDATE listings SET {change} WHERE id = 'a'")
    conn.commit()
    conn.close()
    assert marks(path) == {"a": ORDINARY if kept else None, "b": ORDINARY}


def test_the_ads_already_stored_are_read_when_the_file_is_opened(tmp_path):
    """A v9 file, then one read with other rules: the next process reads them again."""
    path = tmp_path / "v9.db"
    v9_file(path)
    conn = sqlite3.connect(path)
    conn.executemany("INSERT INTO listings (id, site, kind, title, description, first_seen_at, "
                     "last_seen_at) VALUES (?, 'leboncoin', ?, ?, ?, 1, 1)",
                     [("plain", "for_sale", "T3", None), ("viager", "for_sale", "T3", "Viager"),
                      ("mute", "for_sale", None, None), ("rent", "for_rent", "T3", "Viager")])
    conn.commit()
    conn.close()
    read = {"plain": ORDINARY, "viager": WARNED, "mute": ORDINARY, "rent": None}
    assert marks(path) == read
    with store._connect(path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == store.SCHEMA_VERSION
        conn.execute("UPDATE listings SET sale_read = '00000000:0' WHERE kind = 'for_sale'")
    store._initialized.clear()
    assert marks(path) == read


def test_the_mark_names_the_rules_that_gave_it():
    rules, _, warned = scoring.sale_mark("T3", "Viager").partition(":")
    assert (rules, warned) == (scoring.SALE_RULES, "1")
    assert len(rules) == 8 and int(rules, 16) >= 0
    assert scoring.sale_mark(None, None) == ORDINARY


# ---------------------------------------------------------------- the search


@pytest.fixture
def sales(explorer):  # noqa: F811
    """Two sales of a town of their own: 100 000 € for 50 m², and a 1 000 € viager."""
    path = explorer / "listings.db"
    _insert(path, [_row("lue_plain", city="Lue", price=100_000.0, surface=50.0),
                   _row("lue_viager", city="Lue", price=1_000.0, surface=50.0, description="Viager occupé")])

    def mark(**by_id):
        conn = sqlite3.connect(path)
        conn.executemany("UPDATE listings SET sale_read = ? WHERE id = ?",
                         [(m, lid) for lid, m in by_id.items()])
        conn.commit()
        conn.close()
        duck.close()
    duck.close()
    yield mark
    duck.close()


def medians(**kw) -> tuple:
    found = cache_search.search(CacheQuery(city="Lue", **kw))
    assert found["total"] == 2
    return found["median_price"], found["median_ppsqm"]


def test_the_totals_use_what_the_store_read_without_reading_the_words(sales, monkeypatch):
    asked = []
    query = cache_search.query
    monkeypatch.setattr(cache_search, "query", lambda sql, params=(): asked.append(sql) or query(sql, params))
    sales(lue_plain=ORDINARY, lue_viager=WARNED)
    assert medians() == (100_000, 2_000)
    totals = [sql for sql in asked if "median" in sql]
    assert len(totals) == 1 and "description" not in totals[0]
    # The proof that the words were not looked at: marks that say the opposite of them.
    sales(lue_plain=WARNED, lue_viager=ORDINARY)
    assert medians() == (1_000, 20)


@pytest.mark.parametrize("unread", [None, "00000000:0"])
def test_an_ad_not_read_yet_is_read_by_the_search(sales, unread):
    sales(lue_plain=ORDINARY, lue_viager=unread)
    assert medians() == (100_000, 2_000)
    # The other ad keeps its mark, whatever its words.
    sales(lue_plain=WARNED, lue_viager=unread)
    assert medians() == (None, None)


def test_a_ranked_keyword_search_uses_the_marks_too(sales):
    sales(lue_plain=WARNED, lue_viager=ORDINARY)
    assert medians(q="annonce", sort="relevance") == (1_000, 20)
    sales(lue_plain=ORDINARY, lue_viager=None)
    assert medians(q="annonce", sort="relevance") == (100_000, 2_000)


def test_the_price_per_m2_sort_puts_the_prices_that_do_not_compare_last(sales):
    def order(sort):
        return [c["id"] for c in cache_search.search(CacheQuery(city="Lue", sort=sort))["listings"]]

    for viager in (WARNED, None):
        sales(lue_plain=ORDINARY, lue_viager=viager)
        assert order("ppsqm_asc") == order("ppsqm_desc") == ["lue_plain", "lue_viager"]
    sales(lue_plain=ORDINARY, lue_viager=ORDINARY)
    assert order("ppsqm_asc") == ["lue_viager", "lue_plain"]


def test_a_file_without_the_column_is_searched_all_the_same(sales, monkeypatch):
    """The site opens the file read-only, maybe before the store migrated it."""
    sales(lue_plain=WARNED, lue_viager=ORDINARY)
    for module in (cache_search, data):
        monkeypatch.setattr(module, "has_listing_column", lambda name: name != "sale_read")
    asked = []
    query = cache_search.query
    monkeypatch.setattr(cache_search, "query", lambda sql, params=(): asked.append(sql) or query(sql, params))
    assert medians() == (100_000, 2_000)
    assert not [sql for sql in asked if "sale_read" in sql]


@pytest.mark.parametrize("sort", [None, "recent", "unknown"])
def test_no_sort_or_an_unknown_one_is_the_most_recent_first(sort):
    assert data.sort_sql(sort) == "last_seen_at DESC"


def read_all(sales, explorer):  # noqa: F811
    """Mark every sale of the file, as the store leaves it, then the two of the test."""
    conn = sqlite3.connect(explorer / "listings.db")
    conn.execute("UPDATE listings SET sale_read = ? WHERE kind = 'for_sale'", (ORDINARY,))
    conn.commit()
    conn.close()
    sales(lue_plain=ORDINARY, lue_viager=WARNED)


def test_the_site_reads_the_words_only_while_an_ad_is_unread(sales, explorer, monkeypatch):  # noqa: F811
    """Planning the reading of words costs more than the rest of a search."""
    read_all(sales, explorer)
    assert data.site_comparable_sql() == data.STORED_COMPARABLE
    for unread in (None, "00000000:0"):
        sales(lue_viager=unread)
        assert data.site_comparable_sql() == data.comparable_sql() != data.STORED_COMPARABLE
    # A file not migrated has no mark to ask about.
    monkeypatch.setattr(data, "has_listing_column", lambda name: name != "sale_read")
    monkeypatch.setattr(data, "query", lambda *a: pytest.fail("no column to look into"))
    assert data.site_comparable_sql() == data.comparable_sql()


def test_a_search_that_needs_no_words_does_not_ask_for_them(sales, explorer, monkeypatch):  # noqa: F811
    read_all(sales, explorer)
    asked = []
    for module in (cache_search, data):
        query = module.query
        monkeypatch.setattr(module, "query",
                            lambda sql, params=(), query=query: asked.append(sql) or query(sql, params))
    assert medians(q="annonce", sort="relevance") == (100_000, 2_000)
    assert medians(sort="ppsqm_asc") == (100_000, 2_000)
    assert asked and not [sql for sql in asked if ordinary_sql() in sql]
