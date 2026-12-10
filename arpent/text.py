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
