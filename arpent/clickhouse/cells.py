"""The sales cells of the map, read from ClickHouse (`arpent.web.data.cells`).

The DuckDB version is in `arpent/web/data.py`; `tests/test_clickhouse_cells.py`
asks both the same boxes and wants the same rows, values and order.
"""
from __future__ import annotations

from typing import Any

from .client import Client

# Same columns, same names as `data._CELL_COLUMNS`. Differences from the
# DuckDB text, each one deliberate:
#   - the cell id leaves as a string through toString, and the tie-break names
#     the column (`dvf_h3.cell`): a bare `cell` in ORDER BY would be the alias,
#     sorted as text;
#   - `wkt` is a stored column (see tables.py), not a function call;
#   - `res` is bound as Int64, not as the column's UInt8: ClickHouse reads 300
#     into a UInt8 parameter as 44, and would answer with the cells of another
#     resolution where DuckDB finds none.
SALES_CELLS = """
SELECT toString(cell) AS cell, wkt, lat, lng, n, median_ppsqm, p25_ppsqm, p75_ppsqm,
       median_price, median_surface, n_maison, n_appart, median_ppsqm_maison,
       median_ppsqm_appart, last_year, commune, code_commune
FROM dvf_h3
WHERE res = {res:Int64}
  AND lat BETWEEN {south:Float64} AND {north:Float64}
  AND lng BETWEEN {west:Float64} AND {east:Float64}
ORDER BY n DESC, dvf_h3.cell ASC
LIMIT {limit:UInt32}
"""


def sales_cells(client: Client, bbox: tuple[float, float, float, float], res: int,
                limit: int) -> list[dict[str, Any]]:
    """The `limit` cells of resolution `res` with the most sales inside `bbox`."""
    west, south, east, north = bbox
    return client.query(SALES_CELLS, {
        "res": int(res), "south": float(south), "north": float(north),
        "west": float(west), "east": float(east), "limit": int(limit),
    })
