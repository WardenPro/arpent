"""`scoring.sale_warning` said in DuckDB SQL, for the sales the store has not read.

The two readings used to be two texts: the Python patterns, and the same patterns
handed as they were to RE2. They are not the same language. In RE2 `\\s`, `\\w`, `\\d`
and `\\b` only know ASCII and `(?i)` folds by other tables than Python's, so
« nue\u00a0propriété » (a no-break space) was a special sale to Python and an ordinary
one to the medians. And cutting the denied mentions out of the text is not what
`scoring._mention` does: it reads each mention in turn, in a bounded context.

So nothing is written twice. The SQL is derived from the patterns of `scoring`:

- `_hint`: on every unread sale, one pattern that matches whenever a rule of Python
  could, and a little more often (no word boundary, no bound on a repeat). Each of its
  characters is spelled as the set of characters `re` takes for it, so no table of RE2
  is involved. An ad it does not match is ordinary, and most are.
- `_reencoded`: on the few it matches, a copy of the text in which every character is
  replaced by one ASCII character that the patterns cannot tell from it: a letter of
  the patterns by one sign whatever its case, any other space by a tab, any other word
  character by `_`… What RE2 says of an ASCII text is what `re` says of it, word
  boundaries included, and the copy has the length of the text, so a position in one
  is the same position in the other.
- `ordinary_sql`: `scoring._mention` on that copy, mention by mention: the denial that
  ends where it starts, the answer that follows it, the owner who leaves around it.

tests/test_sale_sql.py holds the proof: every character of Unicode against every
piece of the patterns, and any text against `sale_warning`.
"""
from __future__ import annotations

import functools
import re
import string
import sys
from array import array
from typing import NamedTuple

from . import scoring

# What stands, in the re-encoded text, for the characters no pattern names: any other
# sign, word character, digit and space. A pattern naming one of them is refused.
_OTHER, _WORD, _DIGIT, _SPACE = "~", "_", "0", "\t"
# Stand for the signs outside ASCII that a pattern names (« ’ »); the capital letters,
# free once the text is in lower case, stand for its letters (« é »).
_SIGNS = "`@#%&"
_KEPT_SPACES = " \n\r"
_CUT = 167  # « § », outside ASCII: no re-encoded text holds it

_TOKEN = re.compile(r"\\.|\[\^?(?:\\.|[^\]\\])+\]|\(\?:|\{\d+(?:,\d*)?\}|.", re.S)
_SYNTAX = frozenset({"(?:", ")", "|", "?", "+", "*", "^"})
_CLASSES = frozenset({r"\s", r"\w", r"\d", r"\n", r"\r"})


def _patterns() -> tuple[str, ...]:
    """Every pattern `sale_warning` reads, the buyer's title first."""
    return (scoring.BUYER_TITLE.pattern, *(p.pattern for p, _ in scoring.SPECIAL_SALES),
            scoring.NEGATION, scoring.ANSWERED_NO, scoring.OWNER_LEAVES)


def _members(token: str) -> tuple[str, list[str]]:
    """`[^.\\n]` → its negation mark and its members."""
    mark = "^" if token[1] == "^" else ""
    members = re.findall(r"\\.|.", token[1 + len(mark):-1], re.S)
    if "-" in members[1:-1]:
        raise ValueError(f"a range in {token}: write its members out")
    return mark, members


def _escape(token: str, known: frozenset[str] = _CLASSES) -> str:
    """An escape both engines read alike once the text is re-encoded, or a refusal:
    a lookaround, a back-reference or `\\Z` has no RE2 for it."""
    if token in known or (not token[1].isalnum() and token[1].isascii()):
        return token
    raise ValueError(f"{token} cannot be said in RE2")


def _named(pattern: str) -> set[str]:
    """The characters a pattern names: only they need an image of their own."""
    named: set[str] = set()
    for token in _TOKEN.findall(pattern):
        if token[0] == "[":
            named.update(m[-1] for m in _members(token)[1] if m not in _CLASSES | {r"\S"})
        elif token[0] == "\\":
            named.update(token[1:] if token not in _CLASSES | {r"\b"} else "")
        elif len(token) == 1 and token not in _SYNTAX | {"$"}:
            named.add(token)
    return named


class _Unicode(NamedTuple):
    """What `re` says of every character, asked of `re` itself: neither the Unicode
    tables of RE2 nor those of another Python are trusted to say the same."""
    spaces: list[tuple[int, int]]
    digits: list[tuple[int, int]]   # outside ASCII
    words: list[tuple[int, int]]    # outside ASCII
    image: dict[str, str]           # the characters whose image is not themselves
    folds: dict[str, str]           # a named character → all that `re.I` takes for it


def _spans(pattern: str, every: str, start: int = 0) -> list[tuple[int, int]]:
    return [(m.start(), m.end() - 1) for m in re.finditer(pattern, every) if m.start() >= start]


