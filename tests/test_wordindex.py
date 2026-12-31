"""The word index (arpent/wordindex.py): the words DuckDB sees, never behind the ads.

Two promises, each with its tests: `words` cuts a text exactly where the
keyword pattern does (asked of the real DuckDB, character by character and on
random texts), and no write of any program leaves an ad the index answers for
with words it no longer has.
"""
from __future__ import annotations

import logging
import os
import re
import sqlite3
import time

import duckdb
import pytest
from hypothesis import given, settings, strategies as st

from arpent import store, wordindex
from arpent.schemas import Listing
from arpent.text import sql_fold_spelled

from .hypothesis_profiles import examples

_RUNS = re.compile(r"[0-9a-z_]+")
# The characters a search writes out, and its fold, written out: these tests are
# about DuckDB, not about the constants.
SPELLED = [("œ", "oe"), ("æ", "ae"), ("²", "2"), ("³", "3"), ("ﬀ", "ff"), ("ﬁ", "fi"),
           ("ﬂ", "fl"), ("ﬃ", "ffi"), ("ﬄ", "ffl"), ("ℓ", "l"), ("㎡", "m2")]


def written_out(text):
    out = f"lower(strip_accents({text}))"
    for char, letters in SPELLED:
        out = f"replace({out}, '{char}', '{letters}')"
    return out


def with_shortcut(text):
    """What `sql_fold_spelled` writes: an ASCII text has nothing to write out."""
    return f"CASE WHEN strlen({text}) = length({text}) THEN lower({text}) ELSE {written_out(text)} END"


# What a search matches on (`keywords.HAYSTACK`), without the shortcut.
_FOLDED = written_out("coalesce(?, '') || ' ' || coalesce(?, '')")


@pytest.fixture(scope="module")
def duck_fold():
    con = duckdb.connect()

    def fold(title, description):
        return con.execute(f"SELECT {_FOLDED}", [title, description]).fetchone()[0]

    yield fold
    con.close()


# ------------------------------------------------------------------- words

@pytest.mark.parametrize("title,description,expected", [
    ("Vue Mer", "PISCINE chauffée", "vue mer piscine chauffee"),
    # « œ » and « æ » are written out, capitals and accented ones too.
    ("Coup de cœur", None, "coup de coeur"),
    ("Œuvre de Lætitia", "ÆGIR, ǽ", "oeuvre de laetitia aegir ae"),
    # RE2's \w is ASCII: any other letter cuts the word in two.
    ("Sœur, Straße, ﬁn", None, "soeur stra e fin"),
    # What a keyboard does not type is written out.
    ("50 m², 3 m³, 12㎡", "soℓ ﬂat oﬀre oﬃce buﬄe", "50 m2 3 m3 12m2 sol flat offre office buffle"),
    # Full-width letters are not: no French ad is written in them.
    ("Ｔ２", None, ""),
    # A combining stroke vanishes and joins its neighbours.
    ("a\u0336b\u0336c", None, "abc"),
    ("e\u0301te\u0301", "É\u0301", "ete e"),
    ("L'appartement d’angle", "rez-de-chaussée", "l appartement d angle rez de chaussee"),
    ("T3bis 3ème 45m²", "vue_mer", "t3bis 3eme 45m2 vue_mer"),
    ("maison\nde\tville", "à\u00a0vendre", "maison de ville a vendre"),
    # Kelvin and ångström signs fold to letters, a variation selector to nothing.
    ("\u212a \u212b", "ok\ufe0fay ✅ fin", "k a okay fin"),
    (None, None, ""),
    ("", "seul", "seul"),
    ("titre", "", "titre"),
])
def test_words_are_cut_where_the_pattern_cuts(title, description, expected, duck_fold):
    assert wordindex.words(title, description) == expected
    assert _RUNS.findall(duck_fold(title, description)) == expected.split()


_TRICKY = st.sampled_from([
    "vue", "mer", "cœur", "É", "é", "ç", "Æ", "ß", "ﬁ", "'", "’", "-", "_", " ", "\n", "²", "3",
    "œ", "Œ", "æ", "ǽ", "oe", "o", "e",
    "\u0301", "\u0336", "\ufe0f", "\u200d", "\u00a0", "✅", "🏡", "가", "\u1100\u1161", "İ", "ǅ",
    "\u212a", "\u212b", "Ω", "я", "A", "z", "0", "«", "»", "…", "€",
    "³", "ﬂ", "ﬀ", "ﬃ", "ﬄ", "ℓ", "㎡", "Ｔ", "２", "ａ",
])
_TEXT = st.lists(_TRICKY | st.characters(exclude_categories=["Cs"], exclude_characters="\x00"),
                 max_size=40).map("".join)


