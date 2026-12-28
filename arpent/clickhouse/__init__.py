"""ClickHouse as an optional engine of the read model (docs/PLAN-CLICKHOUSE.md).

DuckDB stays the default and the reference: `arpent.duck` over `dvf.duckdb`
and the listings SQLite. With `ARPENT_CLICKHOUSE_URL` set, the queries that
were ported one by one are read from ClickHouse instead, each behind
`read(name, ported, fallback)`; the others do not know it exists.

    client.py   where it is, the HTTP calls, the fallback to DuckDB
    tables.py   the tables it holds and how each is exported from DuckDB
    load.py     `python -m arpent.clickhouse.load`: export, load, swap
    cells.py    the sales cells of the map (`arpent.web.data.cells`)

No general SQL translation layer: a ported query is written twice, once per
dialect, and an equivalence test holds the two together.
"""
from __future__ import annotations

from .client import (
    PASSWORD_ENV,
    URL_ENV,
    ClickHouseError,
    Client,
    Misconfigured,
    Target,
    Unreachable,
    connect,
    enabled,
    read,
    reset,
    target,
)

__all__ = [
    "PASSWORD_ENV", "URL_ENV", "ClickHouseError", "Client", "Misconfigured", "Target",
    "Unreachable", "connect", "enabled", "read", "reset", "target",
]
