"""`comparable_sql` says in DuckDB (RE2) what `scoring.sale_warning` says in Python,
on any ad: `\\s`, `\\w`, `\\d`, `\\b` and case do not mean the same to the two engines.
"""
from __future__ import annotations

import re
import sys

import duckdb
import pytest
from hypothesis import given, settings, strategies as st

from arpent import scoring
from arpent.web import data

from .hypothesis_profiles import examples


@pytest.fixture(scope="module")
def ask():
    """What the SQL and the Python say of each `(kind, price, title, description)`:
    two lists, the SQL as a store that has read nothing would run it."""
    con = duckdb.connect()
    con.execute("CREATE TABLE ads (i INTEGER, kind VARCHAR, price DOUBLE, title VARCHAR, description VARCHAR)")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(data, "has_listing_column", lambda name: False)
        sql = f"SELECT {data.comparable_sql()} FROM ads ORDER BY i"

    def both(rows: list[tuple]) -> tuple[list, list]:
        con.execute("DELETE FROM ads")
        con.executemany("INSERT INTO ads VALUES (?, ?, ?, ?, ?)", [(i, *r) for i, r in enumerate(rows)])
        return ([v for (v,) in con.execute(sql).fetchall()],
                [scoring.sale_warning(dict(zip(("kind", "price", "title", "description"), r, strict=True))) is None
                 for r in rows])

    yield both
    con.close()


def assert_agree(ask, rows: list[tuple]) -> None:
    said, expected = ask(rows)
    assert [(r, s) for r, s, e in zip(rows, said, expected, strict=True) if s is not e] == []


def sale(title: str | None = None, description: str | None = None) -> tuple:
    return "for_sale", 90_000, title, description


# ---------------------------------------------------------------- any ad

_WORDS = (
    "viager bouquet et rente viag occupé occupe occupée par le vendeur propriétaire vente à a terme payé paye "
    "mensualité mensualit paiement échelonné nue propriété démembrement usufruit adjudication aux enchères "
    "publiques licitation pas non jamais aucun aucunes sans ni hors rien zéro libre exempte franc de du des la "
    "les un une en au jour signature l'acte l’acte suite immédiatement sous mais bien sera actuellement est "
    "été encore gros petit véhicule vendu vendue livré livrée situé classé soumis grevé concerné déclaré "
    "néant n'est n’a plus d' d’ l' cherche cherchons recherche je nous acheter appartement appart maison "
    "studio terrain immeuble garage parking T3 f4 immobilier eu dans pour par tout toutes"
).split()
# What an engine may take for something else: spaces, line breaks, case that folds
# apart, digits and letters outside ASCII, the signs the copy of the text uses.
_ODD = [
    " ", "  ", "\t", "\n", "\r", "\r\n", "\x0b", "\x0c", "\x1c", "\x1f", "\x85", "\xa0", "\u1680", "\u2009",
    "\u200a", "\u2028", "\u2029", "\u202f", "\u205f", "\u3000", "\u200b", "\ufeff", "\x00",
    "-", "‐", ".", ",", ";", ":", "!", "?", "/", "|", "(", ")", "(s)", "'", "’", "ʼ", "_", "~", "`", "@", "#", "%",
    "&", "0", "1", "2", "25", "٣", "३", "２", "²", "½", "Ⅻ", "é", "É", "ë", "e\u0301", "ç", "İ", "ı", "ſ", "K",
    "µ", "ß", "œ", "Ω", "ǅ", "ﬁ", "𝐚", "𝟘", "🏠",
]
_SWAPS = st.sampled_from([{}, {"i": "İ"}, {"i": "ı"}, {"s": "ſ"}, {"é": "É"}, {"é": "e"}, {"e": "é"},
                          {"'": "’"}, {" ": "\xa0"}])


@st.composite
def _word(draw) -> str:
    word = draw(st.sampled_from(_WORDS))
    for old, new in draw(_SWAPS).items():
        word = word.replace(old, new)
    return draw(st.sampled_from([str, str, str.upper, str.title]))(word)


