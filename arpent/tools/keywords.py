"""Free-text keywords → one RE2 pattern per term, matched on title + body.

A term is a comma-separated chunk of the query; its words must appear in
order, at most `MAX_GAP` words apart. That is what « vue mer » means to a
reader: it should match « vue sur la mer » and « vue imprenable sur la mer »,
and it must not match « commerce » (a substring hit on « mer ») — hence word
boundaries rather than `strpos`.

Words are reduced to `\\w+` runs of the folded text before they reach the
pattern, so no user character is ever a regex metacharacter: there is
nothing to escape and nothing to inject.

The query and the searched text are folded alike, by `text.sql_fold_spelled`
in DuckDB and `wordindex.folded` in Python: lower case, accents stripped,
« œ », « ² » or « ﬁ » written out, so that « coeur » finds « cœur » and « m2 »
finds « m² ». What Python marks in an ad (`title_hits`, `excerpt`) is what the
pattern found: it reads it with the same word characters (`re.ASCII`, as RE2).

The pattern is the definition. Where the word index (`arpent.wordindex`) can
answer, `keyword_sql` asks it which ads to keep, and the pattern reads only
the ads the index cannot settle. The ads kept are the same either way.
"""
from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from pathlib import Path
from typing import Optional

from .. import duck, wordindex
from ..text import sql_fold_spelled
from ..wordindex import folded as fold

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


# The searched text, folded the way the query is. Title first so a one-line
# ad still matches.
HAYSTACK = sql_fold_spelled("coalesce(title, '') || ' ' || coalesce(description, '')")


# The words the index holds: the runs of what RE2 calls `\w` in the folded text.
_INDEXED = re.compile(r"[0-9a-z_]+")
_CANDIDATES = "id IN (SELECT unnest(?::VARCHAR[]))"


def index_query(wanted: list[list[str]]) -> tuple[Optional[str], list[bool]]:
    """The FTS5 query no ad matching the patterns can escape, and, per term,
    whether it says exactly what the pattern says.

    To the pattern a text is words (runs of `[0-9a-z_]`, what the index holds)
    apart, and a term matches where its words stand whole, in order, at most
    MAX_GAP words between two of them.

    * A term of one such word: the index says exactly that.
    * Several: `NEAR` keeps every such text, and those with the words in
      another order, so the pattern has to confirm.
    * A word with another character (« straße ») reads as several to the
      pattern, side by side (« stra », « e »): a phrase keeps every text it
      matches, and the pattern confirms. One with no such run at all (« дом »)
      asks the index nothing.

    None when no term asks anything of the index.
    """
    asked, exact = [], []
    for words in wanted:
        runs = [_INDEXED.findall(w) for w in words]
        phrases = [f'"{" ".join(r)}"' for r in runs if r]
        exact.append(runs == [words])
        if len(phrases) == 1:
            asked.append(phrases[0])
        elif phrases:
            # From the end of the first word to the start of the last: a gap
            # after each word but the last, and the words in between.
            between = (len(words) - 1) * MAX_GAP + sum(map(len, runs[1:-1]))
            asked.append(f"NEAR({' '.join(phrases)}, {between})")
    return " AND ".join(asked) or None, exact


def keyword_sql(q: str | None) -> tuple[str, list]:
    """(SQL fragment, params) keeping the ads whose text matches every term.

    Without an index to trust: one ` AND regexp_matches(…)` per term, on every
    ad. With one: the ads the index found, confirmed by the patterns it does
    not answer exactly, and the ads it cannot answer for, by every pattern. A
    CASE, so that DuckDB folds the text of those ads only.
    """
    patterns = [pattern(words) for words in terms(q)]
    every = f" AND regexp_matches({HAYSTACK}, ?)" * len(patterns)
    match, exact = index_query(terms(q))
    found = wordindex.lookup(Path(duck.LISTINGS_DB), match) if match else None
    if found is None:
        return every, patterns
    confirm = [p for i, p in enumerate(patterns) if not exact[i]]
    sql = (f" AND CASE WHEN {_CANDIDATES} THEN true"
           + f" AND regexp_matches({HAYSTACK}, ?)" * len(confirm)
           + f" WHEN {_CANDIDATES} THEN true{every} ELSE false END")
    return sql, [found[0], *confirm, found[1], *patterns]


def title_hits(title: str | None, q: str | None) -> int:
    """How many terms the title alone matches — the relevance tiebreak."""
    folded = fold(title or "")
    return sum(1 for words in terms(q) if re.search(pattern(words), folded, re.ASCII))


def _matches(text: str, q: str | None) -> list[tuple[int, int]]:
    """First match per term, in original character offsets, latest ending first."""
    wanted = terms(q)
    if not wanted:
        return []
    folded = fold(text)
    hits = set()
    for words in wanted:
        if match := re.search(pattern(words), folded, re.ASCII):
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