@pytest.mark.hypothesis
@given(_TEXT, st.none() | _TEXT)
@settings(max_examples=examples(300), deadline=None)
def test_any_text_gives_the_words_duckdb_leaves(duck_fold, title, description):
    """Property: the indexed words of a text are the runs of `[0-9a-z_]` of its
    fold by DuckDB, in order. Everything the index answers rests on it."""
    assert wordindex.words(title, description).split() == _RUNS.findall(
        duck_fold(title, description))


def test_every_character_folds_alone_as_it_does_between_letters():
    """`fold_table` reads each character between « a » and « b ». Alone, each
    of the 1 112 063 gives the same words: none leans on its neighbours."""
    table = wordindex.fold_table()[0]
    con = duckdb.connect()
    alone = dict(con.execute(rf"""
        SELECT i, p FROM (
            SELECT i, regexp_replace({written_out("chr(i::INTEGER)")}, '[^0-9a-z_]+', ' ', 'g') AS p
            FROM range(1, 1114112) t(i) WHERE i NOT BETWEEN 55296 AND 57343)
        WHERE p <> ' '""").fetchall())
    con.close()
    named = {char: folded for char, folded in table.items() if folded != " "}
    assert named == alone
    assert len(named) > 3000 and table[ord("É")] == "e" and table[0x0301] == ""
    assert table[ord("ß")] == " " and table[ord("-")] == " " and table[0x1F3E1] == " "
    assert [table[ord(c)] for c in "œŒæÆǽ"] == ["oe", "oe", "ae", "ae", "ae"]


def test_python_folds_each_character_as_the_whole_expression_does():
    """`_char_folds` runs the fold on the characters it may change only: it
    finds the same ones as the fold run on all of Unicode."""
    con = duckdb.connect()
    changed = dict(con.execute(rf"""
        SELECT i, f FROM (
            SELECT i, {written_out("chr(i::INTEGER)")} AS f
            FROM range(1, 1114112) t(i) WHERE i NOT BETWEEN 55296 AND 57343)
        WHERE f <> chr(i::INTEGER)""").fetchall())
    con.close()
    assert wordindex._char_folds() == changed


@pytest.mark.hypothesis
@given(_TEXT)
@settings(max_examples=examples(300), deadline=None)
def test_python_reads_the_text_duckdb_reads(duck_fold, text):
    """Property: what `title_hits` and `excerpt` read is what the pattern read."""
    assert wordindex.folded(text) + " " == duck_fold(text, None)


@pytest.mark.hypothesis
@given(st.text(st.characters(max_codepoint=127), max_size=40) | _TEXT | st.just("Vue\x00Mer É"))
@settings(max_examples=examples(300), deadline=None)
def test_the_shortcut_of_an_ascii_text_changes_no_fold(text):
    """Property: an ad without an accent is only lowered, to what the whole fold gives."""
    con = duckdb.connect()
    whole, fold = con.execute(
        f"SELECT {written_out('t')}, {sql_fold_spelled('t')} FROM (SELECT ?::VARCHAR AS t)",
        [text]).fetchone()
    con.close()
    assert fold == whole


@pytest.mark.parametrize("text,expected", [
    ("Vue MÉR, Cœur 50 m²", "vue mer, coeur 50 m2"),
    ("straße д", "straße д"),  # kept: not word characters, but in the pattern
    ("\u1100\u1161", "가"),  # composed again, as strip_accents does
    ("Vue\x00Mer", "vue\x00mer"),
    ("Vue\x00Mer é", "vue"),  # DuckDB stops reading there
    ("a\x00é\x00b", "a"),  # at the first NUL
    ("", ""),
])
def test_folded(text, expected, duck_fold):
    assert wordindex.folded(text) == expected
    # `duck_fold` joins a title and a description with a space, lost in a cut text.
    cut = "\x00" in text and not text.isascii()
    assert duck_fold(text, None) == expected + ("" if cut else " ")


def test_a_text_duckdb_cuts_short_is_not_given_words(duck_fold):
    """A NUL beside a non-ASCII character: DuckDB stops reading there."""
    assert duck_fold("vue\x00mer é", None) == "vue"
    assert wordindex.words("vue\x00mer é", None) is None
    assert wordindex.words("vue", "mer\x00") is None


