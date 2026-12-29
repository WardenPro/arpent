"""One name per commune: the rule of `arpent/commune_names.py`, for the builders.

Their image (docker/dvf/Dockerfile) has no `arpent` package, so the query is
written twice; tests/test_row_order.py checks the two give the same text.
Loaded by path, by build_h3.py and build_sections.py.
"""
from __future__ import annotations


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
