"""One name per commune: the rule of `arpent/commune_names.py`, for the builders.

Their image (docker/dvf/Dockerfile) has no `arpent` package, so the query is
written twice; tests/test_row_order.py checks the two give the same text.
Loaded by path, by build_h3.py and build_sections.py.
"""
from __future__ import annotations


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


def most_sales_code(codes: str) -> str:
    """The commune with the most sales in `codes`, a `histogram(code_commune)`:
    its keys come sorted, so the lowest code when two have as many.
    `mode(... ORDER BY ...)` says the same by sorting every sale: on a fifth of
    France the grid then spilled to disk until none was left."""
    return (f"map_keys({codes})[list_position(map_values({codes}), "
            f"list_max(map_values({codes})))]")
