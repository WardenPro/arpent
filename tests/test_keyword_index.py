"""A keyword search answers the same with the word index as without it.

Without: the pattern of `keywords.pattern` on the text of every ad, as before
the index. With: the index picks the ads, and the pattern reads only those the
index cannot settle. Same ads, same order, same excerpts — on the explorer's
ads, and on any ads and any query (property).
"""
from __future__ import annotations

import sqlite3

import duckdb
import pytest
from hypothesis import HealthCheck, assume, example, given, settings, strategies as st

from arpent import duck, store, wordindex
from arpent.appdb.models import SavedSearch
from arpent.tools import cache_search, keywords, map_communes
from arpent.tools.cache_search import CacheFilters, CacheQuery
from arpent.worker import alerts

from .hypothesis_profiles import examples
from .test_cache_search import _COLUMNS, NOW, _ad, explorer, ids  # noqa: F401 — fixture re-export
from .test_web import LAT, LNG, world  # noqa: F401 — fixture re-export
from .test_wordindex import with_shortcut

_REGEX = f" AND regexp_matches({keywords.HAYSTACK}, ?)"
_IDS = "id IN (SELECT unnest(?::VARCHAR[]))"


@pytest.fixture
def indexed(explorer):  # noqa: F811 — pytest fixture injection
    """The explorer's ads, indexed as the worker does after a migration."""
    path = explorer / "listings.db"
    assert store.index_words(path=path) > 0
    return path


def _write(path, sql, rows=((),)):
    conn = sqlite3.connect(path)
    conn.executemany(sql, rows)
    conn.commit()
    conn.close()


def _insert(path, ads):
    _write(path, f"INSERT INTO listings ({_COLUMNS}) VALUES ({','.join('?' * 21)})", ads)


class _Spy:
    """Both ways of answering, and whether the index was read on the first."""

    def __init__(self, monkeypatch):
        self.monkeypatch = monkeypatch
        self.real = wordindex.lookup

    def both(self, run):
        answers = []

        def lookup(path, match):
            answers.append(self.real(path, match))
            return answers[-1]

        self.monkeypatch.setattr(wordindex, "lookup", lookup)
        with_index = run()
        self.monkeypatch.setattr(wordindex, "lookup", lambda path, match: None)
        without = run()
        self.monkeypatch.setattr(wordindex, "lookup", self.real)
        return with_index, without, answers


@pytest.fixture
def spy(monkeypatch):
    return _Spy(monkeypatch)


# ------------------------------------------------------------ what is asked

@pytest.mark.parametrize("q,match,exact", [
    ("piscine", '"piscine"', [True]),
    ("vue mer", 'NEAR("vue" "mer", 3)', [False]),
    ("salle de bains", 'NEAR("salle" "de" "bains", 7)', [False]),
    ("a b c d e f", 'NEAR("a" "b" "c" "d" "e" "f", 19)', [False]),
    ("Vue Mer, T3_bis, piscine", 'NEAR("vue" "mer", 3) AND "t3_bis" AND "piscine"',
     [False, True, True]),
    # « œ » and « æ » are the letters they stand for.
    ("cœur", '"coeur"', [True]),
    ("Œuvre, lætitia", '"oeuvre" AND "laetitia"', [True, True]),
    ("coup de cœur, Été", 'NEAR("coup" "de" "coeur", 7) AND "ete"', [False, True]),
    # « ß » is no word character to RE2: « stra » and « e » side by side, for the pattern to confirm.
    ("straße", '"stra e"', [False]),
    ("ßen", '"en"', [False]),
    ("vue straße de mer", 'NEAR("vue" "stra e" "de" "mer", 12)', [False]),
    # No word character at all: nothing to ask the index, but its place among the others counts.
    ("дом", None, [False]),
    ("vue дом mer", 'NEAR("vue" "mer", 6)', [False]),
    ("дом mer", '"mer"', [False]),
    ("дом, mer", '"mer"', [False, True]),
    ("", None, []),
])
def test_the_index_is_asked_what_it_holds(q, match, exact):
    assert keywords.index_query(keywords.terms(q)) == (match, exact)


