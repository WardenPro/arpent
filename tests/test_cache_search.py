"""`search_cache`: free search of the local cache (lot 1 of docs/PLAN-WEB.md).

Runs on the same DuckDB + SQLite world as the map tests, plus a handful of
ads written for the explorer: photos, sea-view wording, a pro seller, a DPE
spread and a second department.
"""
from __future__ import annotations

import functools
import json
import sqlite3
import time
from contextlib import closing

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st
from pydantic import ValidationError

from arpent import store
from arpent.tools import cache_search, keywords
from arpent.tools.cache_search import CacheQuery

from .hypothesis_profiles import examples
from .test_web import LAT, LNG, world  # noqa: F401 — fixture re-export

NOW = int(time.time())
PHOTOS = [f"https://img.leboncoin.fr/api/v1/lbcpb1/images/{i}.jpg" for i in range(5)]

_COLUMNS = """id, site, kind, property_type, surface, rooms, dpe, price, seller_kind,
              title, url, lat, lng, zipcode, city, department, insee_code,
              first_seen_at, last_seen_at, description, images"""


def _ad(lid, price, *, title, desc="", dpe="C", seller="private", dept="54",
        zipcode="54000", city="Nancy", images=None, first_seen=None, surface=50.0,
        lat=LAT + 0.003, lng=LNG + 0.003):
    return (lid, "leboncoin", "for_sale", "apartment", surface, 2, dpe, price, seller,
            title, f"https://www.leboncoin.fr/ad/{lid}", lat, lng, zipcode, city,
            dept, "54395", first_seen or NOW - 86400 * 10, NOW, desc,
            json.dumps(images) if images is not None else None)


EXPLORER_ADS = [
    _ad("seaview", 90_000, title="Appartement lumineux",
        desc="Superbe vue imprenable sur la mer, balcon.", images=PHOTOS, dpe="B"),
    _ad("commerce", 95_000, title="Local proche commerces",
        desc="Idéal commerce, pas de mer à l'horizon.", dpe="F"),
    _ad("pro-flat", 120_000, title="T2 vue mer en agence", seller="pro", dpe="A",
        first_seen=NOW - 3600),
    _ad("far-away", 200_000, title="Appartement Strasbourg", dept="67", zipcode="67000",
        city="Strasbourg", lat=48.58, lng=7.75, dpe="G"),
    _ad("bad-images", 99_000, title="Photos cassées", images=None),
]


@pytest.fixture
def explorer(world):  # noqa: F811 — pytest fixture injection
    conn = sqlite3.connect(world / "listings.db")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(listings)")}
    assert "images" in cols  # store._SCHEMA is at v5
    conn.executemany(
        f"INSERT INTO listings ({_COLUMNS}) VALUES ({','.join('?' * 21)})", EXPLORER_ADS
    )
    conn.execute("UPDATE listings SET images = '{not json' WHERE id = 'bad-images'")
    store._read_sales(conn)  # as `upsert_listings` does: an unread sale is in no median
    conn.commit()
    conn.close()
    cache_search._has_images_column.cache_clear()
    yield world
    cache_search._has_images_column.cache_clear()


_QUERY = cache_search.query


def ids(result):
    return [l["id"] for l in result["listings"]]


# --------------------------------------------------------------- keywords

@pytest.mark.parametrize("text,hit", [
    ("Superbe vue imprenable sur la mer", True),
    ("vue mer", True),
    ("VUE sur MER", True),
    ("la mer et une belle vue", False),           # wrong order
    ("vue sur la grande et belle mer", False),    # more than 3 words apart
    ("proche commerce", False),                   # "mer" inside a word
])
def test_keyword_pattern_reads_like_a_person(text, hit):
    import re

    from arpent.text import fold
    pat = keywords.pattern(keywords.terms("vue mer")[0])
    assert bool(re.search(pat, fold(text))) is hit


def test_terms_fold_and_cap():
    assert keywords.terms("Vue Mer, Piscine") == [["vue", "mer"], ["piscine"]]
    assert keywords.terms("Cœur, ŒUVRE Lætitia Ǽ") == [["coeur"], ["oeuvre", "laetitia", "ae"]]
    assert keywords.terms("   ,  ") == []
    assert len(keywords.terms(",".join(["a"] * 50))) == keywords.MAX_TERMS


def test_the_query_and_the_text_spell_ligatures_alike():
    from arpent import text, wordindex

    from .test_wordindex import with_shortcut

    assert wordindex.folded("  CŒUR  d'Ægir ") == "  coeur  d'aegir "
    assert keywords.terms("  CŒUR  d'Ægir ") == [["coeur", "d", "aegir"]]
    # `fold` itself keeps them: the labels and names compared with it are stored that way.
    assert text.fold("Cœur") == "cœur"
    assert text.sql_fold_spelled("x") == with_shortcut("x")
    assert keywords.HAYSTACK == text.sql_fold_spelled(
        "coalesce(title, '') || ' ' || coalesce(description, '')")