@functools.cache
def _unicode() -> _Unicode:
    # Every character at the index of its code point, lone surrogates included.
    every = array("I", range(sys.maxunicode + 1)).tobytes().decode(f"utf-32-{sys.byteorder[0]}e", "surrogatepass")
    named = sorted(set().union(*map(_named, _patterns())))
    reserved = {_OTHER, _WORD, _SPACE, *_SIGNS, *string.digits} & set(named)
    if reserved:
        raise ValueError(f"the patterns name {sorted(reserved)}, kept for the characters they do not name")
    candidates = re.findall("[" + "".join(map(re.escape, named)) + "]", every, re.I)
    folds = {c: "".join(x for x in candidates if re.fullmatch(re.escape(c), x, re.I)) for c in named}
    spaces = _spans(r"\s+", every)
    image = {c: c.lower() for c in string.ascii_uppercase} | dict.fromkeys(_SIGNS, _OTHER)
    letters, signs = iter(string.ascii_uppercase), iter(_SIGNS)
    for c in named:
        if c.isascii():
            target = c.lower()
        elif c.isspace():
            raise ValueError(f"the patterns name the space {c!r}")
        else:
            target = image.get(c) or next(letters if re.match(r"\w", c) else signs)
        for x in folds[c]:
            if image.setdefault(x, target) != target:
                raise ValueError(f"{x!r} is {image[x]!r} and {target!r} at once")
    for lo, hi in spaces:
        image.update((chr(n), _SPACE) for n in range(lo, hi + 1) if chr(n) not in _KEPT_SPACES)
    return _Unicode(spaces, _spans(r"\d+", every, 128), _spans(r"\w+", every, 128),
                    {c: to for c, to in image.items() if c != to}, folds)


def _exact(pattern: str) -> str:
    """The pattern for the re-encoded text: each named character becomes its image."""
    image = _unicode().image
    out = []
    for token in _TOKEN.findall(pattern):
        if token[0] == "[":
            mark, members = _members(token)
            out.append("[" + mark + "".join(_escape(m, _CLASSES | {r"\S"}) if len(m) == 2 else image.get(m, m)
                                            for m in members) + "]")
        elif token == "$":
            # `$` of `re` also stands before a last line break; `$` of RE2 does not.
            out.append(r"(?:\n?\z)")
        elif token in _SYNTAX or token[0] == "{":
            out.append(token)
        elif token[0] == "\\":
            out.append(_escape(token, _CLASSES | {r"\b"}))
        elif token in "(.":
            raise ValueError(f"{token} in {pattern}: only (?:…) groups and named characters")
        else:
            out.append(image.get(token, token))
    return "".join(out)


def _class(ranges: list[tuple[int, int]]) -> str:
    return "".join(f"\\x{{{lo:x}}}" + (f"-\\x{{{hi:x}}}" if hi > lo else "") for lo, hi in ranges)


def _wide(member: str) -> str:
    """The members of the RE2 class that takes what `re.I` takes for `member`."""
    u = _unicode()
    if member == r"\s":
        return _class(u.spaces)
    if member == r"\d":
        return "0-9" + _class(u.digits)
    if len(member) == 2:
        return _escape(member, frozenset({r"\n", r"\r"}))
    return _class([(ord(x), ord(x)) for x in u.folds[member]])


def _hint(pattern: str) -> str:
    """A pattern for the text as it is, that matches wherever `pattern` does with
    `re.I`, and elsewhere too: it only tells which ads are worth re-encoding."""
    out = []
    for token in _TOKEN.findall(pattern):
        if token == r"\b":
            continue
        if token[0] == "[":
            mark, members = _members(token)
            out.append("[" + mark + "".join(map(_wide, members)) + "]")
        elif token[0] == "{":
            # A repeat without its upper bound: fewer states for RE2 to walk.
            out.append(token.split(",")[0] + ",}" if "," in token else token)
        elif token == "$":
            out.append(r"(?:\n?\z)")
        elif token in _SYNTAX:
            out.append(token)
        elif token in "(.":
            raise ValueError(f"{token} in {pattern}: only (?:…) groups and named characters")
        else:
            out.append("[" + _wide(token) + "]")
    return "".join(out)


def _sql(text: str) -> str:
    """A SQL expression for `text`, in printable ASCII: an odd space or a control
    character is not left raw in a query."""
    return " || ".join(f"chr({ord(part)})" if len(part) == 1 and not " " <= part <= "~"
                       else "'" + part.replace("'", "''") + "'"
                       for part in re.findall(r"[ -~]+|[^ -~]", text))


def _reencoded(text: str) -> str:
    """SQL for the copy of `text` that RE2 reads as `re` reads `text`."""
    u = _unicode()
    out = f"translate({text}, {_sql(''.join(u.image))}, {_sql(''.join(u.image.values()))})"
    for ranges, image in ((u.digits, _DIGIT), (u.words, _WORD), ([(0x80, sys.maxunicode)], _OTHER)):
        out = f"regexp_replace({out}, '[{_class(ranges)}]', '{image}', 'g')"
    return out