def test_the_signature_is_the_fold_and_the_layout(monkeypatch):
    table, signature = wordindex.fold_table()
    assert re.fullmatch(r"[0-9a-f]{16}", signature)
    wordindex.fold_table.cache_clear()
    assert wordindex.fold_table() == (table, signature)
    with monkeypatch.context() as patch:
        patch.setattr(wordindex, "LAYOUT", wordindex.LAYOUT + 1)
        wordindex.fold_table.cache_clear()
        assert wordindex.fold_table()[1] != signature
    wordindex.fold_table.cache_clear()


@pytest.mark.parametrize("folded", ["xb", "ax", "a", ""])
def test_a_fold_that_reads_neighbours_is_refused(monkeypatch, folded):
    class Con:
        def execute(self, sql):
            return self

        def fetchall(self):
            return [(0x41, "ab"), (0x42, folded)]

        def close(self):
            closed.append(True)

    closed: list[bool] = []
    wordindex.fold_table.cache_clear()
    with monkeypatch.context() as patch:
        patch.setattr(duckdb, "connect", Con)
        with pytest.raises(RuntimeError, match=r"U\+0042"):
            wordindex.fold_table()
    assert closed == [True]
    assert wordindex.fold_table()[0][0x42] == "b"  # a failure is not remembered


def test_the_index_file_sits_beside_listings_db(tmp_path):
    assert wordindex.side_path(tmp_path / "listings.db") == tmp_path / "listings.db.words"


# ------------------------------------------------------------------ helpers

def _listing(lid, title="Appartement", description="Belle vue sur la mer."):
    return (Listing(id=lid, site="leboncoin", title=title, description=description,
                    url=f"https://example.test/{lid}"), {"kind": "for_sale"})


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "listings.db"
    with store._connect(path):
        pass
    return path


def _raw(path):
    return sqlite3.connect(path, isolation_level=None)


def _stale(path):
    conn = _raw(path)
    try:
        return dict(conn.execute("SELECT id, held FROM word_stale"))
    finally:
        conn.close()


def _docs(path):
    """id → indexed words, read back from the index one word at a time."""
    side = _raw(wordindex.side_path(path))
    try:
        side.execute("CREATE VIRTUAL TABLE temp.vocab USING fts5vocab(main, words, instance)")
        found: dict[str, list[tuple[int, str]]] = {
            i: [] for (i,) in side.execute("SELECT id FROM docs")}
        for word, lid, offset in side.execute(
                "SELECT v.term, d.id, v.offset FROM temp.vocab v JOIN docs d ON d.docid = v.doc"):
            found[lid].append((offset, word))
        return {lid: " ".join(w for _, w in sorted(hits)) for lid, hits in found.items()}
    finally:
        side.close()


def _marks(path):
    main, side = _raw(path), _raw(wordindex.side_path(path))
    try:
        return (main.execute("SELECT mark FROM word_sync").fetchall(),
                side.execute("SELECT mark, signature FROM sync").fetchall())
    finally:
        main.close()
        side.close()


def _found(path, match):
    found = wordindex.lookup(path, match)
    assert found is not None
    return sorted(found[0]), sorted(found[1])


# ------------------------------------------------------- the stale list

def test_a_new_file_has_the_stale_list_and_its_triggers(db):
    conn = _raw(db)
    names = {r[0]: r[1] for r in conn.execute("SELECT name, type FROM sqlite_master")}
    assert {n: names.get(n) for n in wordindex._MAIN} == {
        "word_stale": "table", "word_sync": "table", "word_stale_insert": "trigger",
        "word_stale_update": "trigger", "word_stale_delete": "trigger"}
    assert wordindex._TRIGGERS == ("word_stale_insert", "word_stale_update", "word_stale_delete")
    # Nothing DuckDB's own SQLite could fail to open (see the module's docstring).
    assert not conn.execute("SELECT name FROM sqlite_master WHERE sql LIKE '%VIRTUAL%'").fetchall()
    assert conn.execute("PRAGMA user_version").fetchone()[0] == store.SCHEMA_VERSION == 13
    conn.close()
    assert _stale(db) == {}
    assert wordindex.lookup(db, '"vue"') is None  # nothing was indexed yet


def _old_file(path, ads):
    """A v12 file, as a build from before the index left it."""
    conn = sqlite3.connect(path)
    conn.executescript(store._SCHEMA + store._VIEWS)
    conn.executemany(
        "INSERT INTO listings (id, site, kind, title, description, first_seen_at, last_seen_at) "
        "VALUES (?, 'leboncoin', 'for_sale', ?, ?, 1, 1)", ads)
    conn.execute("PRAGMA user_version = 12")
    conn.commit()
    conn.close()


