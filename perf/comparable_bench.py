"""Cost of `web.data.comparable_sql()`: the three states of the store, on a SQLite file
attached to DuckDB as the site reads it.

    .venv/bin/python perf/comparable_bench.py            # this checkout
    PYTHONPATH=<other checkout> python perf/comparable_bench.py   # to compare
"""
from __future__ import annotations

import random
import sqlite3
import statistics
import tempfile
import time
from pathlib import Path

import duckdb

from arpent import scoring
from arpent.duckdb_ext import ExtensionUnavailable, load_extension
from arpent.web import data

ROWS, PASSES = 20_000, 15

_PHRASES = (
    "Bel appartement lumineux", "proche des commerces et des écoles", "cuisine équipée",
    "séjour de 30 m²", "deux chambres", "cave et parking", "DPE classe C", "aucun travaux à prévoir",
    "copropriété de 24 lots, charges 120 € par mois", "à visiter sans tarder", "exposé plein sud",
    "Honoraires à la charge du vendeur.", "Taxe foncière : 850 €", "libre de suite",
)
_SPECIAL = ("Viager occupé, bouquet et rente.", "Pas de viager.", "Vente en nue\u00a0propriété.",
            "Vente aux enchères publiques.", "Vente à terme.", "Viager : non.",
            "Occupé par le vendeur, libre à la vente.")


def ads(rows: int = ROWS):
    """Deterministic ads, about one in twenty with the words of a special sale."""
    rng = random.Random(0)
    for _ in range(rows):
        words = rng.choices(_PHRASES, k=rng.randint(8, 30))
        if rng.random() < 0.05:
            words.insert(rng.randrange(len(words)), rng.choice(_SPECIAL))
        yield "for_sale", rng.randint(50_000, 900_000), rng.randint(20, 150), "Appartement T3", ". ".join(words)


def attach(rows, sale_read) -> duckdb.DuckDBPyConnection:
    path = Path(tempfile.mkdtemp()) / "listings.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE listings (kind TEXT, price INTEGER, surface REAL, title TEXT, "
                   "description TEXT, sale_read TEXT)")
        db.executemany("INSERT INTO listings VALUES (?, ?, ?, ?, ?, ?)",
                       [(*r, sale_read(r)) for r in rows])
    con = duckdb.connect()
    try:
        load_extension(con, "sqlite")
    except ExtensionUnavailable:
        # Offline: the binary of the `dev` wheel, as tests/h3_shim.py loads it.
        import duckdb_extension_sqlite_scanner as wheel

        con.execute(f"LOAD '{next(Path(wheel.__file__).parent.rglob('sqlite_scanner.duckdb_extension'))}'")
    con.execute(f"ATTACH '{path}' AS lbc (TYPE sqlite, READ_ONLY)")
    return con


def main() -> None:
    data.has_listing_column = lambda name: True
    # What the site asks: the whole expression, or the stored marks alone when the
    # store has read every ad (`site_comparable_sql`, absent from older checkouts).
    site = getattr(data, "site_comparable_sql", data.comparable_sql)
    rows = list(ads())
    cases = {
        "all unread": (rows, lambda r: None),
        "all read": (rows, lambda r: scoring.sale_mark(r[3], r[4])),
        "no row": ([], lambda r: None),
    }
    print(f"duckdb {duckdb.__version__}, {ROWS} ads, median of {PASSES} passes (ms)")
    for name, (subset, mark) in cases.items():
        con = attach(subset, mark)
        data.query = lambda sql, params=(), con=con: con.execute(sql, list(params)).fetchall()
        for label, choose in (("comparable_sql", data.comparable_sql), ("as the site", site)):
            times = []
            for _ in range(PASSES):
                start = time.perf_counter()
                # The text is built at each call, as the site does it.
                comparable = choose()
                found = con.execute(f"SELECT count(*) FILTER (WHERE {comparable}) "
                                    "FROM lbc.listings").fetchone()
                times.append((time.perf_counter() - start) * 1000)
            print(f"{name:12} {label:16} {statistics.median(times):8.1f}   comparable: {found[0]}")


if __name__ == "__main__":
    main()
