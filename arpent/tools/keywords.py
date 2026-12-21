"""Free-text keywords → one RE2 pattern per term, matched on title + body.

A term is a comma-separated chunk of the query; its words must appear in
order, at most `MAX_GAP` words apart. That is what « vue mer » means to a
reader: it should match « vue sur la mer » and « vue imprenable sur la mer »,
and it must not match « commerce » (a substring hit on « mer ») — hence word
boundaries rather than `strpos`.

Words are reduced to `\\w+` runs of the folded text before they reach the
pattern, so no user character is ever a regex metacharacter: there is
nothing to escape and nothing to inject.
"""
from __future__ import annotations

import re
from bisect import bisect_left, bisect_right

from ..text import fold

MAX_TERMS = 8
MAX_WORDS = 6
MAX_GAP = 3
_WORD = re.compile(r"\w+")


def terms(q: str | None) -> list[list[str]]:
    """`"vue mer, piscine"` → `[["vue", "mer"], ["piscine"]]` (folded, capped)."""
    if not q:
        return []
    out = []
    for chunk in q.split(","):
        words = _WORD.findall(fold(chunk))[:MAX_WORDS]
        if words:
            out.append(words)
    return out[:MAX_TERMS]


def pattern(words: list[str]) -> str:
    """In-order words with up to MAX_GAP words between consecutive ones."""
    gap = rf"(?:\W+\w+){{0,{MAX_GAP}}}?\W+"
    return r"\b" + gap.join(words) + r"\b"


# The searched text, folded the same way `text.fold` folds the query: lower
# case, accents stripped. Title first so a one-line ad still matches.
HAYSTACK = "lower(strip_accents(coalesce(title, '') || ' ' || coalesce(description, '')))"


def keyword_sql(q: str | None) -> tuple[str, list[str]]:
    """(` AND regexp_matches(…)` fragment per term, params)."""
    sql, params = "", []
    for words in terms(q):
        sql += f" AND regexp_matches({HAYSTACK}, ?)"
        params.append(pattern(words))
    return sql, params


def title_hits(title: str | None, q: str | None) -> int:
    """How many terms the title alone matches — the relevance tiebreak."""
    folded = fold(title)
    return sum(1 for words in terms(q) if re.search(pattern(words), folded))


def _matches(text: str, q: str | None) -> list[tuple[int, int]]:
    """First match per term, in original character offsets, latest ending first."""
    wanted = terms(q)
    if not wanted:
        return []
    folded = fold(text)
    hits = set()
    for words in wanted:
        if match := re.search(pattern(words), folded):
            start, end = match.span()
            # Decomposed accents and ligatures can shift later positions.
            if fold(text[start:end]) != match.group():
                def length(i: int) -> int:
                    return len(fold(text[:i]))

                offsets = range(len(text))
                start = bisect_right(offsets, start, key=length) - 1
                end = bisect_left(offsets, end, key=length)
            hits.add((end, start))
    return sorted(hits, reverse=True)


def excerpt(text: str, q: str | None, limit: int) -> str:
    """Keep the original wording, including negations around distant matches."""
    if len(text) <= limit:
        return text
    flat = " ".join(text.split())
    if len(flat) <= limit:
        return flat
    # Allow at least 48 characters of context per passage. Keep the rest for
    # the opening, adding passages only for words it would otherwise lose.
    hits = _matches(flat, q)[:limit // 96]
    head, right, tail = limit - 1, len(flat), ""
    for end, at in hits:
        if end <= head:
            break
        width = min(240, limit // (2 * len(hits)))
        # Anchor short phrases one third in. Merge overlapping windows so
        # the join cannot lose a negation or insert a space inside a word.
        start = min(right, max(at - width // 3, end - width))
        if start + width < right:
            tail = ("… " + tail).rstrip()
            right = start + width
        tail = flat[start:right] + tail
        right = start
        head = limit - len(tail) - 2
    return flat[:head].rstrip() + ("… " + tail if tail else "…")
