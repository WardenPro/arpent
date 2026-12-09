"""Trim level (finition) read from the title of a car ad.

The hedonic fit prices a car from its year, mileage, fuel and gearbox. To it a
Golf GTI and a Golf Life of the same year and mileage are the same car, so the
gap between them lands in the residual scale σ: σ inflates, and a well-priced
GTI looks like a bargain. The trim is almost always written in the title, so
it is read there.

The reading is conservative, because an invented trim is worse than none:

* an explicit table per brand, matched on whole words only;
* the longest label wins: « gt line » beats « gt », « rs line » is not « rs »;
* a one-letter label exists only where that letter is a version of the brand
  (Volkswagen « r », Audi « s »), and « S tronic » and « S&S » (the gearbox and
  stop-start names) are taken out before matching;
* a trim that is not recognised is None, which is the reference level of the
  fit: a miss costs a little precision, an invented trim a wrong price.
"""
from __future__ import annotations

import re
from typing import Optional

from .text import fold

# Trim labels per brand (table key), folded. The words of a label may be
# separated by a space or a hyphen ("gt line", "GT-Line") and must come in order.
_TRIMS: dict[str, tuple[str, ...]] = {
    "volkswagen": ("gti", "gtd", "gte", "r", "r-line", "life", "style", "carat",
                   "highline", "confortline", "comfortline", "trendline"),
    "peugeot": ("gt line", "gt", "allure", "active", "access", "feline", "roadtrip"),
    "renault": ("rs line", "rs", "intens", "zen", "life", "initiale paris", "techno",
                "evolution", "iconic", "limited", "business"),
    "citroen": ("shine", "feel", "live", "c-series"),
    "bmw": ("m sport", "sport line", "luxury"),
    "audi": ("s line", "rs", "s", "design", "ambition"),
    "mercedes": ("amg line", "amg", "avantgarde", "business line"),
    "ford": ("st-line", "st", "titanium", "vignale", "trend"),
    "toyota": ("gr sport", "design", "dynamic", "lounge"),
    "dacia": ("essential", "expression", "extreme", "journey", "prestige", "stepway"),
}

# Folded brand name as sellers type it, to its table key.
_BRANDS: dict[str, str] = {
    "volkswagen": "volkswagen", "vw": "volkswagen",
    "peugeot": "peugeot",
    "renault": "renault",
    "citroen": "citroen",
    "bmw": "bmw",
    "audi": "audi",
    "mercedes": "mercedes", "mercedes-benz": "mercedes", "mercedes benz": "mercedes",
    "ford": "ford",
    "toyota": "toyota",
    "dacia": "dacia",
}


def _whole_words(pattern: str) -> re.Pattern[str]:
    """`pattern` as a whole word: no letter or digit on either side.

    Explicit lookarounds rather than `\\b`, which would also read "_" as a letter.
    """
    return re.compile(rf"(?<![a-z0-9]){pattern}(?![a-z0-9])")


def _label_pattern(label: str) -> str:
    return r"[\s\-]+".join(re.escape(word) for word in re.split(r"[\s\-]+", label))


_LABELS: dict[str, list[tuple[str, re.Pattern[str]]]] = {
    table: [(label, _whole_words(_label_pattern(label))) for label in labels]
    for table, labels in _TRIMS.items()
}

# BMW's M Performance models are named M + three digits + i (M135i, M340i,
# M550i). That is a trim worth more than the M Sport package it is often sold
# with. "M3" and "M4" are full M cars and are not read as one.
_BMW_M_PERFORMANCE = _whole_words(r"m\d{3}i")

_BRAND_IN_TITLE = _whole_words(
    "(" + "|".join(re.escape(b) for b in sorted(_BRANDS, key=len, reverse=True)) + ")")

_S_TRONIC = _whole_words(r"s[\s\-]*tronic")
_S_AND_S = _whole_words(r"s\s*&\s*s")
_R_DOT_S = re.compile(r"(?<![a-z0-9])r\.s\.?(?![a-z0-9])")
_ROAD_TRIP = re.compile(r"road[\s\-]+trip")
_AVANT_GARDE = re.compile(r"avant[\s\-]+garde")


def _normalise(text: str) -> str:
    """Folded title with the spellings that would be misread taken out or joined."""
    text = _S_TRONIC.sub(" ", text)
    text = _S_AND_S.sub(" ", text)
    text = _R_DOT_S.sub("rs", text)              # "R.S." is Renault's "RS"
    text = _ROAD_TRIP.sub("roadtrip", text)      # "Road Trip" is the "roadtrip" label
    return _AVANT_GARDE.sub("avantgarde", text)  # and "Avant-Garde" the "avantgarde" one


def _brand_in_title(text: str) -> Optional[str]:
    match = _BRAND_IN_TITLE.search(text)
    return _BRANDS[match.group(1)] if match else None


def extract_trim(title: Optional[str], brand: Optional[str] = None) -> Optional[str]:
    """The trim named in an ad's title, as a folded label, or None.

    `brand` selects the table. When it is missing or not in the table, the brand
    is read from the title instead, and a title naming no known brand has no trim.
    """
    text = _normalise(fold(title))
    if not text:
        return None
    table = _BRANDS.get(fold(brand)) or _brand_in_title(text)
    if table is None:
        return None
    best: Optional[str] = None
    for label, pattern in _LABELS.get(table, []):
        if pattern.search(text) and (best is None or len(label) > len(best)):
            best = label
    if table == "bmw" and _BMW_M_PERFORMANCE.search(text):
        if best is None or len("m performance") > len(best):
            best = "m performance"
    return best
