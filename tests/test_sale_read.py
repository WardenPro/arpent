"""What the words of a sale say of its price, read once and stored (`listings.sale_read`):
a search used to read the words of every ad again. The stored answer must never outlive
the words, nor the rules that read them."""
from __future__ import annotations

import json
import sqlite3

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from arpent import duck, scoring, store
from arpent.schemas import Listing, Money
from arpent.tools import cache_search
from arpent.tools.cache_search import CacheQuery
from arpent.web import data

from .hypothesis_profiles import examples
from .test_cache_search import NOW, explorer  # noqa: F401 — fixture re-export
from .test_regression_listings import _insert, _row
from .test_store import v9_file
from .test_web import LAT, LNG, world  # noqa: F401 — fixture re-export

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


# ---------------------------------------------------------------- the warning
#
# `scoring.sale_warning` used to read the words of every ad of every answer. A row now
# carries what the store read in them, and the answers must be the ones of before.

VIAGER = {"kind": "for_sale", "price": 90_000, "title": "T3", "description": "Viager occupé"}
WANTED = {**VIAGER, "title": "Cherche appartement", "description": None}
# Marks that say nothing of the words: the one that warns, none, other rules, near misses.
UNREAD = (WARNED, None, "00000000:0", "00000000:1", "", f"{ORDINARY} ", f"{scoring.SALE_RULES}:", 0)


@pytest.mark.parametrize(("row", "by_the_mark", "by_the_words"), [
    (VIAGER, None, "Viager"),
    (WANTED, None, "Demande d’achat"),
    ({**VIAGER, "price": 1}, "Prix symbolique", "Prix symbolique"),  # not in the mark
    ({**WANTED, "price": 1}, "Prix symbolique", "Demande d’achat"),
    ({**VIAGER, "price": None}, None, "Viager"),
    ({**VIAGER, "kind": "for_rent"}, None, None),
    ({**VIAGER, "description": "Balcon"}, None, None),
])
def test_words_the_store_found_ordinary_are_not_read_again(row, by_the_mark, by_the_words):
    """The proof that they are not: a mark that says the opposite of the words."""
    assert scoring.sale_warning({**row, "sale_read": ORDINARY}) == by_the_mark
    assert scoring.sale_warning(row) == by_the_words
    for mark in UNREAD:
        assert scoring.sale_warning({**row, "sale_read": mark}) == by_the_words, mark


# Words that warn, words that deny them, the three letters `str.lower` does not fold as
# `re.I` does, and anything else.
_WORDS = st.lists(
    st.sampled_from([
        "viager", "Viager", "VİAGER", "vıager", "uſufruit", "bouquet et rente", "rente viagère",
        "occupé par le vendeur", "libre à la vente", "vente à terme", "bouquet", "mensualités",
        "nue-propriété", "usufruit", "démembrement", "vente aux enchères", "licitation",
        "adjudication", "pas de", "sans", "aucun", "ni", ": non", "Cherche", "Recherche",
        "je cherche à acheter une", "appartement", "maison", "T3", "balcon", "\n", ".", ",",
    ]) | st.text(max_size=6),
    max_size=10,
).flatmap(lambda words: st.sampled_from([" ", "", "\n"]).map(lambda gap: gap.join(words)))
_PRICES = st.none() | st.sampled_from([0, 1, 1.0, 2, 90_000.0]) | st.floats()


@given(title=st.none() | _WORDS, description=st.none() | _WORDS, price=_PRICES,
       kind=st.sampled_from(["for_sale", "for_sale", "for_rent", "car", None]))
@settings(max_examples=examples(300))
def test_the_mark_of_the_store_never_changes_the_warning(title, description, price, kind):
    row = {"kind": kind, "price": price, "title": title, "description": description}
    before = scoring.sale_warning(row)
    assert (scoring.sale_mark(title, description) == ORDINARY) is (
        scoring.sale_warning({**row, "kind": "for_sale", "price": None}) is None)
    for mark in (scoring.sale_mark(title, description), *UNREAD):
        assert scoring.sale_warning({**row, "sale_read": mark}) == before, mark


# ---------------------------------------------------------------- the answers

BOX = (LNG - 0.2, LAT - 0.2, LNG + 0.2, LAT + 0.2)
SALES = [
    _row("lue_plain", title="T3 lumineux", description="Balcon", last_seen_at=NOW - 10),
    _row("lue_viager", description="Viager occupé", price=60_000.0, last_seen_at=NOW - 11),
    _row("lue_wanted", title="Cherche appartement", last_seen_at=NOW - 12),
    _row("lue_euro", price=1.0, last_seen_at=NOW - 13),
    _row("lue_denied", description="Pas de viager, vente classique.", last_seen_at=NOW - 14),
]
ASKED = ["lue_plain", "lue_viager", "lue_wanted", "lue_euro", "lue_denied", "viager", "rent-0", "c3-0"]


