"""The figures of a reply that nobody gave: the general agent's own sums.

The general agent has no data and no calculator (`agents.GENERAL`): a price, a
rate or a monthly payment it writes comes from a specialist, from the person, or
from its head. Its instructions forbid the last, and a model may still do it.
`unsourced` finds them, so that `loop.run` can send the reply back instead of
showing it.

Only amounts and percentages count (« 1 109 €/mois », « 250 k€ », « 4,5 % »): a
surface, a duration or a year is rarely a sum. A figure is sourced when it is in
the conversation, as it is or rounded: « environ 4 000 €/m² » for a 4 025 read
in a chart is a way to say it, not another figure.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

# French (« 250 000,50 », with any of the spaces a model writes), JSON (`250000.5`) or
# an ad's « 250.000 ». Not the 3 of « T3 200 000 € ».
_NUMBER = r"(?<![\w.,])(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?)"
_ANY = re.compile(_NUMBER)
_FIGURE = re.compile(rf"(?P<number>{_NUMBER})[ \u00a0\u202f*]*"
                     r"(?P<unit>k€|M€|millions? d['’]euros|€|euros?\b|%)", re.IGNORECASE)
_SCALE = {"k€": 1_000, "m€": 1_000_000, "mi": 1_000_000}  # by the unit's first two letters
# « à 100 % », « 0 % » : ways of speaking.
_IDIOMS = {0.0, 100.0}


def _values(number: str, scale: int = 1) -> set[float]:
    """What a number as written may be worth: « 250.000 » is 250 or, in an ad, 250 000."""
    value = float(re.sub(r"\s", "", number).replace(",", "."))
    readings = {value, value * 1_000} if re.fullmatch(r"\d{1,3}[.,]\d{3}", number) else {value}
    return {round(v * scale, 6) for v in readings}


def _amount(figure: re.Match[str]) -> set[float]:
    """What a figure as written is worth: « 250 k€ » is 250 000."""
    return _values(figure["number"], _SCALE.get(figure["unit"].lower()[:2], 1))


def _roundings(value: float) -> set[float]:
    """`value` and the shorter ways to say it: 4 025 is 4 000, 1 109.2 is 1 109, 1 110 or
    1 100. One significant digit alone is another figure, except under ten; so is a third
    decimal."""
    whole = len(str(int(value)))
    return {value, *(round(value, digits) for digits in range(min(0, 2 - whole), 3))}


def known(texts: Iterable[str]) -> set[float]:
    """Every number of these texts, and how it may be said."""
    out: set[float] = set()
    for text in texts:
        found = [v for number in _ANY.findall(text) for v in _values(number)]
        found += [v for m in _FIGURE.finditer(text) for v in _amount(m)]
        # A tool writes some rates as a share: 0.045 is 4,5 %.
        found += [v * 100 for number in _ANY.findall(text) if (v := min(_values(number))) < 1]
        for value in found:
            out |= _roundings(value)
    return out


def unsourced(reply: str, texts: Iterable[str]) -> list[str]:
    """The amounts and percentages of `reply` found nowhere in `texts`, as written."""
    figures = list(_FIGURE.finditer(reply))
    if not figures:
        return []
    said = known(texts)
    invented = [m for m in figures if not (
        _amount(m) & (said | _IDIOMS if m["unit"] == "%" else said))]
    return list(dict.fromkeys(re.sub(r"[*\s]+", " ", m.group()) for m in invented))