@pytest.mark.parametrize("kind", ["for_sale", "for_rent"])
def test_a_keyword_search_reads_the_texts_once_whatever_the_page(explorer, monkeypatch, kind):
    """One scan counts the matches and picks the ads, which are then read by key."""
    with closing(sqlite3.connect(explorer / "listings.db")) as conn, conn:
        conn.executemany(
            f"INSERT INTO listings ({_COLUMNS}) VALUES ({','.join('?' * 21)})",
            [tuple({"id": f"key-{i}", "kind": kind, "last_seen_at": 1_000 + i // 2,
                    "price": 100_000 + i}.get(c.strip(), v)
                   for c, v in zip(_COLUMNS.split(","), EXPLORER_ADS[0], strict=True))
             for i in range(7)])
    reads = []
    monkeypatch.setattr(cache_search, "query",
                        lambda sql, params=(): reads.append("regexp_matches" in sql) or _QUERY(sql, params))

    def search(**asked):
        reads.clear()
        out = cache_search.search(CacheQuery(kind=kind, q="vue mer", **asked))
        return out, sum(reads)

    whole = [f"key-{i}" for i in (6, 4, 5, 2, 3, 0, 1)]
    first, n = search(page_size=3)
    assert n == 1
    pages = [search(page_size=3, page=page) for page in range(2, 9)]
    found = ids(first) + [i for out, _ in pages for i in ids(out)]
    assert [i for i in found if i.startswith("key-")] == whole
    assert len(found) == len(set(found)) == first["total"] and len(ids(first)) == 3
    assert [n for _, n in pages] == [1] * 7
    totals = ("total", "median_price", "median_ppsqm", "unread_sales", "ranked_within")
    assert all([out[k] for k in totals] == [first[k] for k in totals] for out, _ in pages)
    cheapest, n = search(sort="price_asc", page_size=50)
    prices = [ad["price"] for ad in cheapest["listings"]]
    assert n == 1 and prices == sorted(prices) and sorted(ids(cheapest)) == sorted(found)
    assert cache_search.search(CacheQuery(kind=kind, q="introuvable"))["listings"] == []


def test_long_excerpts_preserve_separate_matches_in_source_order():
    msg = ("Début du texte. " * 120 + "Vue imprenable sur la MÉR. " + "Jardin. " * 250
           + "Piscine interdite par la copropriété.")
    excerpt = keywords.excerpt(msg, "piscine, vue mer, piscine", 1000)
    assert 990 <= len(excerpt) <= 1000 and excerpt.startswith("Début du texte.")
    assert excerpt.index("Vue imprenable sur la MÉR.") < excerpt.index("Piscine interdite")
    assert excerpt.count("Piscine") == 1
    assert keywords.excerpt(msg, "Début, absent", 1000) == keywords.excerpt(msg, None, 1000)


def test_excerpt_limits_preserve_short_text_and_compact_whitespace_only_if_needed():
    assert keywords.excerpt("T3\n  à Nancy", None, 12) == "T3\n  à Nancy"
    assert keywords.excerpt("T3\n  à Nancy", None, 10) == "T3 à Nancy"
    assert keywords.excerpt("1234567890", None, 8) == "1234567…"


@pytest.mark.parametrize("prefix", ["a\u0301 " * 900, "ﬂ" * 800, "salle à manger " * 150,
                                    "œ" * 800, "Æ " * 450])
def test_excerpt_points_into_the_original_text_after_folding(prefix):
    detail = "Sans piscine. "
    text = prefix + " " + detail + "Jardin. " * 200
    result = keywords.excerpt(text, "piscine", 500)
    assert detail in result and len(result) <= 500
    text = prefix + " piscine"
    assert keywords._matches(text, "piscine") == [(len(text), len(prefix) + 1)]


def test_a_ligature_reads_as_its_letters_in_titles_and_excerpts():
    assert keywords.title_hits("Coup de cœur", "coeur, coup de cœur, c, ur") == 2
    assert keywords.title_hits("Coup de coeur à Ægir", "cœur, aegir, æ") == 2
    passage = "Un vrai coup de cœur : chef-d'œuvre signé."
    text = "Début. " * 300 + passage + " Jardin." * 300
    for q in ("coeur", "cœur", "chef d oeuvre", "Œuvre"):
        assert passage in keywords.excerpt(text, q, 300), q
    assert passage not in keywords.excerpt(text, "ur", 300)
    (end, start), = keywords._matches(text, "coeur")
    assert text[start:end].strip() == "cœur"


def test_excerpt_spends_space_on_distinct_passages_only():
    msg = "x" * 400 + " Bord de mer. " + "y" * 400 + " Commerces. Sans piscine. Terrasse."
    out = keywords.excerpt(msg, "mer, terrasse, piscine", 400)
    assert out.index("Bord de mer.") < out.index("Sans piscine.")
    assert out.count("Terrasse.") == 1 and out.endswith("Terrasse.")
    assert out.count("…") == 2
    assert len(out) == 400


def test_overlapping_passages_preserve_negation_and_words_at_their_join():
    # At 192 characters the 2nd window starts on "piscine". Its own
    # window must still reach back to "Sans", without duplicating text.
    detail = "Sans piscine en bois terrasse plein sud."
    text = "a" * 300 + " " + detail
    out = keywords.excerpt(text, "piscine, terrasse", 192)
    assert out.endswith(detail) and out.count("piscine") == 1
    assert len(out) <= 192
    # A passage that reaches the exact end needs no trailing ellipsis.
    edge = "a" * 300 + " piscine " + "b" * 56
    assert keywords.excerpt(edge, "piscine", 192).endswith(" piscine " + "b" * 56)


