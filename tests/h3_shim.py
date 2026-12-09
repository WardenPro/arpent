"""DuckDB extensions for a machine that cannot download any.

The map's SQL needs two DuckDB extensions, both fetched on first use over the
network: `h3` (community) for the grid and `sqlite` for the ATTACHed listings
cache. Behind an egress policy those hosts answer 403, `INSTALL` raises, and
every fixture that builds the grid errors out — silencing exactly the tests
that guard the SQL most worth guarding.

So when they cannot be installed, `duckdb.connect` is wrapped and the setup
statements are served locally instead:

* `h3`     → the function names the project calls, registered as UDFs backed by
             the `h3` Python package (the reference implementation the extension
             itself binds). Cell ids are the same 64-bit indexes either way, so
             a test that passes here passes against the extension.
* `sqlite` → the binary shipped by the `duckdb-extension-sqlite-scanner` wheel,
             loaded from its path.

With a reachable extension server nothing here activates, so these are test
dependencies rather than project ones — but they *are* declared in the `dev`
extra, because when they are missing this module's `importorskip` fires from an
autouse fixture and takes the entire suite with it rather than the map tests it
means to guard.

    pip install -e ".[dev]"       # h3, numpy, duckdb-extension-sqlite-scanner

numpy is in there for `duckdb.create_function`, which needs it to register the
UDFs below; nothing here imports it directly.

Wrapping `connect` rather than a seam in the callers is what makes this reach
`build_dvf._build_h3`, which loads `build_h3.py` by path and would ignore any
patched attribute.

Only the five h3 functions the project calls are provided; a sixth would fail
loudly rather than quietly return something plausible.
"""
from __future__ import annotations

import glob
import os
import re
from typing import Any, Optional

import duckdb

# `INSTALL <ext> [FROM community]` / `LOAD <ext>` and nothing else, so a typo in
# a real query is not swallowed as if it were extension bookkeeping.
_SETUP = re.compile(
    r"^\s*(?:install|load)\s+(\w+)(?:\s+from\s+community)?\s*;?\s*$", re.I
)

_UNIT_FROM_M = {"m": 1.0, "km": 0.001}

# The two ways duckdb says "that UDF is already on this connection": an
# in-memory connection raises the first, a re-`connect()` to a file the second.
_ALREADY_REGISTERED = (duckdb.NotImplementedException, duckdb.CatalogException)

_available: Optional[bool] = None


def _latlng_to_cell(lat: float, lng: float, res: int) -> int:
    import h3

    return h3.str_to_int(h3.latlng_to_cell(lat, lng, res))


def _cell_to_lat(cell: int) -> float:
    import h3

    return h3.cell_to_latlng(h3.int_to_str(cell))[0]


def _cell_to_lng(cell: int) -> float:
    import h3

    return h3.cell_to_latlng(h3.int_to_str(cell))[1]


def _cell_to_boundary_wkt(cell: int) -> str:
    """`POLYGON ((lng lat, …))`, ring closed — the extension's exact shape,
    which `data._polygon` parses by splitting rather than by geometry."""
    import h3

    ring = list(h3.cell_to_boundary(h3.int_to_str(cell)))
    pts = ", ".join(f"{lng} {lat}" for lat, lng in [*ring, ring[0]])
    return f"POLYGON (({pts}))"


def _edge_length_avg(res: int, unit: str) -> float:
    import h3

    return h3.average_hexagon_edge_length(res, unit="m") * _UNIT_FROM_M[unit]


_UDFS = (
    ("h3_latlng_to_cell", _latlng_to_cell,
     ["DOUBLE", "DOUBLE", "INTEGER"], "UBIGINT"),
    ("h3_cell_to_lat", _cell_to_lat, ["UBIGINT"], "DOUBLE"),
    ("h3_cell_to_lng", _cell_to_lng, ["UBIGINT"], "DOUBLE"),
    ("h3_cell_to_boundary_wkt", _cell_to_boundary_wkt, ["UBIGINT"], "VARCHAR"),
    ("h3_get_hexagon_edge_length_avg", _edge_length_avg,
     ["INTEGER", "VARCHAR"], "DOUBLE"),
)


def extensions_available() -> bool:
    """Can this machine install the real extensions? Probed once."""
    global _available
    if _available is None:
        import duckdb

        try:
            con = duckdb.connect()
            con.execute("INSTALL h3 FROM community")
            con.execute("LOAD h3")
            con.execute("INSTALL sqlite")
            con.execute("LOAD sqlite")
            con.close()
            _available = True
        except Exception:  # noqa: BLE001 — any failure means "use the substitutes"
            _available = False
    return _available


def _sqlite_extension_path() -> Optional[str]:
    """The sqlite_scanner binary shipped by its wheel, if it is installed."""
    try:
        import duckdb_extension_sqlite_scanner as pkg
    except ImportError:
        return None
    root = os.path.join(os.path.dirname(pkg.__file__), "extensions")
    found = glob.glob(
        os.path.join(root, "**", "sqlite_scanner.duckdb_extension"), recursive=True
    )
    return found[0] if found else None


class _Connection:
    """A DuckDB connection whose extension setup is served locally."""

    def __init__(self, con: Any):
        self._con = con
        for name, fn, args, ret in _UDFS:
            try:
                con.create_function(name, fn, args, ret)
            except _ALREADY_REGISTERED:
                # duckdb hands out one connection per database path, so a second
                # connect() to the same file arrives already equipped. Which of
                # the two it raises depends on the path, hence both.
                pass
        # Anything else — a duckdb build without the numpy `create_function`
        # needs, a UDF signature it rejects — used to be swallowed here by a
        # bare `except Exception` and resurfaced 200 lines away as `Scalar
        # Function with name h3_latlng_to_cell does not exist!` on 39 tests at
        # once. The real cause belongs at the point of failure.

    def execute(self, sql: str, *args: Any, **kwargs: Any) -> Any:
        setup = _SETUP.match(sql)
        if setup:
            name = setup.group(1).lower()
            if name == "h3":                 # served by the UDFs above
                return self._con
            if name == "sqlite" and sql.lower().lstrip().startswith("load"):
                path = _sqlite_extension_path()
                if path:
                    return self._con.execute(f"LOAD '{path}'")
            if name == "sqlite":             # INSTALL: the LOAD does the work
                return self._con
        return self._con.execute(sql, *args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._con, name)


def install(monkeypatch) -> bool:
    """Patch `duckdb.connect` unless the real extensions are reachable.

    Returns True when the substitutes are in place, for a test that wants to
    say so — nothing in the suite needs to care otherwise.
    """
    if extensions_available():
        return False
    import pytest

    pytest.importorskip(
        "h3",
        reason="no DuckDB h3 extension (offline) and no h3 Python package either",
    )
    import duckdb

    real_connect = duckdb.connect

    def connect(*args: Any, **kwargs: Any) -> _Connection:
        return _Connection(real_connect(*args, **kwargs))

    monkeypatch.setattr(duckdb, "connect", connect)
    return True