def test_without_an_index_every_ad_is_read_as_before(explorer, monkeypatch):  # noqa: F811
    with monkeypatch.context() as patch:
        patch.setattr(wordindex, "lookup", lambda path, match: pytest.fail("no index to ask"))
        assert keywords.keyword_sql(None) == ("", [])
        assert keywords.keyword_sql("дом") == (_REGEX, [r"\bдом\b"])
    # The explorer's file was never opened by the store: it has no index.
    sql, params = keywords.keyword_sql("vue mer, piscine")
    haystack = with_shortcut("coalesce(title, '') || ' ' || coalesce(description, '')")
    assert sql == _REGEX * 2 == f" AND regexp_matches({haystack}, ?)" * 2
    assert params == [r"\bvue(?:\W+\w+){0,3}?\W+mer\b", r"\bpiscine\b"]
    assert set(ids(cache_search.search(CacheQuery(q="vue mer")))) == {"seaview", "pro-flat"}


def test_with_an_index_the_pattern_reads_what_the_index_cannot_settle(indexed):
    sql, params = keywords.keyword_sql("balcon")
    assert sql == f" AND CASE WHEN {_IDS} THEN true WHEN {_IDS} THEN true{_REGEX} ELSE false END"
    assert params == [["seaview"], [], r"\bbalcon\b"]

    _write(indexed, "UPDATE listings SET title = 'Vue mer et balcon' WHERE id = 'bad-images'")
    sql, params = keywords.keyword_sql("vue mer, balcon, дом")
    assert sql == (f" AND CASE WHEN {_IDS} THEN true{_REGEX * 2}"
                   f" WHEN {_IDS} THEN true{_REGEX * 3} ELSE false END")
    vue_mer, balcon, dom = (keywords.pattern(t) for t in keywords.terms("vue mer, balcon, дом"))
    # Found by the index, then the patterns it does not answer exactly; stale, then all of them.
    assert params == [["seaview"], vue_mer, dom, ["bad-images"], vue_mer, balcon, dom]
    assert sql.count("?") == len(params)


def test_the_index_of_the_file_duckdb_reads_is_the_one_asked(indexed, monkeypatch):
    asked = []
    monkeypatch.setattr(wordindex, "lookup", lambda path, match: asked.append((path, match)))
    keywords.keyword_sql("balcon")
    assert asked == [(indexed, '"balcon"')]


# --------------------------------------------------------- the same answers

QUERIES = ["vue mer", "mer", "commerce", "vue", "balcon, mer", "vue mer, agence", "appartement",
           "mer vue", "idéal commerce", "cœur", "strasbourg", "rien de tel", "a", "pas de mer",
           "vue sur la mer", "vue imprenable mer", "l horizon", "photos cassees"]


@pytest.mark.parametrize("q", QUERIES)
@pytest.mark.parametrize("sort", ["recent", "relevance", "price_asc"])
def test_a_search_answers_the_same_with_the_index(indexed, spy, q, sort):
    cq = CacheQuery(q=q, sort=sort)
    with_index, without, answers = spy.both(lambda: cache_search.search(cq, for_assistant=True))
    assert with_index == without
    wanted = keywords.index_query(keywords.terms(q))[0]
    assert all(a is not None for a in answers) and bool(answers) is (wanted is not None)


def test_the_explorer_ads_are_found_through_the_index(indexed, spy):
    with_index, without, answers = spy.both(
        lambda: cache_search.search(CacheQuery(q="vue mer", sort="relevance")))
    assert ids(with_index) == ids(without) == ["pro-flat", "seaview"]
    assert with_index["total"] == 2
    assert sorted(answers[0][0]) == ["pro-flat", "seaview"] and answers[0][1] == []
    # One word: « commerces » holds « mer » but not the word.
    assert set(ids(cache_search.search(CacheQuery(q="mer")))) == {"pro-flat", "commerce", "seaview"}
    assert ids(cache_search.search(CacheQuery(q="commerce"))) == ["commerce"]