def test_long_phrase_keeps_the_last_word_in_a_narrow_passage():
    phrase = "piscine extérieure entièrement rénovée"
    text = "x" * 300 + " " + phrase + " " + "y" * 300 + " garage"
    assert phrase in keywords.excerpt(text, "piscine rénovée, garage", 192)


def test_excerpt_preserves_as_much_of_the_opening_as_the_matching_passage_allows():
    text = "a" * 1300 + " Sans piscine. " + "z" * 400
    # One third of the passage gives context before the keyword. Both
    # ellipses and the separator count towards the character limit.
    for limit, width in ((200, 100), (1000, 240)):
        start = text.index("piscine") - width // 3
        expected = "a" * (limit - width - 3) + "… " + text[start:start + width] + "…"
        assert keywords.excerpt(text, "piscine", limit) == expected
    on_edge = "x" * 152 + " piscine" + " y" * 120
    assert keywords.excerpt(on_edge, "piscine", 161) == on_edge[:160] + "…"
    assert "… " in keywords.excerpt(on_edge, "piscine", 160)
    assert keywords.excerpt("1234 6789", None, 6) == "1234…"


def test_excerpt_does_not_fold_a_long_description_without_keywords(monkeypatch):
    def unexpected(text):
        pytest.fail("A description without a keyword needs no accent folding")

    monkeypatch.setattr(keywords, "fold", unexpected)
    assert keywords.excerpt("a" * 4000, None, 256) == "a" * 255 + "…"


def test_excerpt_folds_the_long_body_only_once_when_offsets_are_aligned(monkeypatch):
    from unittest.mock import Mock

    spy = Mock(wraps=keywords.fold)
    monkeypatch.setattr(keywords, "fold", spy)
    text = "é" * 5000 + " SANS PISCINE"
    assert keywords.excerpt(text, "piscine", 400).endswith("SANS PISCINE")
    assert [c.args[0] for c in spy.call_args_list if len(c.args[0]) > 200] == [text]


@given(st.text(max_size=300))
@settings(max_examples=examples(200), deadline=None)
def test_any_query_yields_metacharacter_free_patterns(q):
    """Property: whatever is typed, the pattern holds only \\w words and our
    own fixed syntax — a user can never smuggle regex into the SQL."""
    for words in keywords.terms(q):
        assert all(w.isalnum() or "_" in w for w in words)
        assert len(words) <= keywords.MAX_WORDS
    sql, params = keywords.keyword_sql(q)
    # With an index: the ads it found, the ads it cannot answer for, and the patterns twice.
    assert sql.count("?") == len(params) <= 2 * keywords.MAX_TERMS + 2


# ------------------------------------------------------------ validation

@pytest.mark.parametrize("bad", [
    {"page_size": 0}, {"page_size": 101}, {"page": 0}, {"zipcode": "75"},
    {"department": "999x"}, {"near": "48.0"}, {"near": "91,2"}, {"near": "48,181"},
    {"radius_km": 0}, {"kind": "boat"},
    {"dpe_max": "H"}, {"q": "x" * 201},
])
def test_rejects_out_of_contract_queries(bad):
    with pytest.raises(ValidationError):
        CacheQuery(**bad)


# ----------------------------------------------------------------- search

def test_keyword_search_finds_sea_views_only(explorer):
    result = cache_search.search(CacheQuery(q="vue mer"))
    assert set(ids(result)) == {"seaview", "pro-flat"}
    assert result["total"] == 2


def test_summary_counts_all_matches_not_just_the_page(explorer):
    result = cache_search.search(CacheQuery(page_size=1))
    assert len(result["listings"]) == 1
    assert result["total"] > 1
    assert result["median_price"] and result["median_ppsqm"]


def test_pagination_has_no_overlap_and_no_gap(explorer):
    total = cache_search.search(CacheQuery())["total"]
    seen = []
    for page in range(1, total + 1):
        seen += ids(cache_search.search(CacheQuery(page=page, page_size=1)))
    assert len(seen) == len(set(seen)) == total


def test_department_and_seller_and_dpe_filters(explorer):
    assert ids(cache_search.search(CacheQuery(department="67"))) == ["far-away"]
    assert ids(cache_search.search(CacheQuery(seller_kind="pro"))) == ["pro-flat"]
    better_than_c = ids(cache_search.search(CacheQuery(dpe_max="B", q="vue mer")))
    assert set(better_than_c) == {"seaview", "pro-flat"}
    assert "far-away" not in ids(cache_search.search(CacheQuery(dpe_max="F")))


def test_near_filter_is_a_circle(explorer):
    near_nancy = ids(cache_search.search(
        CacheQuery(near=f"{LAT},{LNG}", radius_km=5, page_size=100)))
    assert "seaview" in near_nancy
    assert "far-away" not in near_nancy