def test_migrating_an_old_file_leaves_every_ad_to_index(tmp_path):
    path = tmp_path / "listings.db"
    _old_file(path, [("a", "Vue mer", None), ("b", "Jardin", "au calme"), ("c", None, None)])
    with store._connect(path):
        pass
    assert _stale(path) == {"a": 0, "b": 0, "c": 0}
    assert wordindex.lookup(path, '"vue"') is None
    assert not wordindex.side_path(path).exists()

    assert store.index_words(path=path) == 3
    assert _stale(path) == {}
    assert _docs(path) == {"a": "vue mer", "b": "jardin au calme", "c": ""}
    assert _found(path, '"jardin"') == (["b"], [])
    assert store.schema_version(path=path) == 13
    assert store.index_words(path=path) == 0


def test_a_large_file_is_indexed_a_batch_per_transaction(tmp_path, monkeypatch):
    path = tmp_path / "listings.db"
    _old_file(path, [(f"a{i}", f"mot{i}", None) for i in range(7)])
    monkeypatch.setattr(wordindex, "BATCH", 3)
    seen = []
    real = wordindex.drain

    def spy(conn, where, limit=None):
        seen.append((conn.in_transaction, where, limit))
        done = real(conn, where, limit)
        seen.append(len(_stale(path)))  # what other programs see: the batches before this one
        return done

    monkeypatch.setattr(wordindex, "drain", spy)
    assert store.index_words(path=path) == 7
    # Each batch starts with the write lock taken (store._connect, `write`) and is
    # committed before the next: the counts another connection reads say so.
    assert seen == [(True, path, None), 7, (True, path, None), 4, (True, path, None), 1,
                    (True, path, None), 0]
    assert sorted(_docs(path)) == [f"a{i}" for i in range(7)]


def test_index_words_reads_the_default_file(monkeypatch, tmp_path):
    path = tmp_path / "listings.db"
    monkeypatch.setattr(store, "_DEFAULT_PATH", path)
    _old_file(path, [("a", "Vue", None)])
    assert store.index_words() == 1
    assert _docs(path) == {"a": "vue"}


def test_any_program_that_writes_an_ad_leaves_it_stale(db):
    """Plain sqlite3, as merge_data.py, the demo world and earlier builds write."""
    store.upsert_listings([_listing("a"), _listing("b")], path=db)
    assert _stale(db) == {}
    conn = _raw(db)
    insert = ("INTO listings (id, site, title, first_seen_at, last_seen_at) "
              "VALUES (?, 'x', ?, 1, 1)")

    conn.execute(f"INSERT {insert}", ("new", "Neuf"))
    assert _stale(db) == {"new": 0}
    store.index_words(path=db)

    conn.execute("UPDATE listings SET title = 'Autre' WHERE id = 'a'")
    assert _stale(db) == {"a": 0}
    conn.execute("UPDATE listings SET description = NULL WHERE id = 'b'")
    assert _stale(db) == {"a": 0, "b": 0}
    store.index_words(path=db)
    assert _docs(db) == {"a": "autre belle vue sur la mer", "b": "appartement", "new": "neuf"}

    # The same words, or another column: nothing to index again.
    conn.execute("UPDATE listings SET title = 'Autre', description = description WHERE id = 'a'")
    conn.execute("UPDATE listings SET price = 1, title = title WHERE id = 'b'")
    assert _stale(db) == {}

    conn.execute("UPDATE listings SET id = 'moved' WHERE id = 'new'")
    assert _stale(db) == {"new": 0, "moved": 0}
    store.index_words(path=db)
    assert sorted(_docs(db)) == ["a", "b", "moved"]

    conn.execute("DELETE FROM listings WHERE id = 'a'")
    assert _stale(db) == {"a": 0}
    store.index_words(path=db)
    assert _docs(db) == {"b": "appartement", "moved": "neuf"}
    assert _stale(db) == {}

    # The statement's own conflict clause does not silence the triggers.
    conn.execute(f"INSERT OR REPLACE {insert}", ("b", "Remplacé"))
    conn.execute(f"INSERT OR IGNORE {insert}", ("c", "Ignoré"))
    conn.execute("UPDATE OR IGNORE listings SET title = 'Encore' WHERE id = 'moved'")
    conn.execute("UPDATE OR FAIL listings SET title = 'Toujours' WHERE id = 'moved'")
    conn.execute(f"INSERT OR IGNORE {insert}", ("c", "Déjà là"))
    assert _stale(db) == {"b": 0, "c": 0, "moved": 0}
    conn.close()