def answers(ids=ASKED) -> dict:
    """What the site answers about the ads: the list of the map as it sorts it, the page
    of each ad, the cards of the explorer and of the assistant."""
    out = {
        "map": data.listings(BOX, kind=None),
        "ppsqm": data.listings(BOX, sort="ppsqm_asc", keep_description=True),
        "unscored": data.listings(BOX, scored=False, filters={"price_max": "250000"}),
        "pages": [data.listing(i) for i in ids],
        "cards": cache_search.cards(ids),
        "discount": cache_search.search(CacheQuery(sort="discount", page_size=100)),
        "relevance": cache_search.search(CacheQuery(q="viager", sort="relevance", page_size=100)),
    }
    assert "sale_read" not in json.dumps(out).lower()  # the note of the store stays inside
    return out


def before(ids=ASKED) -> dict:
    """The answers of before: every word read again, whatever the store said of it."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(scoring, "ORDINARY_WORDS", "no mark is this")
        return answers(ids)


def same(now: dict, then: dict) -> bool:
    """To the byte: the same ads, in the same order, with the same fields in the same order."""
    return json.dumps(now, ensure_ascii=False) == json.dumps(then, ensure_ascii=False)


def write(path, sql: str, params: tuple = ()) -> None:
    """As a program that knows nothing of the store does: an older build, say."""
    conn = sqlite3.connect(path)
    conn.execute(sql, params)
    conn.commit()
    conn.close()


def not_migrated(path, monkeypatch):
    """The same ads in a file from before the column, opened as the site opens it."""
    old = path.with_name("v9.db")
    old.unlink(missing_ok=True)
    v9_file(old)
    conn = sqlite3.connect(old)
    columns = ", ".join(c[1] for c in conn.execute("PRAGMA table_info(listings)"))
    conn.execute("ATTACH ? AS migrated", (str(path),))
    conn.execute(f"INSERT INTO listings ({columns}) SELECT {columns} FROM migrated.listings ORDER BY rowid")
    conn.commit()
    conn.close()
    monkeypatch.setattr(duck, "LISTINGS_DB", old)
    duck.close()
    assert not duck.has_listing_column("sale_read")
    return old


@pytest.fixture
def stored(explorer, cars_on):  # noqa: F811
    """The explorer's world, with five sales of its own, once the store has opened the
    file: each sale read, and the trigger that forgets a reading in place."""
    path = explorer / "listings.db"
    _insert(path, SALES)
    with store._connect(path):
        pass
    duck.close()
    assert marks(path)["lue_plain"] == ORDINARY and marks(path)["lue_viager"] == WARNED
    yield path
    duck.close()


def warnings(cards: list[dict]) -> dict:
    return {c["id"]: c.get("price_warning") for c in cards if c["id"].startswith("lue_")}


def test_the_answers_are_those_of_before(stored):
    now = answers()
    assert same(now, before())
    assert [p["listing"]["kind"] for p in now["pages"]] == [*["for_sale"] * 6, "for_rent", "car"]
    said = {"lue_plain": None, "lue_viager": "Viager", "lue_wanted": "Demande d’achat",
            "lue_euro": "Prix symbolique", "lue_denied": None}
    for cards in (now["map"]["listings"], now["ppsqm"]["listings"], now["unscored"]["listings"],
                  now["cards"], now["discount"]["listings"], [p["listing"] for p in now["pages"]]):
        assert warnings(cards) == said


def test_the_answers_use_what_the_store_read_without_reading_the_words(stored):
    """Marks that say the opposite of the words: the ordinary one is believed, by the list
    of the map, by the page of the ad and by the explorer; the one that warns is not."""
    write(stored, "UPDATE listings SET sale_read = ? WHERE id IN ('lue_viager', 'lue_wanted', 'lue_euro')",
          (ORDINARY,))
    write(stored, "UPDATE listings SET sale_read = ? WHERE id = 'lue_plain'", (WARNED,))
    now = answers()
    said = {"lue_plain": None, "lue_viager": None, "lue_wanted": None,
            "lue_euro": "Prix symbolique", "lue_denied": None}
    for cards in (now["map"]["listings"], now["ppsqm"]["listings"], now["unscored"]["listings"],
                  now["cards"], now["discount"]["listings"], [p["listing"] for p in now["pages"]]):
        assert warnings(cards) == said
    # Not only the message: the viager is valued as any sale, here and on its page.
    by_id = {c["id"]: c for c in now["map"]["listings"]}
    assert by_id["lue_viager"]["market"] == by_id["lue_plain"]["market"]
    assert now["pages"][1]["scoring"]["market"] == now["pages"][0]["scoring"]["market"]
    assert not same(now, before())


@pytest.mark.parametrize("stale", [None, "00000000:0"])
def test_a_sale_not_read_yet_is_read_by_the_answer(stored, stale):
    write(stored, "UPDATE listings SET sale_read = ? WHERE kind = 'for_sale'", (stale,))
    now = answers()
    assert same(now, before())
    assert warnings(now["map"]["listings"])["lue_viager"] == "Viager"


def test_words_that_just_changed_are_read_again(stored):
    """Changed by a program that does not read them: the trigger forgets the reading, and
    the answer reads the new words until the store does."""
    write(stored, "UPDATE listings SET description = 'Vente en nue-propriété' WHERE id = 'lue_plain'")
    write(stored, "UPDATE listings SET description = 'Vente classique' WHERE id = 'lue_viager'")
    assert marks(stored)["lue_plain"] is None and marks(stored)["lue_viager"] is None
    now = answers()
    assert same(now, before())
    assert warnings(now["cards"]) == {
        "lue_plain": "Nue-propriété", "lue_viager": None, "lue_wanted": "Demande d’achat",
        "lue_euro": "Prix symbolique", "lue_denied": None}
    # Changed by the store, which reads them as it writes them.
    store.upsert_listings([(ad("lue_denied", description="Vente aux enchères publiques"),
                            {"kind": "for_sale"})], path=stored)
    assert marks(stored)["lue_denied"] == WARNED
    now = answers()
    assert same(now, before())
    assert warnings(now["cards"])["lue_denied"] == "Vente aux enchères"


def test_a_file_not_migrated_answers_the_same(stored, monkeypatch):
    """The site opens the file read-only, maybe before the store added the column: it
    must not name it, and reads the words as it always did."""
    now = answers()
    not_migrated(stored, monkeypatch)
    assert "sale_read" not in data.listing_columns()
    assert same(answers(), now)


_AD = st.fixed_dictionaries({
    "title": st.none() | _WORDS, "description": st.none() | _WORDS,
    "price": st.none() | st.sampled_from([0.0, 1.0, 2.0, 60_000.0, 100_000.0]),
    "kind": st.sampled_from(["for_sale", "for_sale", "for_sale", "for_rent"]),
    "surface": st.none() | st.sampled_from([55.0, 64.0]),
})


@given(ads=st.lists(_AD, min_size=1, max_size=5), reworded=_AD, data_=st.data())
@settings(max_examples=examples(6), deadline=None,
          suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_any_ads_get_the_answers_of_before(stored, ads, reworded, data_):
    """Any ads: as the store read them, in a file it has not migrated, then with words
    changed behind its back. Five rounds of answers an example: a small budget."""
    ids = [f"any{i}" for i in range(len(ads))]
    write(stored, "DELETE FROM listings WHERE id LIKE 'any%'")
    _insert(stored, [_row(i, last_seen_at=NOW - 100 - n, **fields)
                     for n, (i, fields) in enumerate(zip(ids, ads, strict=True))])
    with store._connect(stored) as conn:
        store._read_sales(conn)
    read = marks(stored)
    for i, fields in zip(ids, ads, strict=True):
        assert read[i] == (scoring.sale_mark(fields["title"], fields["description"])
                           if fields["kind"] == "for_sale" else None)
    now = answers(ids)
    assert same(now, before(ids))
    with pytest.MonkeyPatch.context() as patch:
        not_migrated(stored, patch)
        old = answers(ids)
    duck.close()
    # The price per m² sort of an unread file reads the words in SQL: not this change.
    assert all(same(old[k], now[k]) for k in ("map", "unscored", "pages", "cards", "discount"))

    changed = data_.draw(st.sampled_from(ids))
    write(stored, "UPDATE listings SET title = ?, description = ? WHERE id = ?",
          (reworded["title"], reworded["description"], changed))
    kept = (reworded["title"], reworded["description"]) == (
        ads[ids.index(changed)]["title"], ads[ids.index(changed)]["description"])
    assert kept or marks(stored)[changed] is None
    assert same(answers(ids), before(ids))
