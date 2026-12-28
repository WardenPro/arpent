"""A small DVF world for the ClickHouse tests, and the server to load it into.

The sales are chosen for what separates two SQL engines, not for realism:
cells with as many sales as their neighbours (the order of ties), cells with
houses only (a NULL median for flats), medians that are whole numbers (JSON
writes 2000.0 as `2000`), sales with no price or no commune (NULL in a
text column, NULL in a number), names with accents.

A test that needs a real ClickHouse takes the `clickhouse_server` fixture:
skipped unless `ARPENT_TEST_CLICKHOUSE_URL` names a throwaway server (as
`ARPENT_TEST_POSTGRES_URL` does for Postgres), it works in a database of its
own, dropped afterwards.

    docker run --rm -d --name arpent-ch -p 127.0.0.1:8123:8123 \\
        -e CLICKHOUSE_USER=arpent -e CLICKHOUSE_PASSWORD=arpent -e CLICKHOUSE_DB=arpent_test \\
        clickhouse/clickhouse-server:25.8
    ARPENT_TEST_CLICKHOUSE_URL=http://arpent:arpent@127.0.0.1:8123/arpent_test \\
        .venv/bin/python -m pytest tests/test_clickhouse_cells.py tests/test_clickhouse_load.py
"""
from __future__ import annotations

import importlib.util
import os
import sqlite3
import sys
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import duckdb
import pytest

from arpent import clickhouse, duck, opendata, store
from arpent.clickhouse import client as ch

from .conftest import require_h3

SERVER_URL = os.getenv("ARPENT_TEST_CLICKHOUSE_URL")
needs_server = pytest.mark.skipif(not SERVER_URL, reason="no ARPENT_TEST_CLICKHOUSE_URL")


def _build_h3():
    if "build_h3" not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            "build_h3", Path(__file__).resolve().parent.parent / "docker" / "dvf" / "build_h3.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules["build_h3"] = module
        spec.loader.exec_module(module)
    return sys.modules["build_h3"]


DVF_DDL = """
CREATE TABLE dvf (
    date_mutation DATE, year INTEGER, nature_mutation VARCHAR,
    valeur_fonciere DOUBLE, code_commune VARCHAR, nom_commune VARCHAR,
    adresse_nom_voie VARCHAR, adresse_numero VARCHAR,
    type_local VARCHAR, surface_reelle_bati DOUBLE, surface_terrain DOUBLE,
    longitude DOUBLE, latitude DOUBLE, price_per_sqm DOUBLE
)
"""

NANCY = (48.690, 6.180)
MEGEVE = (45.857, 6.617)


def sales() -> list[tuple]:
    rows: list[tuple] = []

    def sale(lat, lng, ppsqm, surface, *, kind="Appartement", year=2024, price="auto",
             code="54395", town="Nancy"):
        value = ppsqm * surface if price == "auto" else price
        rows.append((f"{year}-06-01", year, "Vente", value, code, town, "RUE TEST",
                     str(len(rows) + 1), kind, surface, None, lng, lat, ppsqm))

    # Nancy: a 30 x 30 block of flats, one sale every ~100 m. At resolution 10
    # most cells hold one sale or two: ties in `n` by the hundred. Whole-number
    # €/m² on purpose.
    for i in range(30):
        for j in range(30):
            sale(NANCY[0] + i * 0.0009, NANCY[1] + j * 0.0012, 2000.0 + (i - 15) * 20.0, 60.0 + j)
    # The same streets again, at prices that are not round and in other years.
    for i in range(0, 14, 2):
        for j in range(0, 14, 3):
            sale(NANCY[0] + i * 0.0009 + 0.0001, NANCY[1] + j * 0.0012, 1876.543219 + i * 3.7,
                 41.5 + j, year=2021 + (i + j) % 3)
    # Megève: houses only, so the flats' median of every cell is NULL.
    for i in range(9):
        for j in range(5):
            sale(MEGEVE[0] + i * 0.0011, MEGEVE[1] + j * 0.0016, 9000.0 + i * 137.25, 110.0 + j * 9,
                 kind="Maison", code="74173", town="Megève")
    # Sales recorded without a price: the cell's median price is NULL.
    for j in range(4):
        sale(MEGEVE[0] + 0.05, MEGEVE[1] + j * 0.0002, 5000.0, 80.0, kind="Maison", price=None,
             code="74173", town="Megève")
    # Sales with no commune at all, far from the others.
    for j in range(3):
        sale(47.0 + j * 0.02, 2.0, 1500.5, 70.0, code=None, town=None)
    # One lone house: a cell of one sale at every resolution.
    sale(44.0, 1.0, 1234.56789, 95.0, kind="Maison", code="46042", town="Cahors")
    return rows


def make_dvf(path: Path, rows: list[tuple] | None = None) -> Path:
    """`dvf.duckdb` with the sales and the grid the real builder makes of them."""
    require_h3()
    con = duckdb.connect(str(path))
    con.execute(DVF_DDL)
    con.executemany(f"INSERT INTO dvf VALUES ({','.join('?' * 14)})", sales() if rows is None else rows)
    con.close()
    assert _build_h3().build(path) == 0
    return path


def point_duck_at(monkeypatch, dvf: Path, listings: Path) -> None:
    """The read model of `arpent.duck` on `dvf`, with an empty listings file."""
    if not listings.exists():
        conn = sqlite3.connect(listings)
        conn.executescript(store._SCHEMA)
        conn.close()
    monkeypatch.setattr(duck, "DVF_DB_PATH", str(dvf))
    monkeypatch.setattr(duck, "LISTINGS_DB", listings)
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(dvf))
    duck.close()


@pytest.fixture
def clickhouse_server(monkeypatch):
    """A real ClickHouse database of this test's own, selected as the site's:
    `ARPENT_CLICKHOUSE_URL` points at it for the time of the test."""
    if not SERVER_URL:
        pytest.skip("no ARPENT_TEST_CLICKHOUSE_URL")
    parts = urlsplit(SERVER_URL)
    database = f"arpent_test_{uuid.uuid4().hex[:12]}"
    admin = ch.Client(ch.target(SERVER_URL))
    admin.command(f"CREATE DATABASE {database}")
    monkeypatch.setenv(ch.URL_ENV, parts._replace(path=f"/{database}").geturl())
    monkeypatch.delenv(ch.PASSWORD_ENV, raising=False)
    clickhouse.reset()
    try:
        yield clickhouse.connect()
    finally:
        clickhouse.reset()
        admin.command(f"DROP DATABASE IF EXISTS {database} SYNC")
        admin.close()