def test_an_ad_rewritten_by_another_program_is_matched_on_its_new_words(indexed, spy):
    """Stale until the store indexes it: the pattern answers for it meanwhile."""
    _write(indexed, "UPDATE listings SET description = 'Grande piscine.' WHERE id = 'seaview'")
    _write(indexed, "UPDATE listings SET title = 'Belle vue mer' WHERE id = 'far-away'")
    _insert(indexed, [_ad("fresh", 80_000, title="Studio vue sur mer")])
    def run():
        return [ids(cache_search.search(CacheQuery(q=q))) for q in ("vue mer", "piscine", "mer")]

    with_index, without, answers = spy.both(run)
    assert with_index == without
    assert [set(found) for found in with_index] == [
        {"fresh", "far-away", "pro-flat"}, {"seaview"}, {"fresh", "far-away", "pro-flat", "commerce"}]
    assert (answers[0][0], sorted(answers[0][1])) == (["pro-flat"], ["far-away", "fresh", "seaview"])

    assert store.index_words(path=indexed) == 3
    again, _, answers = spy.both(run)
    assert again == with_index
    assert (sorted(answers[0][0]), answers[0][1]) == (["far-away", "fresh", "pro-flat"], [])


def test_an_ad_taken_out_of_the_file_is_not_found(indexed):
    _write(indexed, "DELETE FROM listings WHERE id = 'seaview'")
    assert ids(cache_search.search(CacheQuery(q="vue mer"))) == ["pro-flat"]
    store.index_words(path=indexed)
    assert ids(cache_search.search(CacheQuery(q="vue mer"))) == ["pro-flat"]


def test_a_ligature_is_found_by_its_letters_and_the_letters_by_the_ligature(indexed, spy):
    """« coeur » used to miss « Coup de cœur », which « c » and « ur » found."""
    _insert(indexed, [
        _ad("heart", 80_000, title="Coup de cœur"),
        _ad("typed", 81_000, title="Coup de coeur", desc="Chez Lætitia."),
        _ad("work", 82_000, title="CHEF-D'ŒUVRE", desc="Villa ÆGIR, ex ǽquo."),
    ])
    for q, found in (("coeur", {"heart", "typed"}), ("cœur", {"heart", "typed"}),
                     ("CŒUR", {"heart", "typed"}), ("coup de cœur", {"heart", "typed"}),
                     ("oeuvre", {"work"}), ("œuvre", {"work"}), ("chef d oeuvre", {"work"}),
                     ("laetitia", {"typed"}), ("Lætitia", {"typed"}), ("aegir", {"work"}),
                     ("æquo", {"work"}), ("c", set()), ("ur", set()), ("uvre", set())):
        with_index, without, answers = spy.both(
            lambda q=q: ids(cache_search.search(CacheQuery(q=q))))
        # Not indexed yet: the pattern alone answers for the three ads.
        assert with_index == without and set(with_index) == found, q
        assert answers[0][0] == [] and sorted(answers[0][1]) == ["heart", "typed", "work"]
    store.index_words(path=indexed)
    with_index, without, answers = spy.both(
        lambda: cache_search.search(CacheQuery(q="cœur", sort="relevance"), for_assistant=True))
    assert with_index == without and set(ids(with_index)) == {"heart", "typed"}
    assert (sorted(answers[0][0]), answers[0][1]) == (["heart", "typed"], [])


def test_what_only_the_pattern_can_tell_is_left_to_it(indexed, spy):
    _insert(indexed, [
        _ad("street", 80_000, title="Hauptstraße 12"),
        _ad("struck", 81_000, title="p\u0336i\u0336s\u0336c\u0336i\u0336n\u0336e\u0336"),
        _ad("cut", 82_000, title="Vue\x00mer é", desc="piscine"),
        _ad("apart", 83_000, title="Hauptstra E 12"),
    ])
    store.index_words(path=indexed)
    for q, found in (("hauptstraße", {"street"}), ("hauptstrasse", set()),
                     ("hauptstra", {"street", "apart"}), ("e", {"street", "apart"}),
                     ("piscine", {"struck"}), ("vue", {"pro-flat", "cut", "seaview"}),
                     ("hauptstraße 12, e", {"street"})):
        with_index, without, _ = spy.both(lambda q=q: ids(cache_search.search(CacheQuery(q=q))))
        assert with_index == without and set(with_index) == found, q
    # « hauptstra » then « e » is all the index knows of the word: the pattern tells the ads apart.
    assert sorted(wordindex.lookup(indexed, '"hauptstra e"')[0]) == ["apart", "street"]