def _fn(name: str, body: str) -> str:
    """A DuckDB lambda: `x -> …` is all DuckDB knows before 1.3, and an error from 2.0."""
    import duckdb

    arrow = tuple(int(n) for n in re.findall(r"\d+", duckdb.__version__)[:2]) < (1, 3)
    return f"{name} -> {body}" if arrow else f"lambda {name}: {body}"


def _let(value: str, name: str, body: str) -> str:
    """`body` with `name` bound to `value`, computed once per row."""
    return f"list_transform([{value}], {_fn(name, body)})[1]"


def _quoted(pattern: str) -> str:
    return "'" + pattern.replace("'", "''") + "'"


def _matches(text: str, pattern: str) -> str:
    """SQL for `text` cut around the successive matches of `pattern`, those `re.finditer`
    gives: what precedes the first, the first, what follows it, the second… Not from
    `regexp_split_to_array`: before DuckDB 2.0 it searches each rest on its own, where a
    `\\b` no longer sees the character before."""
    return (f"string_split(regexp_replace({text}, {_quoted(pattern)}, "
            f"chr({_CUT}) || '\\0' || chr({_CUT}), 'g'), chr({_CUT}))")


def _count(cut: str) -> str:
    return f"range(1, len({cut}) // 2 + 1)"


def _start(cut: str, i: str) -> str:
    """Where the match `i` of `cut` starts: the length of all that precedes it."""
    return f"length(array_to_string(list_slice({cut}, 1, 2 * {i} - 1), ''))"


def _length(cut: str, i: str) -> str:
    return f"length({cut}[2 * {i}])"


def _any(items: str, name: str, test: str) -> str:
    return f"coalesce(list_bool_or(list_transform({items}, {_fn(name, test)})), false)"


@functools.cache
def ordinary_sql() -> str:
    """SQL for « the words of this sale warn of nothing »: true where `sale_warning`
    finds neither a buyer's request in `title` nor a special sale in `title` and
    `description`. The price is not in the words: the caller compares it."""
    buyer, *special = _patterns()[:-3]
    denial, answer, leaves = map(_exact, _patterns()[-3:])
    reach = scoring._CONTEXT_CHARS
    text = "(coalesce(title, '') || ' ' || coalesce(description, ''))"
    # One character before the text, for what a pattern asks of the character before
    # a match: `re` looks at it even when the search starts later.
    before = f"('{_OTHER}' || text_)"
    start, end = "at_.s", "(at_.s + at_.n)"
    first = f"greatest({start} - {reach}, 0)"
    # `scoring._mention`: `_NEGATED.search(text, first, start)`…
    denied = (f"regexp_matches(substr({before}, {first} + 1, {start} - {first} + 1), "
              + _quoted(rf"(?s:.)(?:{denial})\z") + ")")
    # … `_ANSWERED_NO.match(text, end)`…
    answered = f"regexp_matches(substr({before}, {end} + 1), {_quoted(f'^(?s:.)(?:{answer})')})"
    # … and `_OWNER_LEAVES.finditer(text, first, end + reach)`. The character before
    # the window keeps what it is, a word character or not, but starts no match.
    window = (f"(CASE WHEN regexp_matches(substr({before}, {first} + 1, 1), '\\w') THEN '{_WORD}' "
              f"ELSE '{_OTHER}' END || substr(text_, {first} + 1, {end} + {reach} - {first}))")
    around = (f"{_start('own_', 'j_')} <= {start} - {first} + 1 AND "
              f"{end} - {first} + 1 <= {_start('own_', 'j_')} + {_length('own_', 'j_')}")
    leaving = _let(window, "win_", _let(_matches("win_", leaves), "own_",
                                        _any(_count("own_"), "j_", around)))
    span = _fn("i_", f"struct_pack(s := {_start('hit_', 'i_')}, n := {_length('hit_', 'i_')})")
    mentions = functools.reduce(lambda a, b: f"list_concat({a}, {b})", (
        _let(_matches("text_", _exact(p)), "hit_", f"list_transform({_count('hit_')}, {span})")
        for p in special))
    warned = _any(mentions, "at_", f"NOT {denied} AND NOT {answered} AND NOT {leaving}")
    wanted = f"regexp_matches(left(text_, length(coalesce(title, ''))), {_quoted(_exact(buyer))})"
    hint = "|".join(f"(?:{_hint(p)})" for p in (buyer, *special))
    read = _let(_reencoded(text), "text_", f"NOT {wanted} AND NOT {warned}")
    return f"CASE WHEN regexp_matches({text}, {_quoted(hint)}) THEN {read} ELSE true END"
