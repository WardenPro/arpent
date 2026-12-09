"""Offline tests for the local-market query.

The SQL is exercised for real against an in-memory DuckDB holding a synthetic
`dvf` table — duckdb is already a dependency and needs no network, so the
multi-lot dedup, the sanity band and the k-nearest ranking are all covered
rather than mocked away.
"""
from __future__ import annotations

import duckdb
import pytest

from mcp_scraper import market as M

DVF_DDL = """
CREATE TABLE dvf (
    date_mutation DATE, year INTEGER, nature_mutation VARCHAR,
    valeur_fonciere DOUBLE, code_commune VARCHAR, nom_commune VARCHAR,
    adresse_nom_voie VARCHAR, adresse_numero VARCHAR,
    type_local VARCHAR, surface_reelle_bati DOUBLE,
    longitude DOUBLE, latitude DOUBLE, price_per_sqm DOUBLE
);
"""

# ~500 m in degrees around Nancy.
D500_LAT = 500 / M.M_PER_DEG_LAT


class _KeepOpen:
    """DuckDB connection proxy whose close() is a no-op.

    `local_markets_sync` closes what it opens, which would drop the in-memory
    database between the fixture's inserts and the assertions.
    """

    def __init__(self, con):
        self._con = con

    def execute(self, *a, **kw):
        return self._con.execute(*a, **kw)

    def close(self):
        pass


@pytest.fixture
def dvf(monkeypatch):
    """In-memory DVF table; `add` inserts one sale."""
    con = duckdb.connect(":memory:")
    con.execute(DVF_DDL)
    proxy = _KeepOpen(con)

    import mcp_scraper.opendata as od
    monkeypatch.setattr(od, "_open_duckdb", lambda: proxy)

    seq = {"n": 0}

    def add(*, lat, lng, ppsqm, surface=65.0, type_local="Appartement",
            price=None, date="2025-01-01", commune="54395",
            voie="Rue Test", numero=None):
        """Insert one sale.

        `numero` defaults to a fresh value per row, so every sale is its own
        mutation unless a test deliberately reuses (date, price, voie, numero)
        to build a multi-lot one.
        """
        seq["n"] += 1
        con.execute(
            "INSERT INTO dvf VALUES (?,2025,'Vente',?,?,'Nancy',?,?,?,?,?,?,?)",
            [date, price if price is not None else ppsqm * surface,
             commune, voie, str(seq["n"]) if numero is None else numero,
             type_local, surface, lng, lat, ppsqm],
        )

    proxy.add = add  # type: ignore[attr-defined]
    return proxy


def cand(key="a", lat=48.6921, lng=6.1844, surface=65.0):
    return M.Candidate(key=key, lat=lat, lng=lng, surface=surface)


# ------------------------------------------------------------------ geometry

def test_bbox_grows_with_radius():
    small, _ = M._bbox_degrees(48.69, 500)
    big, _ = M._bbox_degrees(48.69, 5000)
    assert big == pytest.approx(small * 10)


def test_longitude_box_is_wider_than_latitude_in_france():
    """A degree of longitude is shorter at 48°N, so the box must span more."""
    dlat, dlng = M._bbox_degrees(48.69, 1000)
    assert dlng > dlat


def test_bbox_does_not_explode_at_the_pole():
    _, dlng = M._bbox_degrees(90.0, 1000)
    assert dlng < 1e7


def test_values_clause_only_emits_numbers():
    sql = M._values_clause([cand(key="'; DROP TABLE dvf; --")])
    assert "DROP" not in sql
    assert sql.startswith("(0, 48.6921,")


# ------------------------------------------------------------- LocalMarket

def test_market_is_unusable_below_the_sale_floor():
    lm = M.LocalMarket(n=M.MIN_SALES - 1, median_ppsqm=2000,
                       p25_ppsqm=1, p75_ppsqm=3, radius_m=100)
    assert not lm.usable