def test_cards_carry_photos_excerpt_badges_and_market(explorer):
    by_id = {l["id"]: l for l in cache_search.search(CacheQuery(page_size=100))["listings"]}
    sea = by_id["seaview"]
    assert sea["images"] == PHOTOS
    assert "vue imprenable" in sea["excerpt"]
    assert sea["price_per_sqm"] == 1800.0
    assert sea["is_new"] is False
    assert by_id["pro-flat"]["is_new"] is True
    assert by_id["bad-images"]["images"] == []        # malformed JSON → no photo
    assert sea["market"] is not None                  # scored against the DVF block
    assert sea["market"]["decote_pct"] > 0


def test_discount_sort_puts_the_biggest_gap_first(explorer):
    listings = cache_search.search(CacheQuery(sort="discount", page_size=100))["listings"]
    gaps = [l["market"]["decote_pct"] for l in listings if l["market"]]
    assert gaps == sorted(gaps, reverse=True)
    # Unscored ads go last, not first.
    tail = [l for l in listings if not l["market"]]
    assert listings[len(listings) - len(tail):] == tail


def test_relevance_prefers_a_title_hit(explorer):
    first = ids(cache_search.search(CacheQuery(q="vue mer", sort="relevance")))[0]
    assert first == "pro-flat"


def test_price_sort_is_done_in_sql(explorer):
    prices = [l["price"] for l in
              cache_search.search(CacheQuery(sort="price_asc", page_size=100))["listings"]]
    assert prices == sorted(prices)


def test_removed_ads_are_hidden(explorer):
    conn = sqlite3.connect(explorer / "listings.db")
    conn.execute("UPDATE listings SET removed_at = ? WHERE id = 'seaview'", (NOW,))
    conn.commit()
    conn.close()
    assert "seaview" not in ids(cache_search.search(CacheQuery(q="vue mer")))


def test_a_v4_database_without_images_still_searches(explorer, monkeypatch):
    # Wrapped in lru_cache so the fixture's teardown `cache_clear()` still works.
    monkeypatch.setattr(cache_search, "_has_images_column", functools.lru_cache(lambda: False))
    result = cache_search.search(CacheQuery(q="vue mer"))
    assert all(l["images"] == [] for l in result["listings"])


def test_detail_has_full_description_photos_and_sales(explorer):
    d = cache_search.detail("seaview")
    assert d["listing"]["description"].startswith("Superbe vue")
    assert d["listing"]["images"] == PHOTOS
    assert d["sales"]                                 # the DVF sales it was priced against
    assert cache_search.detail("nope") is None


@pytest.mark.parametrize("raw,expected", [
    (None, []), ("", []), ("{bad", []), ('"x"', []), ("[1, null]", []),
    ('["http://insecure", "https://ok"]', ["https://ok"]),
])
def test_parse_images_is_defensive(raw, expected):
    assert cache_search.parse_images(raw) == expected


# --------------------------------------------------------------- MCP tool

async def test_mcp_tool_wraps_the_same_search(explorer):
    from arpent import server
    out = await server.search_cache(q="vue mer", sort="relevance")
    assert out["total"] == 2
    assert out["listings"][0]["id"] == "pro-flat"


@pytest.mark.parametrize(("furnished", "found"), [
    (True, {"yes"}), (False, {"no"}), (None, {"yes", "no", "unsaid"})])
async def test_the_search_the_assistant_runs_keeps_one_side_of_the_rentals(explorer, furnished, found):
    """The search form's `furnished`, once the model passes it on."""
    from arpent import server
    with closing(sqlite3.connect(explorer / "listings.db")) as conn, conn:
        conn.executemany(
            "INSERT INTO listings (id, site, kind, property_type, price, surface, furnished, "
            "first_seen_at, last_seen_at) VALUES (?, 'leboncoin', 'for_rent', 'apartment', 700, "
            "40, ?, ?, ?)", [(i, v, NOW, NOW) for i, v in (("yes", 1), ("no", 0), ("unsaid", None))])
    conn.close()
    out = await server.search_cache(kind="for_rent", furnished=furnished, price_max=700.0)
    state = {"yes": True, "no": False, "unsaid": None}
    got = {r["id"]: r["furnished"] for r in out["listings"]}
    # The fixture's own rentals do not say: they only show without the filter.
    assert {i: v for i, v in got.items() if i in state or furnished is not None} == {
        i: state[i] for i in found}


async def test_chat_reads_every_listing_including_late_matches(explorer):
    from mcp.shared.memory import create_connected_server_and_client_session

    from arpent import server
    from arpent.assistant.mcp_bridge import ToolBox

    intro = "Maison familiale avec un grand terrain arboré. "
    details = "Sans piscine mais avec possibilité de construction."
    photos = [f"https://example.org/{i}/" + "a" * 250 for i in range(20)]
    ads = [_ad(f"p{i}", 85_000 + i, title="Jardin", desc=intro * 180 + details, images=photos)
           for i in range(10)]
    with closing(sqlite3.connect(explorer / "listings.db")) as db, db:
        db.executemany(f"INSERT INTO listings ({_COLUMNS}) VALUES ({','.join('?' * 21)})", ads)
    filters = {"q": "piscine", "sort": "relevance"}
    page = cache_search.search(CacheQuery(**filters, page_size=10))
    assert len(page["listings"][0]["excerpt"]) <= 281
    assert page["listings"][0]["images"] == photos
    async with create_connected_server_and_client_session(server.mcp._mcp_server) as session:
        text, error = await ToolBox(session).call("search_cache", filters)
    assert not error and len(text) <= 32_000
    model = json.loads(text)
    assert model["total"] == 10 and ids(model) == ids(page)
    for shown, listing in zip(model["listings"], page["listings"], strict=True):
        assert shown["market"] == listing["market"]
        assert shown["price"] == listing["price"]
        assert len(shown["excerpt"]) > 1000
        assert shown["excerpt"].startswith(intro)
        assert details in shown["excerpt"]