def test_a_lost_trigger_is_made_again_and_every_ad_read_again(db):
    store.upsert_listings([_listing("a"), _listing("b")], path=db)
    conn = _raw(db)
    conn.execute("DROP TRIGGER word_stale_update")
    conn.execute("UPDATE listings SET title = 'Piscine' WHERE id = 'a'")  # nobody noted it
    conn.close()
    assert _stale(db) == {}
    assert wordindex.lookup(db, '"piscine"') is None  # not to be trusted meanwhile

    store._initialized.discard(str(db))
    with store._connect(db):
        pass
    assert _stale(db) == {"a": 0, "b": 0}
    store.index_words(path=db)
    assert _found(db, '"piscine"') == (["a"], [])


def test_opening_a_file_again_leaves_the_stale_list_alone(db):
    store.upsert_listings([_listing("a")], path=db)
    conn = _raw(db)
    conn.execute("UPDATE listings SET title = 'Autre' WHERE id = 'a'")
    conn.execute("INSERT INTO listings (id, site, title, first_seen_at, last_seen_at) "
                 "VALUES ('nul', 'x', ?, 1, 1)", ("nul\x00é",))
    conn.close()
    store.index_words(path=db)
    conn = _raw(db)
    conn.execute("UPDATE listings SET title = 'Encore' WHERE id = 'a'")
    conn.close()
    store._initialized.discard(str(db))
    with store._connect(db):
        pass
    assert _stale(db) == {"a": 0, "nul": 1}


# ----------------------------------------------------------------- writing

def test_storing_an_ad_indexes_its_words(db):
    store.upsert_listings([_listing("a", "T3 Vue-Mer", "Coup de cœur !"),
                           _listing("b", "Maison", None)], path=db)
    assert _docs(db) == {"a": "t3 vue mer coup de coeur", "b": "maison"}
    assert _stale(db) == {}
    assert _found(db, '"mer"') == (["a"], [])
    assert _found(db, 'NEAR("vue" "mer", 3)') == (["a"], [])
    assert _found(db, '"maison" AND "mer"') == ([], [])
    here, there = _marks(db)
    assert len(here) == len(there) == 1
    assert there[0] == (here[0][0], wordindex.fold_table()[1])
    assert re.fullmatch(r"[0-9a-f]{16}", here[0][0])


def test_an_ad_seen_again_with_other_words_is_indexed_again(db):
    store.upsert_listings([_listing("a", "Maison", "Grand jardin.")], path=db)
    first = _marks(db)
    store.upsert_listings([_listing("a", "Maison", "Grand jardin.")], path=db)
    assert _marks(db) == first  # nothing changed: nothing written
    store.upsert_listings([_listing("a", "Maison", "Piscine et terrasse.")], path=db)
    assert _docs(db) == {"a": "maison piscine et terrasse"}
    assert _found(db, '"jardin"') == ([], [])
    assert _found(db, '"piscine"') == (["a"], [])
    assert _marks(db) != first


def test_an_ad_whose_words_cannot_be_told_is_held_for_the_pattern(db):
    store.upsert_listings([_listing("ok", "Vue mer"), _listing("nul", "Vue\x00mer é")], path=db)
    conn = _raw(db)
    conn.execute("INSERT INTO listings (id, site, title, first_seen_at, last_seen_at) "
                 "VALUES ('bytes', 'x', CAST(? AS TEXT), 1, 1)", (b"vue \xff mer",))
    conn.close()
    assert store.index_words(path=db) == 1
    assert _stale(db) == {"nul": 1, "bytes": 1}
    assert sorted(_docs(db)) == ["ok"]
    assert _found(db, '"vue"') == (["ok"], ["bytes", "nul"])
    assert store.index_words(path=db) == 0  # held: not read again and again

    # Its words change: read again, and indexed now that they can be told.
    store.upsert_listings([_listing("nul", "Vue mer", "Piscine.")], path=db)
    assert _stale(db) == {"bytes": 1}
    assert _found(db, '"piscine"') == (["nul"], ["bytes"])


def test_an_indexed_ad_whose_words_can_no_longer_be_told_leaves_the_index(db):
    store.upsert_listings([_listing("a", "Vue mer")], path=db)
    store.upsert_listings([_listing("a", "Vue\x00mer é")], path=db)
    assert _docs(db) == {}
    assert _found(db, '"vue"') == ([], ["a"])