def test_the_map_and_the_alerts_search_through_the_index_too(indexed, spy):
    box = (LNG - 0.1, LAT - 0.1, LNG + 0.1, LAT + 0.1)
    filters = CacheFilters(q="vue mer")
    with_index, without, answers = spy.both(lambda: map_communes.listings(box, filters))
    assert with_index == without and answers[0] is not None
    assert {pin["id"] for pin in with_index["listings"]} == {"seaview", "pro-flat"}

    saved = SavedSearch(query="q=vue+mer", alert_new=True, alert_price_drop=True)
    with_index, without, answers = spy.both(lambda: alerts.events_for(saved, 0, NOW + 1))
    assert with_index == without and len(answers) == 2 and None not in answers
    assert {e.listing_id for e in with_index[0]} == {"seaview", "pro-flat"}


def test_the_demo_is_searched_through_the_index(tmp_path, monkeypatch, spy):
    """e2e/demo_world.py indexes its ads: the demo and the E2E suite take the
    path the site takes, and show what they showed without it."""
    from e2e import demo_world

    dvf, listings = demo_world.build(tmp_path)
    duck.close()
    monkeypatch.setattr(duck, "DVF_DB_PATH", str(dvf))
    monkeypatch.setattr(duck, "LISTINGS_DB", listings)
    try:
        with_index, without, answers = spy.both(
            lambda: cache_search.search(CacheQuery(q="vue mer", limit=50)))
        assert with_index == without and with_index["total"] > 0
        # Every ad is indexed: none is left for the pattern to read whole.
        assert len(answers[0][0]) >= with_index["total"] and answers[0][1] == []
    finally:
        duck.close()


# ---------------------------------------------------------------- property

_WORDS = ["vue", "mer", "piscine", "jardin", "cœur", "coeur", "c", "ur", "ab", "t3", "3eme",
          "CŒUR", "æ", "ae", "oe", "o", "e", "straße", "stra",
          "vue_mer", "l", "été", "ete", "a", "de", "la", "Mer", "VUE", "commerce", "ﬁn", "дом"]
_SEPARATORS = [" ", " ", " ", "-", "'", "’", ", ", "\n", ".", "", "\u0336", "\u0301", "œ", "_",
               "ß", "Æ",
               " de la ", " sur ", "\u00a0", "✅", "\ufe0f", "²"]
_text = st.lists(st.tuples(st.sampled_from(_WORDS), st.sampled_from(_SEPARATORS)),
                 max_size=12).map(lambda parts: "".join(w + s for w, s in parts))
_term = st.lists(st.sampled_from(_WORDS), min_size=1, max_size=3).map(" ".join)
_query = (st.lists(_term, min_size=1, max_size=3).map(", ".join) | st.text(max_size=20)).filter(
    lambda q: len(q) <= 200)


@pytest.mark.hypothesis
@given(ads=st.lists(st.tuples(_text, st.none() | _text), min_size=1, max_size=8),
       stale=st.lists(st.tuples(st.integers(0, 7), _text), max_size=3),
       q=_query, sort=st.sampled_from(["recent", "relevance", "price_desc"]),
       assistant=st.booleans())