async def test_hunter_can_read_the_complete_description_in_parts(explorer):
    from mcp.shared.memory import create_connected_server_and_client_session

    from arpent import server
    from arpent.assistant import agents
    from arpent.assistant.mcp_bridge import ToolBox, ToolPolicy

    body = 'Maison. "Jardin".\n' * 700 + "Taxe foncière : 900 €."
    with closing(sqlite3.connect(explorer / "listings.db")) as db, db:
        db.execute("UPDATE listings SET description=? WHERE id='seaview'", (body,))
    hunter = agents.specialist("chasseur-affaires")
    policy = ToolPolicy(allowlist=frozenset(hunter.tools))
    async with create_connected_server_and_client_session(server.mcp._mcp_server) as session:
        box = ToolBox(session, policy)
        parts = []
        for n in (1, 2, 3):
            text, error = await box.call("listing_facts", {"listing_id": "seaview", "part": n})
            assert not error
            result = json.loads(text)
            assert (result["part"], result["parts"]) == (n, 3)
            assert result["facts"]["property_tax_annual"]["amount"] == 900
            parts.append(result["description"])
        assert len(parts[0]) == len(parts[1]) == 6000
        assert "".join(parts) == body
        for n in (0, 4):
            text, _ = await box.call("listing_facts", {"listing_id": "seaview", "part": n})
            assert json.loads(text)["error"] == "description : partie hors limites (1 à 3)"


async def test_mcp_tool_reports_bad_filters_instead_of_raising(explorer):
    from arpent import server
    assert "invalid filters" in (await server.search_cache(kind="boat"))["error"]
    assert "go together" in (await server.search_cache(near_lat=48.0))["error"]


async def test_mcp_tool_near_circle(explorer):
    from arpent import server
    out = await server.search_cache(near_lat=LAT, near_lng=LNG, radius_km=5, page_size=100)
    assert "far-away" not in {l["id"] for l in out["listings"]}


@given(st.floats(-90, 90, allow_nan=False), st.floats(-180, 180, allow_nan=False))
def test_any_real_coordinate_is_accepted(lat, lng):
    """Property: the "lat,lng" regex accepts the whole valid range."""
    point = CacheQuery(near=f"{lat:.6f},{lng:.6f}").near_point()
    assert point is not None
    assert abs(point[0] - lat) < 1e-5 and abs(point[1] - lng) < 1e-5


def test_playbook_routes_to_the_free_search_first():
    from arpent import playbook
    text = playbook.instructions()
    assert text.index("search_cache") < text.index("`search` (payant)")


def _levels(directory, rows):
    conn = sqlite3.connect(directory / "listings.db")
    conn.executemany("INSERT INTO price_history VALUES (?, ?, ?, ?)", rows)
    conn.commit()
    conn.close()


def test_detail_lists_the_prices_the_ad_went_through_oldest_first(explorer):
    _levels(explorer, [
        # Written out of order, and two levels in the same second: the order
        # is the one they were observed in, then the one they were written in.
        ("seaview", NOW - 100, 95_000.0, NOW - 50),
        ("seaview", NOW - 100, 90_000.0, NOW),
        ("seaview", NOW - 900, 99_000.0, NOW - 200),
        ("commerce", NOW - 500, 95_000.0, None),
    ])
    assert cache_search.detail("seaview")["price_history"] == [
        {"observed_at": NOW - 900, "price": 99_000.0, "last_observed_at": NOW - 200},
        {"observed_at": NOW - 100, "price": 95_000.0, "last_observed_at": NOW - 50},
        {"observed_at": NOW - 100, "price": 90_000.0, "last_observed_at": NOW},
    ]
    assert cache_search.detail("commerce")["price_history"] == [
        {"observed_at": NOW - 500, "price": 95_000.0, "last_observed_at": None}]


def test_detail_of_an_ad_never_priced_has_an_empty_price_history(explorer):
    assert cache_search.detail("pro-flat")["price_history"] == []


# ------------------------------------------------------- listing facts