def test_one_write_indexes_a_batch_and_no_more(db, monkeypatch):
    conn = _raw(db)
    conn.executemany("INSERT INTO listings (id, site, title, first_seen_at, last_seen_at) "
                     "VALUES (?, 'x', 'Mot', 1, 1)", [(f"a{i}",) for i in range(5)])
    monkeypatch.setattr(wordindex, "BATCH", 2)
    with store._connect(db) as c:
        assert wordindex.drain(c, db) == 2
    assert len(_stale(db)) == 3 and len(_docs(db)) == 2
    with store._connect(db) as c:
        assert wordindex.drain(c, db, limit=0) == 0
        assert wordindex.drain(c, db, limit=1) == 1
        assert c.in_transaction
    assert len(_stale(db)) == 2 and len(_docs(db)) == 3
    conn.close()


def test_a_write_cut_short_starts_the_index_over(db):
    """The index commits first. A transaction on listings.db undone after that
    leaves two files that disagree: not read, then written again."""
    store.upsert_listings([_listing("a", "Vue mer"), _listing("b", "Jardin")], path=db)
    conn = sqlite3.connect(db)
    conn.execute("UPDATE listings SET title = 'Piscine' WHERE id = 'a'")
    assert wordindex.drain(conn, db) == 1
    conn.rollback()
    conn.close()
    here, there = _marks(db)
    assert here[0][0] != there[0][0]
    assert _docs(db)["a"] == "piscine belle vue sur la mer"  # what listings.db never kept
    assert wordindex.lookup(db, '"piscine"') is None

    assert store.index_words(path=db) == 2
    assert _docs(db) == {"a": "vue mer belle vue sur la mer", "b": "jardin belle vue sur la mer"}
    assert _found(db, '"piscine"') == ([], [])
    assert _found(db, '"jardin"') == (["b"], [])


def test_an_index_written_under_another_fold_is_written_again(db, monkeypatch):
    """The index a build before layout 2 wrote had « c » and « ur » for
    « cœur »: under this build it is not read, and its ads are read again."""
    assert wordindex.LAYOUT == 2
    with monkeypatch.context() as patch:
        patch.setattr(wordindex, "LAYOUT", 1)
        wordindex.fold_table.cache_clear()
        try:
            store.upsert_listings([_listing("a", "Coup de cœur")], path=db)
            before = _marks(db)
        finally:
            wordindex.fold_table.cache_clear()
    assert wordindex.lookup(db, '"coeur"') is None
    assert store.index_words(path=db) == 1
    assert _found(db, '"coeur"') == (["a"], [])
    assert _marks(db)[1][0][1] == wordindex.fold_table()[1] != before[1][0][1]


def test_an_index_written_before_m2_was_read_is_written_again(db, monkeypatch):
    """The fold is part of the signature: a build that writes « m² » out does not
    read the index of one that did not, and indexes its ads again."""
    before = """SELECT i, p FROM (
        SELECT i, regexp_replace(replace(replace(lower(strip_accents(
            'a' || chr(i::INTEGER) || 'b')), 'œ', 'oe'), 'æ', 'ae'), '[^0-9a-z_]+', ' ', 'g') AS p
        FROM range(1, 1114112) t(i) WHERE i NOT BETWEEN 55296 AND 57343)
        WHERE p <> 'a b' AND p <> 'a' || chr(i::INTEGER) || 'b'"""
    with monkeypatch.context() as patch:
        patch.setattr(wordindex, "_FOLD_SQL", before)
        wordindex.fold_table.cache_clear()
        try:
            store.upsert_listings([_listing("a", "50 m²", None)], path=db)
            assert _docs(db) == {"a": "50 m"}
        finally:
            wordindex.fold_table.cache_clear()
    assert wordindex.lookup(db, '"m2"') is None
    assert store.index_words(path=db) == 1
    assert _docs(db) == {"a": "50 m2"}
    assert _found(db, '"m2"') == (["a"], [])


@pytest.mark.parametrize("lost", ["file", "mark", "sync"])
def test_an_index_that_went_missing_is_written_again(db, lost):
    store.upsert_listings([_listing("a", "Vue mer"), _listing("b", "Jardin")], path=db)
    if lost == "file":
        for suffix in ("", "-wal", "-shm"):
            wordindex.side_path(db).with_name(db.name + ".words" + suffix).unlink(missing_ok=True)
    elif lost == "mark":
        conn = _raw(db)
        conn.execute("DELETE FROM word_sync")
        conn.close()
    else:
        side = _raw(wordindex.side_path(db))
        side.execute("DELETE FROM sync")
        side.close()
    assert wordindex.lookup(db, '"vue"') is None
    assert store.index_words(path=db) == 2
    assert _docs(db) == {"a": "vue mer belle vue sur la mer", "b": "jardin belle vue sur la mer"}
    assert _found(db, '"jardin"') == (["b"], [])