def test_market_is_unusable_without_a_median():
    lm = M.LocalMarket(n=50, median_ppsqm=0, p25_ppsqm=0, p75_ppsqm=0, radius_m=1)
    assert not lm.usable


# ----------------------------------------------------------- query behaviour

def test_returns_the_local_median(dvf):
    for p in (1800, 1900, 2000, 2100, 2200, 2300, 2400, 2500, 2600, 2700):
        dvf.add(lat=48.6921, lng=6.1844, ppsqm=p)
    res = M.local_markets_sync([cand()], property_type="apartment")
    assert res["a"].n == 10
    assert res["a"].median_ppsqm == pytest.approx(2250)


def test_too_few_sales_yields_no_reference(dvf):
    for p in (2000, 2100, 2200):
        dvf.add(lat=48.6921, lng=6.1844, ppsqm=p)
    assert M.local_markets_sync([cand()], property_type="apartment") == {}


def test_distant_sales_are_excluded(dvf):
    """A sale 50 km away must not price a flat in Nancy."""
    for p in range(2000, 2100, 10):
        dvf.add(lat=48.6921, lng=6.1844, ppsqm=p)
    for p in range(9000, 9100, 10):
        dvf.add(lat=49.2000, lng=6.1844, ppsqm=p)
    res = M.local_markets_sync([cand()], property_type="apartment")
    assert res["a"].median_ppsqm < 3000
    assert res["a"].radius_m < 3000


def test_nearest_sales_win_when_k_is_reached(dvf):
    """k-nearest, not "everything in the box": the close cluster decides."""
    for _ in range(12):
        dvf.add(lat=48.6921, lng=6.1844, ppsqm=2000)
    for _ in range(200):
        dvf.add(lat=48.6921 + 20 * D500_LAT, lng=6.1844, ppsqm=8000)
    res = M.local_markets_sync([cand()], property_type="apartment", k=12)
    assert res["a"].median_ppsqm == pytest.approx(2000)


def test_multilot_sale_is_dropped(dvf):
    """THE DVF pitfall: a building sold as one mutation repeats the total
    price on every lot, inflating €/m² by the number of lots. ~29% of the
    usable rows in the real file look like this."""
    for _ in range(10):
        dvf.add(lat=48.6921, lng=6.1844, ppsqm=2000)
    # One mutation, 12 lots: identical date, total price and address.
    for _ in range(12):
        dvf.add(lat=48.6921, lng=6.1844, ppsqm=24_000, price=1_560_000,
                date="2025-06-01", voie="Rue Immeuble", numero="7")
    res = M.local_markets_sync([cand()], property_type="apartment")
    assert res["a"].n == 10, "multi-lot rows leaked into the cohort"
    assert res["a"].median_ppsqm == pytest.approx(2000)


def test_same_price_same_day_at_different_addresses_is_not_a_multilot(dvf):
    """Two unrelated flats can sell for the same round price on the same day.
    Without the address in the mutation key both would be discarded."""
    for i in range(10):
        dvf.add(lat=48.6921, lng=6.1844, ppsqm=2000, price=150_000,
                date="2025-04-01", voie=f"Rue {i}", numero="1")
    res = M.local_markets_sync([cand()], property_type="apartment")
    assert res["a"].n == 10


def test_absurd_price_per_sqm_is_filtered(dvf):
    for _ in range(10):
        dvf.add(lat=48.6921, lng=6.1844, ppsqm=2000)
    for p in (31_590_909.0, 693_769.0, 12.0):
        dvf.add(lat=48.6921, lng=6.1844, ppsqm=p)
    res = M.local_markets_sync([cand()], property_type="apartment")
    assert res["a"].n == 10
    assert res["a"].median_ppsqm == pytest.approx(2000)