_MENTIONS = st.sampled_from([
    "viager", "VIAGER", "vİager", "bouquet et rente", "rente viagère", "occupé par le vendeur",
    "occupée par le propriétaire", "vente à terme", "payé à terme", "bouquet, mensualité",
    "mensualité puis bouquet", "paiement échelonné", "nue-propriété", "nue\xa0propriété", "usufruit",
    "démembrement", "adjudication", "vente aux enchères", "enchères publiques", "licitation", "viageré",
])
_DENIALS = st.sampled_from(["pas de", "non", "jamais", "aucun", "sans", "ni", "hors", "rien à", "zéro",
                            "libre de", "franc de", "n'est plus en", "n’a pas été", "pas-de", "PAS\u2009DE",
                            "non\ndéclaré", "pas d'", "pas de la", "panon", "pas" + " de" * 6])
_ANSWERS = st.sampled_from([": non", " : aucun", "s : non.", "(s) : néant", " :\xa0NON,", "e: aucune\n",
                            " : non loin", " : nonobstant", "xxxx : non", " : non |"])
_LEAVES = st.sampled_from([
    "libre à la vente", "vendu libre", "livré libre", "libre à l'acte", "libre au jour de la vente",
    "libre de suite", "libre immédiatement", "libre au 2 mai", "libre le ١", "libre sous 3 mois",
    "libre au décès", "libre à la signature",
])
_JOINTS = st.sampled_from(["", " ", ", ", ";", "(", "-", " mais ", " et sera actuellement ", ". ", "\n", "\xa0"])
# Around the 90 characters a mention looks back and ahead.
_PADS = st.one_of(st.sampled_from([" ", "\xa0", "\n", "-", ""]),
                  st.builds(str.__mul__, st.sampled_from([" ", "\u2009", "a ", ". "]), st.integers(20, 100)))


@st.composite
def _clause(draw) -> str:
    mention = draw(_MENTIONS)
    shape = draw(st.integers(0, 4))
    if shape == 1:
        return draw(_DENIALS) + draw(_PADS) + mention
    if shape == 2:
        return mention + draw(_ANSWERS)
    if shape == 3:
        parts = ["occupé par le vendeur", draw(_LEAVES)]
        if draw(st.booleans()):
            parts.reverse()
        return draw(_PADS).join([mention if draw(st.booleans()) else "", parts[0] + draw(_JOINTS) + parts[1]])
    if shape == 4:
        return draw(st.sampled_from(["", " ", "\xa0", "x"])) + mention + draw(st.sampled_from(["", "x", "é", "s"]))
    return mention


_PIECE = st.one_of(_clause(), _word(), st.sampled_from(_ODD), _PADS,
                   st.characters(exclude_categories=("Cs",)))
_TEXT = st.one_of(st.none(), st.lists(st.tuples(_PIECE, st.sampled_from(["", " ", " ", "\xa0"])), max_size=12)
                  .map(lambda pairs: "".join(a + b for a, b in pairs)))
_TITLE = st.one_of(_TEXT, st.tuples(
    st.sampled_from(["", " ", "\xa0", "x"]), st.sampled_from(["Je", "NOUS", "", "Recherche"]),
    st.sampled_from([" ", "\u2009", "\n", ""]), st.sampled_from(["cherche", "recherchons", "RECHERCHE", "cherch"]),
    st.sampled_from([" ", "\xa0", " à acheter ", " a\u202facheter un ", " une "]),
    st.sampled_from(["maison", "appartements", "T3", "t٣", "bien immobilier", "bien\xa0immobilier", "maisonette",
                     "maisoné", "parking"]),
    st.sampled_from(["", " viager", "é", "_", "²"])).map("".join))
_AD = st.tuples(
    st.sampled_from(["for_sale"] * 8 + ["for_rent", "car", "For_Sale", "", None]),
    st.sampled_from([90_000] * 8 + [None, -1, 0, 0.5, 1, 1.5, 2, 10**12]),
    _TITLE, _TEXT,
)


@settings(max_examples=examples(150), deadline=None)
@given(st.lists(_AD, min_size=20, max_size=40))
def test_sql_says_of_any_ad_what_sale_warning_says(ask, rows):
    assert_agree(ask, rows)


# ---------------------------------------------------------------- the reproductions