def test_an_empty_file_gets_its_marks_too(db):
    """Two files that agree on nothing indexed: an index, not a missing one."""
    assert store.index_words(path=db) == 0
    here, there = _marks(db)
    assert here[0][0] == there[0][0]
    assert _found(db, '"vue"') == ([], [])


def test_no_index_never_costs_an_ad(db, monkeypatch, caplog):
    def no_fts5(path):
        raise sqlite3.OperationalError("no such module: fts5")

    monkeypatch.setattr(wordindex, "_open_side", no_fts5)
    monkeypatch.setattr(wordindex, "_unavailable", set())
    with caplog.at_level(logging.WARNING, logger="arpent.wordindex"):
        assert store.upsert_listings([_listing("a")], path=db)["inserted"] == 1
        assert store.upsert_listings([_listing("b")], path=db)["inserted"] == 1
    assert _stale(db) == {"a": 0, "b": 0}
    assert store.index_words(path=db) == 0
    assert wordindex.lookup(db, '"vue"') is None
    # Said once, not at every write.
    assert [r.getMessage() for r in caplog.records] == [
        "word index: not written (OperationalError: no such module: fts5)"]


def test_an_index_write_that_fails_is_undone_and_the_ads_kept(db, monkeypatch, caplog):
    store.upsert_listings([_listing("a", "Vue mer")], path=db)
    before = _marks(db)
    real = wordindex._index
    calls = []

    def fails_on_the_second(conn, side, listing_id):
        calls.append(listing_id)
        if len(calls) == 2:
            raise sqlite3.OperationalError("disk I/O error")
        real(conn, side, listing_id)

    monkeypatch.setattr(wordindex, "_index", fails_on_the_second)
    with caplog.at_level(logging.WARNING, logger="arpent.wordindex"):
        out = store.upsert_listings([_listing("b", "Jardin"), _listing("c", "Cave")], path=db)
    assert out["inserted"] == 2 and len(calls) == 2
    assert _stale(db) == {"b": 0, "c": 0}
    assert _docs(db) == {"a": "vue mer belle vue sur la mer"}
    assert _marks(db) == before
    assert _found(db, '"vue"') == (["a"], ["b", "c"])
    assert [r.getMessage() for r in caplog.records] == [
        "word index: write undone (OperationalError: disk I/O error)"]
    conn = _raw(db)
    assert conn.execute("SELECT count(*) FROM listings").fetchone()[0] == 3
    conn.close()


def test_a_failing_index_file_is_closed(db, monkeypatch):
    class Side:
        closed = False

        def execute(self, sql):
            raise sqlite3.OperationalError("unrecognized option: contentless_delete")

        def close(self):
            Side.closed = True

    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: Side())
    with pytest.raises(sqlite3.OperationalError):
        wordindex._open_side(db)
    assert Side.closed


def test_a_write_does_not_wait_long_for_a_locked_index(db, monkeypatch, caplog):
    """Another writer holds the index: the ads are written, after the index's
    own wait and not sqlite3's five seconds, and are left to index."""
    store.upsert_listings([_listing("a")], path=db)
    monkeypatch.setattr(wordindex, "_WRITE_WAIT_S", 0.2)
    writer = _raw(wordindex.side_path(db))
    writer.execute("BEGIN IMMEDIATE")
    try:
        with store._connect(db) as conn:
            conn.execute("UPDATE listings SET title = 'Piscine' WHERE id = 'a'")
            started = time.monotonic()
            with caplog.at_level(logging.WARNING, logger="arpent.wordindex"):
                assert wordindex.drain(conn, db) == 0
            waited = time.monotonic() - started
    finally:
        writer.execute("ROLLBACK")
        writer.close()
    assert 0.15 < waited < 4
    assert _stale(db) == {"a": 0}
    assert [r.getMessage() for r in caplog.records] == [
        "word index: write undone (OperationalError: database is locked)"]


# ----------------------------------------------------------------- reading

def test_stale_ads_are_never_answered_for_by_the_index(db):
    store.upsert_listings([_listing("a", "Vue mer"), _listing("b", "Vue mer")], path=db)
    conn = _raw(db)
    conn.execute("UPDATE listings SET title = 'Jardin', description = NULL WHERE id = 'a'")
    conn.close()
    assert _found(db, '"vue"') == (["b"], ["a"])
    assert _found(db, '"jardin"') == ([], ["a"])