def test_the_rental_facts_of_a_cached_ad(explorer):
    conn = sqlite3.connect(explorer / "listings.db")
    conn.execute(f"INSERT INTO listings ({_COLUMNS}) VALUES ({','.join('?' * 21)})",
                 _ad("immeuble", 165_000, title="Immeuble de rapport 3 appartements",
                     desc="Vendu loué. T2 loué 300 € HC. 3 garages loués 50 € chacun.",
                     dpe="D"))
    conn.commit()
    conn.close()
    assert cache_search.texts(["immeuble", "seaview", "nope"]) == {
        "immeuble": "Immeuble de rapport 3 appartements\n"
                    "Vendu loué. T2 loué 300 € HC. 3 garages loués 50 € chacun.",
        "seaview": "Appartement lumineux\nSuperbe vue imprenable sur la mer, balcon."}
    assert cache_search.texts([]) == {}
    found = cache_search.facts("immeuble")
    assert found["listing"]["id"] == "immeuble" and found["listing"]["price"] == 165_000
    assert set(found["listing"]) == set(cache_search.FACTS_FIELDS)
    assert found["description"].startswith("Vendu loué.")
    f = found["facts"]
    assert [lot["rent_monthly"] for lot in f["lots"]] == [300, 50, 50, 50]
    assert f["units"]["value"] == 3 and f["rented"]["value"] is True
    assert f["dpe"] == {"value": "D", "quote": None, "origin": "attributs"}
    assert cache_search.facts("nope") is None


def test_the_facts_of_an_ad_without_description(explorer):
    conn = sqlite3.connect(explorer / "listings.db")
    conn.execute(f"INSERT INTO listings ({_COLUMNS}) VALUES ({','.join('?' * 21)})",
                 _ad("titled", 60_000, title="Studio loué 380 € HC", desc=None))
    conn.commit()
    conn.close()
    found = cache_search.facts("titled")
    assert found["description"] == ""
    assert found["parts"] == found["part"] == 1
    assert [lot["quote"] for lot in found["facts"]["lots"]] == ["Studio loué 380 € HC"]


def test_an_ad_stored_in_part_is_said_so(explorer):
    """Until its own page was read, a short text is taken for the extract it may be."""
    assert cache_search.facts("seaview")["incomplete"] == cache_search.INCOMPLETE
    assert "full_text" not in cache_search.facts("seaview")["listing"]
    assert cache_search.cut_short(["seaview", "commerce", "nope"]) == {"seaview", "commerce"}
    conn = sqlite3.connect(explorer / "listings.db")
    conn.execute("UPDATE listings SET full_text = 1 WHERE id = 'seaview'")
    conn.commit()
    conn.close()
    assert "incomplete" not in cache_search.facts("seaview")
    assert cache_search.cut_short(["seaview", "commerce"]) == {"commerce"}
    assert cache_search.cut_short([]) == set()


async def test_a_roof_said_after_the_extract_reaches_the_card(explorer, monkeypatch):
    """The whole way, as an admin's question goes: the extract of a page of results,
    the ad's own page read once, and the works on the card."""
    from mcp.shared.memory import create_connected_server_and_client_session

    from arpent import brd_secrets, server, store
    from arpent.adapters.base import registry
    from arpent.assistant import ui_tools
    from arpent.assistant.mcp_bridge import ToolBox, ToolPolicy
    from arpent.schemas import Listing, Money

    whole = ("Superbe vue imprenable sur la mer, balcon. Immeuble de 2 appartements.\n"
             "Taxe foncière : 2 200 €. Toiture à prévoir.")
    read = []

    class Site:
        id = "leboncoin"

        async def get_detail(self, url, backend):
            read.append((url, backend))
            return Listing(site="leboncoin", id="seaview", url=url, title="Immeuble",
                           price=Money(amount=90_000), description=whole)

    upsert = store.upsert_listings
    monkeypatch.setattr(registry, "resolve", lambda url: Site())
    monkeypatch.setattr(store, "upsert_listings",
                        lambda items: upsert(items, path=explorer / "listings.db"))
    monkeypatch.setattr(brd_secrets, "backend_for", lambda site: "unlocker")
    rental = {"label": "Immeuble", "listing_id": "seaview", "price": 90_000, "rent_monthly": 900,
              "property_type": "building", "reading": {}}

    def to_check():
        _, block = ui_tools.handle("present_cashflow", {"title": "T", "rentals": [rental]}, set)
        return block["items"][0]["to_check"]

    assert to_check() == ["texte complet de l'annonce", "nombre de logements"]
    async with create_connected_server_and_client_session(server.mcp._mcp_server) as session:
        for _ in range(2):  # the second question finds the whole text
            box = ToolBox(session, ToolPolicy(read_pages=1))
            facts = json.loads((await box.call("listing_facts", {"listing_id": "seaview"}))[0])
            assert facts["description"] == whole and "incomplete" not in facts
            assert facts["facts"]["works"][0]["what"] == "toiture"
    assert read == [("https://www.leboncoin.fr/ad/seaview", "unlocker")]
    assert to_check() == ["devis de toiture"]


def test_a_file_not_migrated_yet_is_read_all_the_same(explorer, monkeypatch):
    from arpent import duck

    monkeypatch.setattr(duck, "has_listing_column", lambda name: name != "full_text")
    assert duck.full_text_sql() == "NULL::INTEGER"
    assert "incomplete" in cache_search.facts("seaview")


def test_the_description_of_the_facts_is_cut(explorer, monkeypatch):
    monkeypatch.setattr(cache_search, "DESCRIPTION_CHARS", 10)
    found = cache_search.facts("seaview")
    assert found["description"] == "Superbe vu"
    # The facts are read on the whole text, not on the cut one.
    assert found["facts"]["lots"] == []