@settings(max_examples=examples(60), deadline=None,
          suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_any_search_answers_the_same_with_the_index(indexed, spy, ads, stale, q, sort, assistant):
    """Property: whatever the ads say and whatever is asked, the page (ads,
    order, excerpts, totals) is the one the patterns alone give — with every ad
    indexed, and with some rewritten since (`stale`)."""
    _write(indexed, "DELETE FROM listings WHERE id LIKE 'h%'")
    _insert(indexed, [_ad(f"h{i}", 50_000 + 1_000 * i, title=title, desc=desc,
                          first_seen=NOW - 86400 * (20 + i))
                      for i, (title, desc) in enumerate(ads)])
    store.index_words(path=indexed)
    _write(indexed, "UPDATE listings SET description = ? WHERE id = ?",
           [(text, f"h{i}") for i, text in stale])
    cq = CacheQuery(q=q, sort=sort, page_size=50)
    with_index, without, answers = spy.both(
        lambda: cache_search.search(cq, for_assistant=assistant))
    assert with_index == without
    # Not vacuous: whenever the index could be asked, it answered.
    wanted = keywords.index_query(keywords.terms(q))[0]
    assert all(a is not None for a in answers) and bool(answers) is (wanted is not None)


# -------------------------------------- what is kept is what is shown

# (term, text, whether the term is in the text)
_SAME = [
    ("m2", "50 m²", True), ("m²", "50 m²", True), ("m2", "50㎡", False), ("m2", "50 ㎡", True),
    ("fibre", "ﬁbre", True), ("sol", "soℓ", True),
    ("t2", "Ｔ２", False),  # full-width letters are not written out
    ("mer", "merœ", False),  # « meroe » is another word
    # « ß » and « μ » are no word characters to RE2: the word ends there.
    ("sol", "solß", True), ("mer", "μmer", True),
    # Word limits, and words stuck together.
    ("mer", "mer.", True), ("mer", "commerce", False), ("mer", "la_mer", False),
    ("vue mer", "vuemer", False), ("vue mer", "vue sur la mer", True),
    ("45m", "45m²", False), ("45m2", "45m²", True), ("m", "50 m²", False),
]


@pytest.fixture
def kept_and_shown(tmp_path, monkeypatch):
    """For a term and a text: whether the search keeps the ad through the word
    index, whether it does without it, and what Python says of the ad."""
    path = tmp_path / "listings.db"
    monkeypatch.setattr(duck, "LISTINGS_DB", str(path))
    with store._connect(path):
        pass
    con = duckdb.connect()

    def keeps(q, text):
        sql, params = keywords.keyword_sql(q)
        return bool(con.execute(
            f"SELECT count(*) FROM (SELECT 'ad' AS id, ? AS title, '' AS description) WHERE true{sql}",
            [text, *params]).fetchone()[0])

    def both(q, text):
        _write(path, "INSERT OR REPLACE INTO listings (id, site, title, first_seen_at, last_seen_at) "
                     "VALUES ('ad', 'x', ?, 1, 1)", [(text,)])
        store.index_words(path=path)
        match = keywords.index_query(keywords.terms(q))[0]
        assert match is None or wordindex.lookup(path, match) is not None
        indexed = keeps(q, text)
        with monkeypatch.context() as patch:
            patch.setattr(wordindex, "lookup", lambda path, match: None)
            scanned = keeps(q, text)
        return indexed, scanned, keywords.title_hits(text, q) == 1, bool(keywords._matches(text, q))

    yield both
    con.close()


@pytest.mark.parametrize("q,text,found", _SAME)
def test_the_words_a_keyboard_types_find_the_ad_and_are_shown(kept_and_shown, q, text, found):
    assert kept_and_shown(q, text) == (found,) * 4


def test_an_excerpt_shows_the_square_metres_asked_for():
    text = "Début. " * 300 + "Terrain de 500 m² clos." + " Jardin." * 300
    assert "500 m² clos" in keywords.excerpt(text, "500 m2", 300)
    assert keywords.title_hits(None, "xxxx") == 0  # no title, no word of it


_PIECES = st.sampled_from([
    "mer", "sol", "m2", "m", "fibre", "t2", "45", "bre", "so", "vue", "commerce", "cœur", "oe",
    "œ", "æ", "ß", "μ", "²", "³", "ﬁ", "ﬂ", "ﬀ", "ﬃ", "ﬄ", "ℓ", "㎡", "Ｔ", "２", "ａ", "É",
    "\u0301", "\u0336", "\ufe0f", "_", "-", "'", "’", " ", " ", " ", "\n", ".", "\u00a0", "²",
    "가", "д", "İ", "\u212a", "\u212b",
])
_ANY_TEXT = st.lists(_PIECES | st.characters(exclude_categories=["Cs"], exclude_characters="\x00"),
                     max_size=14).map("".join)
_ONE_TERM = st.lists(st.lists(_PIECES, min_size=1, max_size=3).map("".join), min_size=1,
                     max_size=3).map(" ".join)


@pytest.mark.hypothesis
@given(_ONE_TERM, _ANY_TEXT)
@example("m2", "50 m²")
@example("fibre", "ﬁbre")
@example("t2", "Ｔ２")
@example("sol", "soℓ")
@example("sol", "solß")
@example("mer", "μmer")
@example("mer", "merœ")
@example("mer", "commerce")
@example("vue mer", "vuemer")
@settings(max_examples=examples(150), deadline=None,
          suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.filter_too_much])
def test_an_ad_is_kept_exactly_when_the_term_can_be_shown_in_it(kept_and_shown, q, text):
    """Property: through the index and without it, the search keeps an ad if and
    only if `title_hits` and `excerpt` find the term in its text."""
    assume(len(keywords.terms(q)) == 1)
    answers = kept_and_shown(q, text)
    assert len(set(answers)) == 1, answers