def test_too_many_stale_ads_and_the_index_is_not_read(db, monkeypatch):
    store.upsert_listings([_listing(f"a{i}", "Vue") for i in range(4)], path=db)
    conn = _raw(db)
    conn.execute("UPDATE listings SET title = 'Mer' WHERE id IN ('a0', 'a1')")
    monkeypatch.setattr(wordindex, "MAX_STALE", 2)
    assert _found(db, '"vue"') == (["a2", "a3"], ["a0", "a1"])
    conn.execute("UPDATE listings SET title = 'Mer' WHERE id = 'a2'")
    assert wordindex.lookup(db, '"vue"') is None
    conn.close()


def test_a_file_without_index_is_not_read(tmp_path):
    path = tmp_path / "listings.db"
    assert wordindex.lookup(path, '"vue"') is None  # no file at all
    assert not path.exists()
    _old_file(path, [("a", "Vue mer", None)])
    assert wordindex.lookup(path, '"vue"') is None


def test_a_search_takes_no_write_lock_and_waits_for_none(db):
    """Both files open read-only: a writer in the middle of a transaction on
    each neither stops the search nor is stopped by it."""
    store.upsert_listings([_listing("a", "Vue mer")], path=db)
    main, side = _raw(db), _raw(wordindex.side_path(db))
    main.execute("BEGIN IMMEDIATE")
    main.execute("UPDATE listings SET price = 1")
    side.execute("BEGIN IMMEDIATE")
    side.execute("DELETE FROM docs")
    try:
        assert _found(db, '"vue"') == (["a"], [])
    finally:
        side.execute("ROLLBACK")
        main.execute("ROLLBACK")
        side.close()
        main.close()
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        con = wordindex._read_only(db)
        try:
            con.execute("DELETE FROM word_stale")
        finally:
            con.close()


def test_the_index_is_found_under_any_path(tmp_path):
    path = tmp_path / "dossier d'été #1?" / "listings.db"
    store.upsert_listings([_listing("a", "Vue mer")], path=path)
    assert _found(path, '"vue"') == (["a"], [])


def test_the_index_is_read_by_an_sqlite_that_takes_uris_only_when_asked(db, monkeypatch, tmp_path):
    """Some builds of SQLite read any « file:… » name as a URI (the system's on
    Ubuntu), others only when asked to (the one of uv's Pythons): a name they
    are not asked about is a file of that very name. Stand in for the second."""
    store.upsert_listings([_listing("a", "Vue mer")], path=db)
    real = sqlite3.connect

    def connect(database, *args, uri=False, **kwargs):
        if not uri:
            database = os.path.join(".", database)  # an absolute path stays what it is
        return real(database, *args, uri=bool(uri), **kwargs)

    empty = tmp_path / "cwd"
    empty.mkdir()
    monkeypatch.chdir(empty)
    monkeypatch.setattr(sqlite3, "connect", connect)
    assert _found(db, '"vue"') == (["a"], [])
    assert not list(empty.iterdir())


def test_a_search_does_not_wait_long_for_a_locked_file(db, monkeypatch):
    """A file held whole (out of WAL, an exclusive transaction stops readers):
    the search gives up after its own wait, not sqlite3's five seconds, and
    leaves the pattern to answer."""
    store.upsert_listings([_listing("a", "Vue mer")], path=db)
    monkeypatch.setattr(wordindex, "_READ_WAIT_S", 0.2)
    writer = _raw(db)
    assert writer.execute("PRAGMA journal_mode=DELETE").fetchone()[0] == "delete"
    writer.execute("BEGIN EXCLUSIVE")
    try:
        started = time.monotonic()
        assert wordindex.lookup(db, '"vue"') is None
        waited = time.monotonic() - started
    finally:
        writer.execute("ROLLBACK")
        writer.close()
    assert 0.15 < waited < 4
    assert _found(db, '"vue"') == (["a"], [])


def test_a_query_the_index_cannot_run_is_not_an_error(db, caplog):
    store.upsert_listings([_listing("a", "Vue mer")], path=db)
    with caplog.at_level(logging.DEBUG, logger="arpent.wordindex"):
        assert wordindex.lookup(db, '"vue') is None
    assert [r.getMessage() for r in caplog.records] == [
        'word index: not read (OperationalError: unterminated string)']


def test_the_index_file_is_written_as_listings_db_is(db):
    """WAL: a search reads the index while a write is indexing."""
    store.upsert_listings([_listing("a", "Vue mer")], path=db)
    side = _raw(wordindex.side_path(db))
    assert side.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    side.close()
    assert len(wordindex.fold_table()[1]) == 16