def test_reading_the_prices_takes_no_write_lock_and_migrates_nothing(tmp_path, monkeypatch):
    """The sidebar asks them on every page: a writer in the middle of a
    transaction does not make it wait, and a file an older build left stays as
    it is until a writer opens it."""
    from arpent import store

    path = tmp_path / "listings.db"
    monkeypatch.setattr(store, "_DEFAULT_PATH", path)
    assert cache_search.prices_now(["a"]) == {}
    assert not path.exists()

    writer = sqlite3.connect(path, isolation_level=None)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.executescript(store._SCHEMA + store._VIEWS)
    writer.execute(f"INSERT INTO listings ({_COLUMNS}) VALUES ({','.join('?' * 21)})",
                   _ad("a", 100_000, title="Vue mer"))
    writer.execute("PRAGMA user_version = 12")

    def shape():
        with store.reading(path) as conn:
            return (conn.execute("PRAGMA user_version").fetchone()[0],
                    sorted(r[0] for r in conn.execute("SELECT name FROM sqlite_master")))

    before = shape()
    assert before[0] == 12 and "word_stale" not in before[1]
    writer.execute("BEGIN IMMEDIATE")
    writer.execute("UPDATE listings SET price = 1")
    with monkeypatch.context() as patch:
        patch.setattr(store, "_connect",
                      lambda *a, **k: pytest.fail("this opening waits for the writer, and migrates"))
        try:
            assert cache_search.prices_now(["a", "gone"]) == {
                "a": {"id": "a", "price": 100_000.0, "last_seen_at": NOW}}
        finally:
            writer.execute("ROLLBACK")
    assert shape() == before and str(path) not in store._initialized
    with store.reading(path) as conn, pytest.raises(sqlite3.OperationalError, match="readonly"):
        conn.execute("UPDATE listings SET price = 2")
    writer.close()
    with pytest.raises(sqlite3.OperationalError, match="unable to open"):
        with store.reading(tmp_path / "absent.db"):
            pass


# --------------------------------------------- the ids from the scan, the ads by key

SORTS = ["recent", "relevance", "discount", "price_asc", "price_desc", "ppsqm_asc",
         "ppsqm_desc", "surface_desc", "station_asc", "school_asc"]
_BY_KEY = cache_search._by_key

_ads = st.lists(st.fixed_dictionaries({
    "kind": st.sampled_from(["for_sale", "for_rent"]),
    # Few values, so that the ads tie and the id decides.
    "price": st.sampled_from([None, 1.0, 90_000.0, 90_000.5, 250_000.0]),
    "surface": st.sampled_from([None, 0.0, 33.3, 50.0]),
    "rooms": st.sampled_from([None, 0, 3]),
    "furnished": st.sampled_from([None, 0, 1]),
    "title": st.sampled_from([None, "", "Vue mer", "vue\x00 mer", "Étage élevé, 65 m²"]),
    "description": st.sampled_from([None, "", "Belle vue sur la mer.\nViager", "a\x00b " * 200]),
    "images": st.sampled_from([None, json.dumps(PHOTOS), "{not json"]),
    "station_m": st.sampled_from([None, 80, 900]),
    "ecole_m": st.sampled_from([None, 120]),
    "last_seen_at": st.sampled_from([NOW, NOW - 1]),
}), max_size=12)


def _put(path, ads):
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("DELETE FROM listings WHERE id LIKE 'k%'")
        for i, ad in enumerate(ads):
            row = {"id": f"k{i}", "site": "leboncoin", "url": "u", "first_seen_at": NOW,
                   "property_type": "apartment", "city": "Nancy", "lat": LAT, "lng": LNG, **ad}
            conn.execute(f"INSERT INTO listings ({','.join(row)}) VALUES ({','.join('?' * len(row))})",
                         tuple(row.values()))
        store._read_sales(conn)


