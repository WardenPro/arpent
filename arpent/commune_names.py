"""One name per commune, whatever order the rows are read in.

DVF writes some communes two ways (accents, hyphens, a commune renamed or
merged: 343 INSEE codes), and `any_value` kept whichever row came first, so
the name shown changed with the order of the file. Every read picks it here.

The name of a code is the spelling on most of its sales, all of them and not
only those a query keeps; then the one of the latest sale; then the first in
alphabetical order. The builders run the same query to write it into the grid
and the sections (docker/dvf/build_names.py, a copy a test compares: their
image has no `arpent` package).

Labels that are not a DVF sales name (the cells of the grid, the town of the
ads, a car's brand) are picked with `usual`.
"""
from __future__ import annotations

from collections.abc import Iterable

from .duck import query


def reference_names_sql(where: str = "TRUE") -> str:
    """The query `(code_commune, nom_commune)` of the communes of `dvf` among
    the rows `where` keeps. `where` chooses codes, never sales: the name is
    counted on every sale of a code."""
    return f"""SELECT code_commune, nom_commune FROM (
    SELECT code_commune, nom_commune, count(*) AS n, max(date_mutation) AS latest
    FROM dvf
    WHERE code_commune IS NOT NULL AND nom_commune IS NOT NULL AND ({where})
    GROUP BY code_commune, nom_commune
)
QUALIFY row_number() OVER (PARTITION BY code_commune
                           ORDER BY n DESC, latest DESC NULLS LAST, nom_commune) = 1"""  # nosec B608


def reference_names(codes: Iterable[str]) -> dict[str, str]:
    """The name of each of `codes` that DVF names."""
    wanted = tuple(codes)
    if not wanted:
        return {}
    marks = ", ".join("?" * len(wanted))
    return {r["code_commune"]: r["nom_commune"]
            for r in query(reference_names_sql(f"code_commune IN ({marks})"), wanted)}


def usual(column: str) -> str:
    """SQL aggregate: the most frequent value of `column` in the group, the
    first in alphabetical order when several are; NULLs are not values."""
    return f"mode({column} ORDER BY {column})"