@pytest.mark.parametrize(("row", "ordinary"), [
    (sale(description="nue\xa0propriété"), False),        # `\s` is ASCII in RE2
    (sale(description="Viager\xa0: non"), True),
    (sale(description="pas\u2009de viager"), True),
    (sale(description="vente\u202fà terme"), False),
    (sale(description="vİager"), False),                  # `(?i)` of RE2 ignores İ and ı
    (sale(description="vıager"), False),
    (sale(description="viageré"), True),                  # `\b` is ASCII in RE2
    (sale(description="éviager"), True),
    (sale(title="cherche\xa0maison"), False),
    (sale(title="Cherche t٣"), False),                    # `\d` too
    (sale(title="Cherche maisoné"), True),
    (sale(description="n’étaié plus viager"), True),      # and `\w`
    (sale(description="Viager : non\n"), True),           # `$` before a last line break
    ((None, 90_000, "Viager", None), True),
    (("for_sale", None, "T3", None), True),
    (("for_sale", 1, "T3", None), False),
    (("for_sale", 2, "T3", None), True),
    (("for_rent", 0, "Viager", None), True),
    (sale(), True),
    (sale(description="T3. Cherche maison"), True),       # only the title says who buys
    (sale(title="Cherche", description="maison"), True),  # and it alone
    (sale(title="T3", description="bouquet. mensualité"), True),
    (sale(description="pas de bouquet et renteviager"), True),
    (sale(description="Pas de viager. Pas de viagerviager"), True),
])
def test_the_ads_the_two_readings_disagreed_on(ask, row, ordinary):
    assert ask([row]) == ([ordinary], [ordinary])


# ------------------------------------------- the 90 characters a mention reads around


@pytest.mark.parametrize(("text", "gap"), [
    ("pas{}viager", " "),                     # the denial starts before the window
    ("non pas{}viager", "\xa0"),
    ("x pas{}de viager", " "),
    ("occupé par le vendeur{}libre de suite", " "),     # the owner who leaves ends after it
    ("libre de suite{}occupé par le vendeur", " "),     # …or starts before it
    ("vendu libre{}occupé par le vendeur", "\u2009"),
])
def test_the_reach_of_a_mention_is_the_same(ask, text, gap):
    rows = [sale(description=text.format(gap * n)) for n in range(1, 110)]
    said, expected = ask(rows)
    assert said == expected
    assert set(expected) == {True, False}  # the reach was crossed


@pytest.mark.parametrize("lead", ["", "a", "é", " ", ".", "x" * 100])
def test_the_word_boundary_at_the_edge_of_the_window_is_the_same(ask, lead):
    """`re` looks behind the position a search starts from; the copy of the window must too."""
    rows = [sale(description=lead + "vendu libre" + " " * n + "occupé par le vendeur") for n in range(55, 100)]
    rows += [sale(description=lead + "non" + " " * n + "viager") for n in range(75, 100)]
    assert_agree(ask, rows)


# ------------------------------------------- every character, every piece of a pattern


@pytest.fixture(scope="module")
def unicode_table():
    """Every character a column can hold, and its copy as the SQL makes it."""
    from arpent import sale_sql

    con = duckdb.connect()
    con.execute(f"""CREATE TABLE chars AS SELECT n, c, {sale_sql._reencoded('c')} AS copy
        FROM (SELECT range AS n, chr(range::INTEGER) AS c FROM range({sys.maxunicode + 1})
              WHERE range NOT BETWEEN 55296 AND 57343)""")
    yield con
    con.close()


def test_every_character_has_a_copy_of_one_ascii_character(unicode_table):
    assert unicode_table.execute(
        "SELECT count(*), count(*) FILTER (WHERE length(copy) <> 1 OR ascii(copy) > 127) FROM chars"
    ).fetchone() == (sys.maxunicode + 1 - 2048, 0)