def test_property_type_is_respected(dvf):
    for p in range(2000, 2100, 10):
        dvf.add(lat=48.6921, lng=6.1844, ppsqm=p, type_local="Appartement")
    for p in range(5000, 5100, 10):
        dvf.add(lat=48.6921, lng=6.1844, ppsqm=p, type_local="Maison")
    flats = M.local_markets_sync([cand()], property_type="apartment")
    houses = M.local_markets_sync([cand()], property_type="house")
    assert flats["a"].median_ppsqm < 3000
    assert houses["a"].median_ppsqm > 4000


def test_surface_band_excludes_incomparable_sales(dvf):
    for p in range(2000, 2100, 10):
        dvf.add(lat=48.6921, lng=6.1844, ppsqm=p, surface=65)
    for p in range(9000, 9100, 10):
        dvf.add(lat=48.6921, lng=6.1844, ppsqm=p, surface=300)
    res = M.local_markets_sync([cand(surface=65)], property_type="apartment")
    assert res["a"].n == 10


def test_batch_prices_each_candidate_against_its_own_neighbourhood(dvf):
    """The whole point of the module: one query, per-candidate medians.

    Each cluster is given more than `k` sales so the k-nearest ranking
    saturates locally — which is what happens in a real city, where 60
    comparable sales are found within ~300 m.
    """
    for i in range(70):
        dvf.add(lat=48.6690, lng=6.1900, ppsqm=1500 + i)      # cheap area
    for i in range(70):
        dvf.add(lat=48.6937, lng=6.1834, ppsqm=3300 + i)      # expensive area
    res = M.local_markets_sync(
        [cand(key="cheap", lat=48.6690, lng=6.1900),
         cand(key="rich", lat=48.6937, lng=6.1834)],
        property_type="apartment", k=60,
    )
    assert res["cheap"].median_ppsqm < 1700
    assert res["rich"].median_ppsqm > 3200


def test_sparse_area_widens_the_radius_instead_of_giving_up(dvf):
    """Rural communes have few sales; the k-nearest rank must reach further
    rather than return nothing."""
    # Spread over ~2.2 km — sparse, but inside DEFAULT_MAX_RADIUS_M.
    for i in range(12):
        dvf.add(lat=48.6921 + i * 0.4 * D500_LAT, lng=6.1844, ppsqm=1300 + i * 10)
    res = M.local_markets_sync([cand()], property_type="apartment")
    assert res["a"].n == 12
    assert res["a"].radius_m > 1000


def test_sales_beyond_the_max_radius_are_not_used(dvf):
    """The counterpart: reaching further has a hard stop, or a Nancy flat
    ends up priced against Metz."""
    for i in range(12):
        dvf.add(lat=48.6921 + i * 20 * D500_LAT, lng=6.1844, ppsqm=1300)
    assert M.local_markets_sync([cand()], property_type="apartment") == {}


def test_candidates_without_coordinates_are_skipped(dvf):
    for p in range(2000, 2100, 10):
        dvf.add(lat=48.6921, lng=6.1844, ppsqm=p)
    res = M.local_markets_sync(
        [M.Candidate(key="nogeo", lat=0.0, lng=0.0, surface=65.0), cand(key="ok")],
        property_type="apartment",
    )
    assert "nogeo" not in res and "ok" in res


def test_no_candidates_short_circuits():
    assert M.local_markets_sync([]) == {}


def test_sample_is_returned_for_downstream_mad(dvf):
    for p in range(2000, 2100, 10):
        dvf.add(lat=48.6921, lng=6.1844, ppsqm=p)
    lm = M.local_markets_sync([cand()], property_type="apartment")["a"]
    assert len(lm.sample) == lm.n
    assert all(isinstance(x, float) for x in lm.sample)


async def test_a_broken_dvf_file_is_not_fatal(monkeypatch):
    """No local DVF, unreadable file, schema drift: the detector must still
    run off the commune cohort."""
    def boom():
        raise RuntimeError("DVF DuckDB file not found")

    monkeypatch.setattr("mcp_scraper.opendata._open_duckdb", boom)
    assert await M.local_markets([cand()], property_type="apartment") == {}
