"""Hypothesis strategies shared by the parser properties."""
from __future__ import annotations

from hypothesis import strategies as st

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


@st.composite
def french_integers(draw, max_value: int = 10**12) -> tuple[int, str]:
    """`(n, n written the French way)`: thousands grouped by one separator."""
    n = draw(st.integers(0, max_value))
    sep = draw(st.sampled_from(FRENCH_SEPARATORS))
    return n, f"{n:,}".replace(",", sep)