def test_no_piece_of_a_pattern_tells_a_character_from_its_copy(unicode_table):
    """With one character in, one out, this is what makes RE2 read the copy as `re`
    reads the text. And the pattern that picks the ads to copy misses none of them."""
    from arpent import sale_sql

    pieces = {t for p in sale_sql._patterns() for t in sale_sql._TOKEN.findall(p)}
    pieces = {t for t in pieces if t not in sale_sql._SYNTAX | {"$"} and t[0] != "{"}
    pieces = sorted(pieces - {r"\b"}) + [r"\w"]  # `\b` is where `\w` starts or stops
    every = "".join(map(chr, range(sys.maxunicode + 1)))
    hinted = {t for p in sale_sql._patterns()[:-3] for t in sale_sql._TOKEN.findall(p)}

    def matched(column: str, pattern: str) -> set[int]:
        return {n for (n,) in unicode_table.execute(
            f"SELECT n FROM chars WHERE regexp_full_match({column}, ?)", [pattern]).fetchall()}

    wrong = []
    for piece in pieces:
        python = {m.start() for m in re.finditer(piece, every, re.I) if not 0xD800 <= m.start() <= 0xDFFF}
        # The classes `\w`, `\s`, `\d` are not case: `_exact` leaves them as they are.
        if differ := python ^ matched("copy", sale_sql._exact(piece)):
            wrong.append((piece, "copy", sorted(differ)[:5]))
        if piece in hinted - {r"\b"} and (missed := python - matched("c", sale_sql._hint(piece))):
            wrong.append((piece, "hint", sorted(missed)[:5]))
    assert not wrong


# ---------------------------------------------------------------- what the patterns may say


@pytest.mark.parametrize("pattern", [r"(?=a)", "a(b)", "a.", r"a\Z", r"\1", "[a-z]", r"\W"])
@pytest.mark.parametrize("spelled", ["_exact", "_hint"])
def test_a_pattern_the_sql_cannot_say_is_refused(spelled, pattern):
    from arpent import sale_sql

    with pytest.raises(ValueError, match="cannot be said|only .* groups|a range in"):
        getattr(sale_sql, spelled)(pattern)


@pytest.mark.parametrize(("patterns", "why"), [
    (("a~",), "kept for"), (("_",), "kept for"), (("7",), "kept for"), (("`",), "kept for"),
    (("a\u2009b",), "the space"), (("\u017f",), "at once"),
])
def test_a_character_the_copy_cannot_hold_is_refused(monkeypatch, patterns, why):
    from arpent import sale_sql

    monkeypatch.setattr(sale_sql, "_patterns", lambda: patterns)
    sale_sql._unicode.cache_clear()
    try:
        with pytest.raises(ValueError, match=why):
            sale_sql._unicode()
    finally:
        sale_sql._unicode.cache_clear()


@pytest.mark.parametrize(("version", "spelled"), [
    ("1.1.0", "x -> x"), ("1.2.2", "x -> x"), ("1.3.0", "lambda x: x"), ("2.0.1", "lambda x: x"),
])
def test_a_lambda_is_written_for_the_duckdb_installed(monkeypatch, version, spelled):
    from arpent import sale_sql

    monkeypatch.setattr(duckdb, "__version__", version)
    assert sale_sql._fn("x", "x") == spelled


def test_a_text_is_quoted_in_printable_ascii():
    from arpent import sale_sql

    text = "l'été\n\x00\xa0🏠 \\s ~"
    sql = sale_sql._sql(text)
    assert sql.isascii() and sql.isprintable()
    assert duckdb.execute(f"SELECT {sql}").fetchone() == (text,)


def test_the_hint_drops_word_boundaries_and_upper_bounds():
    """Both only narrow a match, and the hint may match too much, never too little."""
    from arpent import sale_sql

    a, b = sale_sql._hint("a"), sale_sql._hint("b")
    assert sale_sql._hint(r"\ba{1,3}b{2}\b") == a + "{1,}" + b + "{2}"


def test_the_end_of_a_text_is_the_end_re_sees():
    """`$` of `re` also stands before a last line break."""
    from arpent import sale_sql

    for spelled in (sale_sql._exact("a$"), sale_sql._hint("a$")):
        assert [duckdb.execute("SELECT regexp_matches(?, ?)", [text, spelled]).fetchone()[0]
                for text in ("a", "a\n", "a\n\n", "ab")] == [True, True, False, False]
