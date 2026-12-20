"""Defensive parsing of the JSON embedded in marketplace pages."""
from __future__ import annotations

import json
import math
import re
from collections.abc import Iterator
from typing import Any, Optional

_NEXT_DATA_RE = re.compile(
    r'<script id="__NEXT_DATA__" type="application/json">(.+?)</script>',
    re.DOTALL,
)

# What `json.loads` raises on a page it cannot decode: JSONDecodeError (a
# ValueError), ValueError past 4 300 digits in a number, RecursionError for
# arrays or objects nested too deep.
_JSON_ERRORS = (ValueError, RecursionError)


def _extract_next_data(html: str) -> Any:
    m = _NEXT_DATA_RE.search(html)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except _JSON_ERRORS:
        return None


def _walk(obj: Any) -> Iterator[dict | list]:
    """Every dict and list inside `obj`, `obj` included, depth first.

    Iterative: a payload nested deeper than the recursion limit must not raise.
    """
    stack = [obj]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            yield node
            stack.extend(reversed(node.values()))
        elif isinstance(node, list):
            yield node
            stack.extend(reversed(node))


def _text(value: Any) -> Optional[str]:
    return value if isinstance(value, str) else None


def _coordinate(value: Any) -> Optional[float]:
    """A finite number, else None: text, a bool, NaN, an int past float range."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None