def _through_the_scan(cq):
    """The answer with every ad read whole by the scan, as before the key read."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(cache_search, "_by_key", lambda picked: [])
        return cache_search.search(cq, for_assistant=True)


@pytest.mark.usefixtures("explorer")
@settings(max_examples=examples(12), deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(ads=_ads, kind=st.sampled_from(["for_sale", "for_rent"]), sort=st.sampled_from(SORTS),
       q=st.sampled_from([None, "vue mer"]), offset=st.integers(0, 14), size=st.sampled_from([1, 3, 20]))
def test_the_ads_read_by_key_answer_as_the_ads_read_by_the_scan(world, ads, kind, sort, q, offset, size):  # noqa: F811
    _put(world / "listings.db", ads)
    cq = CacheQuery(kind=kind, sort=sort, q=q, offset=offset, page_size=size)
    keyed, failed = [], []
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(cache_search, "_by_key", lambda ids: keyed.append(_BY_KEY(ids)) or keyed[-1])
        patch.setattr(cache_search, "_rows", lambda *a: failed.append(a))
        got = cache_search.search(cq, for_assistant=True)
    assert not failed  # nothing moved: no second read by the scan
    want = _through_the_scan(cq)
    assert repr(got) == repr(want)  # repr: an int is not a float, nor a bool a 1
    where, params = cache_search.where_clause(cq)
    [n] = cache_search.query(f"SELECT count(*) AS n FROM lbc.listings WHERE {where}", tuple(params))
    assert got["total"] == n["n"]


def _old_file(path):
    """listings.db as a build before the photos, the distances and the marks left it."""
    with closing(sqlite3.connect(path)) as conn, conn:
        for kind, name in conn.execute("SELECT type, name FROM sqlite_master WHERE type IN "
                                       "('trigger', 'view', 'index') AND sql IS NOT NULL").fetchall():
            conn.execute(f"DROP {kind} {name}")
        for column in ("images", "furnished", "sale_read", *cache_search.PROXIMITY_COLUMNS, "proximity_at"):
            conn.execute(f"ALTER TABLE listings DROP COLUMN {column}")


@pytest.mark.parametrize("sort", ["recent", "relevance", "station_asc"])
def test_an_old_file_without_the_newer_columns_is_read_by_key(explorer, monkeypatch, sort):
    from arpent import duck

    duck.close()
    _old_file(explorer / "listings.db")
    monkeypatch.setattr(duck, "_columns_seen", {})
    cache_search._has_images_column.cache_clear()
    cq = CacheQuery(sort=sort)
    want = _through_the_scan(cq)
    monkeypatch.setattr(cache_search, "_rows", None)  # not needed
    got = cache_search.search(cq, for_assistant=True)
    assert repr(got) == repr(want) and got["total"] >= len(EXPLORER_ADS)
    assert got["listings"][0]["images"] == [] and got["listings"][0]["furnished"] is None


DELETED = "DELETE FROM listings WHERE id = 'commerce'"


@pytest.mark.parametrize("change, stamp_tells", [
    (DELETED, True),
    (DELETED, False),
    ("UPDATE listings SET removed_at = 1 WHERE id = 'commerce'", True),
    ("UPDATE listings SET price = 500000 WHERE id = 'commerce'", True),
    ("UPDATE listings SET kind = 'for_rent' WHERE id = 'commerce'", True),
])
@pytest.mark.parametrize("sort", ["price_asc", "relevance"])
def test_an_ad_changed_between_the_two_reads_is_not_shown_as_it_was(explorer, monkeypatch, change,
                                                                    stamp_tells, sort):
    """Another program writes after the ids are picked, before the ads are read."""
    from arpent import duck

    if not stamp_tells:  # a clock too coarse to tell: the ad gone is still seen
        monkeypatch.setattr(duck, "_listings_stamp", lambda: None)
    cq = CacheQuery(sort=sort, price_max=150_000)
    before = cache_search.search(cq)
    assert "commerce" in ids(before)

    def written_then_read(picked):
        with closing(sqlite3.connect(explorer / "listings.db")) as conn, conn:
            conn.execute(change)
        return _BY_KEY(picked)

    monkeypatch.setattr(cache_search, "_by_key", written_then_read)
    out = cache_search.search(cq)
    assert ids(out) == [i for i in ids(before) if i != "commerce"]
    assert out["total"] == before["total"]  # counted before the write


def test_without_sqlite_query_the_ads_are_read_by_the_scan(explorer, monkeypatch):
    """DuckDB 1.1, which pyproject.toml allows, has no `sqlite_query`."""
    assert cache_search._has_sqlite_query()
    want = cache_search.search(CacheQuery())
    monkeypatch.setattr(cache_search, "_has_sqlite_query", lambda: False)
    sent = []
    monkeypatch.setattr(cache_search, "query",
                        lambda sql, params=(): sent.append(sql) or _QUERY(sql, params))
    assert cache_search.search(CacheQuery()) == want and want["listings"]
    assert not any("sqlite_query(" in sql for sql in sent)


@pytest.mark.parametrize("lid", ["l'annonce", "a''); DROP TABLE listings; --", "nul\x00id", "é-€ ? $1 {}"])
def test_an_id_is_never_read_as_sql(explorer, monkeypatch, lid):
    with closing(sqlite3.connect(explorer / "listings.db")) as conn, conn:
        conn.execute(f"INSERT INTO listings ({_COLUMNS}) VALUES ({','.join('?' * 21)})",
                     _ad(lid, 1_000, title="Bizarre"))
    monkeypatch.setattr(cache_search, "_rows", None)  # read by key, not by the scan
    out = cache_search.search(CacheQuery(sort="price_asc", page_size=2))
    assert ids(out)[0] == lid and len(ids(out)) == 2


def test_the_columns_read_back_as_text_are_cast_as_the_file_declares_them(explorer):
    with closing(sqlite3.connect(explorer / "listings.db")) as conn:
        declared = {r[1]: r[2] for r in conn.execute("PRAGMA table_info(listings)")}
    [row] = cache_search._rows("id = ?", ["seaview"], "id ASC", 1, 0)
    for kind, columns in (("REAL", cache_search._REALS), ("INTEGER", cache_search._INTEGERS)):
        assert set(columns) == {c for c in row if declared[c] == kind}


def test_a_text_badly_encoded_on_the_page_fails_as_it_did(explorer):
    import duckdb

    with closing(sqlite3.connect(explorer / "listings.db")) as conn, conn:
        conn.execute("UPDATE listings SET description = CAST(X'76756520ff6d6572' AS TEXT) WHERE id = 'seaview'")
    for search in (cache_search.search, _through_the_scan):
        with pytest.raises(duckdb.InvalidInputException, match="unicode"):
            search(CacheQuery(page_size=50))
