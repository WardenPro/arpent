"""One name per commune, whatever order the rows are read in.

DVF writes some communes two ways (accents, hyphens, a commune renamed or
merged: 343 INSEE codes), and `any_value` kept whichever row came first, so
the name shown changed with the order of the file. Every read picks it here.

The name of a code is the spelling on most of its sales, all of them and not
only those a query keeps; then the one of the latest sale; then the first in
alphabetical order. The builders run the same query to write it into the grid
and the sections (docker/dvf/build_names.py, a copy a test compares: their
image has no `arpent` package).

The grid holds that name once built this way; its reads pick among the cells
with `GRID_NAME`. Other labels (the town of the ads, a car's brand, a section)
are picked with `usual`.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Optional

import duckdb

from .duck import query


def reference_names_sql(where: str = "TRUE", *, source: str = "dvf",
                        sales: str = "count(*)", day: str = "date_mutation") -> str:
    """The query `(code_commune, nom_commune)` of the communes of `dvf` among
    the rows `where` keeps. `where` chooses codes, never sales: the name is
    counted on every sale of a code. A caller that has already grouped the
    sales names that relation in `source`, with its count of them in `sales`
    and its latest day in `day`."""
    return f"""SELECT code_commune, nom_commune FROM (
    SELECT code_commune, nom_commune, {sales} AS n, max({day}) AS latest
    FROM {source}
    WHERE code_commune IS NOT NULL AND nom_commune IS NOT NULL AND ({where})
    GROUP BY code_commune, nom_commune
)
QUALIFY row_number() OVER (PARTITION BY code_commune
                           ORDER BY n DESC, latest DESC NULLS LAST, nom_commune) = 1"""  # nosec B608


def reference_names(codes: Iterable[str], *,
                    read: Optional[Callable[..., list[dict]]] = None) -> dict[str, str]:
    """The name of each of `codes` that DVF names, read with `read` (`duck.query`).

    build_dvf.py writes them in `dvf_communes` when it orders the sales: counting
    the spellings of twenty arrondissements at each read took longer than the
    read itself. A file not rewritten since counts them here, to the same names."""
    wanted = tuple(codes)
    if not wanted:
        return {}
    run = read or query
    among = f"code_commune IN ({', '.join('?' * len(wanted))})"
    try:
        rows = run(f"SELECT code_commune, nom_commune FROM dvf_communes WHERE {among}",  # nosec B608
                   wanted)
    except duckdb.CatalogException:
        rows = run(reference_names_sql(among), wanted)
    return {r["code_commune"]: r["nom_commune"] for r in rows}


# SQL aggregate over cells of `dvf_h3`: the name of the one with the most sales,
# of the highest id when several have as many. On a grid built with the rule
# above every cell of a code says the same; on an older one the answer no longer
# depends on the order of the rows. Not `usual`: sorting the names of a whole map
# view took twice the time of the read, this costs about what `any_value` did.
GRID_NAME = "arg_max(commune, n::HUGEINT * 18446744073709551616 + cell)"


def usual(column: str) -> str:
    """SQL aggregate: the most frequent value of `column` in the group, the
    first in alphabetical order when several are; NULLs are not values."""
    return f"mode({column} ORDER BY {column})"
