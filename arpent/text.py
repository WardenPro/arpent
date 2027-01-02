"""Accent- and case-insensitive text folding.

Vehicle labels are the reason this exists. leboncoin writes them the way a
French catalogue does — "Citroën", "Électrique", "Boîte de vitesse" — while
every caller (an LLM filling a filter dict, a config file, a CLI flag) types
them the way a keyboard does: "Citroen", "electrique". Comparing the two
directly drops every matching ad, and it does so silently: the URL asks
leboncoin for the right cars, the post-fetch matcher throws them all away and
the search returns an empty list that looks like "no such car for sale".

`fold` is the single normal form both sides go through: NFKD-decomposed,
combining marks stripped, lowercased, whitespace collapsed. It is registered
as a SQLite function too (see `store._connect`), so the cohort queries fold
on both sides of the comparison exactly like the Python matcher does.

`sql_fold_spelled` is the fold of the texts people search by word, a DuckDB
expression: it also spells out what a keyboard does not type (« cœur »,
« 50 m² », the « ﬁ » of a pasted PDF). It is the only definition of that fold:
Python asks DuckDB what it makes of each character (`wordindex.folded`).
"""
from __future__ import annotations

import unicodedata
from typing import Optional


def fold(s: Optional[str]) -> str:
    """Case- and accent-insensitive normal form. None → ""."""
    if not s:
        return ""
    decomposed = unicodedata.normalize("NFKD", s)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(stripped.lower().split())


# What a keyboard types for characters ads are written with and `strip_accents`
# keeps: French ligatures, « m² », the « ﬁ » of a pasted PDF. Lower case only:
# the text is lowered first (« Œuvre »). Each entry is one more `replace` on the
# text of every ad a search reads: these eleven are 9 % of the read of a French
# text; full-width letters (« Ｔ２ »), which no French ad is written in, cost half
# as much again.
SPELLED = {"œ": "oe", "æ": "ae", "²": "2", "³": "3", "ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl",
           "ﬃ": "ffi", "ﬄ": "ffl", "ℓ": "l", "㎡": "m2"}


def sql_fold_spelled(text: str) -> str:
    """The DuckDB expression that folds the SQL expression `text`: lower case,
    accents stripped, the characters of `SPELLED` written out.

    A text of as many bytes as characters is ASCII: it has none of them, nor any
    accent, and lowering it is the whole fold, at a quarter of the cost."""
    out = f"lower(strip_accents({text}))"
    for char, letters in SPELLED.items():
        out = f"replace({out}, '{char}', '{letters}')"
    return f"CASE WHEN strlen({text}) = length({text}) THEN lower({text}) ELSE {out} END"
