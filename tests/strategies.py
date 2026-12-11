"""Hypothesis strategies shared by the parser properties."""
from __future__ import annotations

import copy
from collections.abc import Iterable, Mapping
from typing import Any

from hypothesis import strategies as st

# Where a node sits in a JSON document: object keys and array indexes, from the root.
Path = tuple[str | int, ...]

# Separators a French price may carry between thousands: space, no-break
# space, narrow no-break space (SeLoger's).
FRENCH_SEPARATORS = (" ", " ", " ")


def json_values(keys: list[str] | None = None, *, allow_nan: bool = True,
                max_leaves: int = 30) -> st.SearchStrategy:
    """Any JSON document Python's `json.loads` can return.

    `allow_nan`: `json.loads` accepts `NaN` and `Infinity`, so a payload read
    from a page may hold them. `keys`: object keys drawn from this list half of
    the time, so the documents reach the paths a parser looks for.
    """
    key = st.text(max_size=12)
    if keys:
        key = st.sampled_from(keys) | key
    scalars = (st.none() | st.booleans() | st.integers()
               | st.floats(allow_nan=allow_nan, allow_infinity=allow_nan) | st.text(max_size=20))
    return st.recursive(
        scalars,
        lambda children: st.lists(children, max_size=5) | st.dictionaries(key, children, max_size=5),
        max_leaves=max_leaves,
    )


def json_type(value: Any) -> str:
    """The JSON type of a value `json.loads` returns."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    return "array" if isinstance(value, list) else "object"


def node_paths(doc: Any) -> list[Path]:
    """The path of every node of `doc` below the root, parents before their children."""
    found: list[Path] = []

    def walk(node: Any, path: Path) -> None:
        items: Iterable[tuple[str | int, Any]] = (
            node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ())
        for key, child in items:
            found.append((*path, key))
            walk(child, (*path, key))

    walk(doc, ())
    return found


def at(doc: Any, path: Path) -> Any:
    for key in path:
        doc = doc[key]
    return doc


def replaced(doc: Any, path: Path, value: Any) -> Any:
    """A copy of `doc` with the node at `path` (the root for `()`) replaced by `value`."""
    if not path:
        return value
    doc = copy.deepcopy(doc)
    at(doc, path[:-1])[path[-1]] = value
    return doc


def removed(doc: Any, path: Path) -> Any:
    """A copy of `doc` without the node at `path`: the key is gone, or the item, the next ones
    moving up."""
    doc = copy.deepcopy(doc)
    del at(doc, path[:-1])[path[-1]]
    return doc


@st.composite
def changed_anywhere(draw, doc: Any, keys: list[str] | None = None, max_changes: int = 3) -> Any:
    """`doc` with 1 to `max_changes` of its nodes, the root included, each replaced by any JSON
    value (NaN and the infinities included) or removed.

    Started from a payload that holds every field a parser reads, it puts anything in any of
    them, at any depth: where a document drawn whole would hardly ever reach.
    """
    for _ in range(draw(st.integers(1, max_changes))):
        path = draw(st.sampled_from([(), *node_paths(doc)]))
        if path and draw(st.booleans()):
            doc = removed(doc, path)
        else:
            doc = replaced(doc, path, draw(json_values(keys)))
    return doc


def _matches(pattern: Path, path: Path) -> bool:
    """`pattern` names `path`: the same keys, "*" standing for any array index."""
    return len(pattern) == len(path) and all(
        p == k or (p == "*" and isinstance(k, int)) for p, k in zip(pattern, path, strict=True))


@st.composite
def a_wrong_type_somewhere(draw, doc: Any, *, skip: Iterable[Path] = (),
                           accept: Mapping[Path, set[str]] | None = None,
                           keys: list[str] | None = None) -> tuple[Path, Any]:
    """`(path, value)`: a node of `doc` and a value of a JSON type its parser does not read there.

    The type read is the one the node has in `doc`, or the types `accept` gives for a node read
    as more than one (a price as a number or as text). `skip` names the nodes a parser turns into
    text whatever they hold (an id through `str()`), and with them everything below them.
    In both, "*" stands for any array index.
    """
    skip = list(skip)
    accept = accept or {}
    paths = [p for p in node_paths(doc)
             if not any(_matches(s, p[:len(s)]) for s in skip)]
    path = draw(st.sampled_from(paths))
    read = next((types for pattern, types in accept.items() if _matches(pattern, path)),
                {json_type(at(doc, path))})
    return path, draw(json_values(keys).filter(lambda v: json_type(v) not in read))


@st.composite
def french_integers(draw, max_value: int = 10**12) -> tuple[int, str]:
    """`(n, n written the French way)`: thousands grouped by one separator."""
    n = draw(st.integers(0, max_value))
    sep = draw(st.sampled_from(FRENCH_SEPARATORS))
    return n, f"{n:,}".replace(",", sep)
