"""« Tendance du quartier » — the yearly medians behind a listing's page.

The SQL runs for real against an in-memory DuckDB holding a synthetic `dvf`
table (as tests/test_market.py does): no extension, no network. The page's
wiring (`web.data.listing`) is read through the map tests' world, which needs
the H3 grid and skips where it cannot be built.
"""
from __future__ import annotations

import duckdb
import pytest

from arpent import market as M
from arpent.web import data

from .test_web import LAT as WORLD_LAT, LNG as WORLD_LNG, world  # noqa: F401 — fixture re-export

DVF_DDL = """
CREATE TABLE dvf (
    date_mutation DATE, year INTEGER, nature_mutation VARCHAR,
    valeur_fonciere DOUBLE, code_commune VARCHAR, nom_commune VARCHAR,
    adresse_nom_voie VARCHAR, adresse_numero VARCHAR,
    type_local VARCHAR, surface_reelle_bati DOUBLE, surface_terrain DOUBLE,
    longitude DOUBLE, latitude DOUBLE, price_per_sqm DOUBLE
);
"""

LAT, LNG = 48.6921, 6.1844
# One metre north, in degrees.
M_LAT = 1 / M.M_PER_DEG_LAT


class _KeepOpen:
    """The functions under test close what they open; the in-memory base must
    outlive them."""

    def __init__(self, con):
        self._con = con
        self.closed = 0

    def execute(self, *a, **kw):
        return self._con.execute(*a, **kw)

    def close(self):
        self.closed += 1


@pytest.fixture
def dvf(monkeypatch):
    con = duckdb.connect(":memory:")
    con.execute(DVF_DDL)
    proxy = _KeepOpen(con)

    import arpent.opendata as od
    monkeypatch.setattr(od, "_open_duckdb", lambda: proxy)
    seq = {"n": 0}

    def add(year, value, *, n=1, north_m=0.0, surface=65.0, type_local="Appartement",
            nature="Vente", terrain=None, numero=None, price=None, lng=LNG):
        """`n` sales of one year, each its own mutation unless `numero` is given.

        `value` is the €/m² of a dwelling; with `terrain`, the row is a bare plot
        priced `value` per m² of it; a `Dépendance` is priced `value` whole.
        """
        for _ in range(n):
            seq["n"] += 1
            if terrain is not None:
                row = (value * terrain, None, None, terrain, None)
            elif type_local == "Dépendance":
                row = (value, type_local, None, None, None)
            else:
                row = (value * surface if price is None else price, type_local, surface,
                       None, value)
            total, kind, bati, land, ppsqm = row
            con.execute(
                "INSERT INTO dvf VALUES (?,?,?,?,'54395','Nancy','RUE TEST',?,?,?,?,?,?,?)",
                [f"{year or 2000}-06-01", year, nature, total,
                 str(seq["n"]) if numero is None else numero,
                 kind, bati, land, lng, LAT + north_m * M_LAT, ppsqm],
            )

    proxy.add = add  # type: ignore[attr-defined]
    return proxy


def rows(found, radius):
    return {r["year"]: (r["n"], r["median"]) for r in found if r["radius"] == radius}


# ------------------------------------------------------------ yearly_prices

def test_a_year_is_counted_and_summed_up_in_every_disc_that_holds_it(dvf):
    dvf.add(2022, 2000.0, n=2)
    dvf.add(2022, 2600.0)
    dvf.add(2023, 3000.0, north_m=1500)          # outside the 1 km disc only
    dvf.add(2023, 4000.0, north_m=2500)          # inside the 3 km disc only
    found = M.yearly_prices(LAT, LNG, property_type="apartment")
    assert rows(found, 1000.0) == {2022: (3, 2000.0)}
    assert rows(found, 2000.0) == {2022: (3, 2000.0), 2023: (1, 3000.0)}
    assert rows(found, 3000.0) == {2022: (3, 2000.0), 2023: (2, 3500.0)}
    assert [(r["radius"], r["year"]) for r in found] == sorted(
        (r["radius"], r["year"]) for r in found)
    assert dvf.closed == 1


def test_distance_is_measured_both_ways_and_stops_at_the_widest_disc(dvf):
    # 0.02° of longitude is ~1 470 m at this latitude: past the first disc.
    dvf.add(2022, 2000.0, lng=LNG + 0.02)
    dvf.add(2022, 2000.0, lng=LNG - 0.02)
    # Inside the 3 km box on both axes, 3.5 km away on the diagonal.
    dvf.add(2022, 9000.0, north_m=2500, lng=LNG + 0.0334)
    dvf.add(2022, 9000.0, north_m=3100)
    found = M.yearly_prices(LAT, LNG, property_type="apartment")
    assert rows(found, 1000.0) == {}
    assert rows(found, 2000.0) == rows(found, 3000.0) == {2022: (2, 2000.0)}


def test_the_discs_asked_for_are_the_ones_measured(dvf):
    dvf.add(2022, 2000.0, north_m=400)
    found = M.yearly_prices(LAT, LNG, property_type="apartment", radii=(300.0, 500.0))
    assert [(r["radius"], r["n"]) for r in found] == [(500.0, 1)]


def test_only_the_listing_s_kind_of_dwelling_counts(dvf):
    dvf.add(2022, 2000.0, n=2)
    dvf.add(2022, 5000.0, type_local="Maison")
    assert rows(M.yearly_prices(LAT, LNG, property_type="apartment"), 1000.0) == {2022: (2, 2000.0)}
    assert rows(M.yearly_prices(LAT, LNG, property_type="house"), 1000.0) == {2022: (1, 5000.0)}
    # No DVF type for « other »: every dwelling, as the verdict does.
    assert rows(M.yearly_prices(LAT, LNG, property_type="other"), 1000.0) == {2022: (3, 2000.0)}
    assert rows(M.yearly_prices(LAT, LNG), 1000.0) == {2022: (3, 2000.0)}


def test_what_the_verdict_refuses_is_refused_here(dvf):
    dvf.add(2022, 2000.0)
    # A building sold in lots: the whole price on each lot.
    dvf.add(2022, 9000.0, numero="lot", price=585_000.0)
    dvf.add(2022, 9000.0, numero="lot", price=585_000.0)
    dvf.add(2022, 50_000.0)                      # past the €/m² sanity band
    dvf.add(None, 2100.0)                        # a sale without a year
    assert rows(M.yearly_prices(LAT, LNG, property_type="apartment"), 1000.0) == {2022: (1, 2000.0)}


def test_bounds_keep_the_sales_of_a_comparable_size(dvf):
    dvf.add(2022, 2000.0, surface=60.0)
    dvf.add(2022, 2400.0, surface=91.0)
    dvf.add(2022, 9000.0, surface=20.0)
    dvf.add(2022, 9000.0, surface=92.0)
    found = M.yearly_prices(LAT, LNG, property_type="apartment", bounds=(60.0, 91.0))
    assert rows(found, 1000.0) == {2022: (2, 2200.0)}


def test_a_plot_is_read_per_m2_of_terrain_with_its_building_plots_apart(dvf):
    dvf.add(2022, 120.0, terrain=600.0, nature="Vente terrain à bâtir", n=2)
    dvf.add(2022, 4.0, terrain=600.0, n=3)
    dvf.add(2022, 2000.0)                        # a flat is no plot
    dvf.add(2023, 4.0, terrain=5000.0)           # outside the bounds
    found = M.yearly_prices(LAT, LNG, property_type="land", bounds=(400.0, 900.0))
    assert found == [
        {"radius": radius, "year": 2022, "n": 5, "median": 4.0, "n_f": 2, "median_f": 120.0}
        for radius in (1000.0, 2000.0, 3000.0)
    ]


def test_a_parking_is_read_whole(dvf):
    dvf.add(2022, 14_000.0, type_local="Dépendance", n=2)
    dvf.add(2022, 20_000.0, type_local="Dépendance")
    dvf.add(2022, 2000.0)
    found = M.yearly_prices(LAT, LNG, property_type="parking")
    assert rows(found, 1000.0) == {2022: (3, 14_000.0)}
    assert found[0]["n_f"] == 0 and found[0]["median_f"] is None


# ------------------------------------------------------------- _year_series

def test_series_runs_year_by_year_and_a_thin_year_loses_its_median():
    by_year = {2021: (8, 2000.126), 2024: (7, 2500.0), 2023: (9, None)}
    assert M._year_series(by_year, 8) == [
        {"year": 2021, "n": 8, "median": 2000.13},
        {"year": 2022, "n": 0, "median": None},
        {"year": 2023, "n": 9, "median": None},
        {"year": 2024, "n": 7, "median": None},
    ]
    assert M._year_series({2020: (1, 0.0)}, 1) == [{"year": 2020, "n": 1, "median": 0.0}]
    assert M._year_series({}, 8) == []


# -------------------------------------------------------------- price_trend

def test_trend_of_the_neighbourhood(dvf):
    dvf.add(2020, 2000.0, n=8)
    dvf.add(2021, 2100.0, n=7)                   # one short of a median
    dvf.add(2023, 2200.0, n=9)
    dvf.add(2024, 2250.0, n=8)
    dvf.add(2025, 9000.0, n=2)
    assert M.price_trend(LAT, LNG, property_type="apartment", surface=65.0) == {
        "basis": "built", "unit": "€/m²", "scope": None,
        "radius_m": 1000, "min_sales": 8, "surface_band": [39.0, 91.0],
        "years": [
            {"year": 2020, "n": 8, "median": 2000.0},
            {"year": 2021, "n": 7, "median": None},
            {"year": 2022, "n": 0, "median": None},
            {"year": 2023, "n": 9, "median": 2200.0},
            {"year": 2024, "n": 8, "median": 2250.0},
            {"year": 2025, "n": 2, "median": None},
        ],
        "from_year": 2020, "to_year": 2024, "change_pct": 12.5,
    }


def test_trend_falls_and_rounds_to_a_decimal(dvf):
    for year, value in ((2021, 3000.0), (2022, 2900.0), (2023, 2800.0)):
        dvf.add(year, value, n=8)
    found = M.price_trend(LAT, LNG, property_type="apartment")
    assert (found["from_year"], found["to_year"], found["change_pct"]) == (2021, 2023, -6.7)
    assert found["surface_band"] is None


def test_two_years_are_not_a_trend(dvf):
    dvf.add(2022, 2000.0, n=8)
    dvf.add(2023, 2100.0, n=8)
    dvf.add(2024, 2200.0, n=7)
    assert M.price_trend(LAT, LNG, property_type="apartment") is None
    dvf.add(2024, 2200.0)
    assert M.price_trend(LAT, LNG, property_type="apartment")["to_year"] == 2024


def test_the_disc_widens_only_as_far_as_it_must(dvf):
    for year in (2021, 2022, 2023):
        dvf.add(year, 2000.0, n=4)
        dvf.add(year, 2000.0, n=4, north_m=1500)
        dvf.add(year, 9000.0, n=20, north_m=2500)
    found = M.price_trend(LAT, LNG, property_type="apartment")
    assert found["radius_m"] == 2000
    assert [y["n"] for y in found["years"]] == [8, 8, 8]
    assert found["change_pct"] == 0.0


def test_the_band_follows_the_listing_and_can_empty_the_trend(dvf):
    for year in (2021, 2022, 2023):
        dvf.add(year, 2000.0, n=8, surface=65.0)
    assert M.price_trend(LAT, LNG, property_type="apartment", surface=200.0) is None
    assert M.price_trend(LAT, LNG, property_type="apartment", surface=0.0)["surface_band"] is None
    wide = M.price_trend(LAT, LNG, property_type="apartment", surface=200.0, surface_band=0.7)
    assert wide["surface_band"] == [60.0, 340.0]
    # To the tenth of a m², and from the first m² up.
    assert M.price_trend(LAT, LNG, property_type="apartment",
                         surface=78.33)["surface_band"] == [47.0, 109.7]
    assert M.price_trend(LAT, LNG, property_type="apartment", surface=1.0) is None


def test_a_parking_has_no_band_and_a_lower_floor(dvf):
    for year, value in ((2021, 10_000.0), (2022, 11_000.0), (2023, 12_000.0)):
        dvf.add(year, value, type_local="Dépendance", n=5)
    found = M.price_trend(LAT, LNG, property_type="parking", surface=12.0)
    assert found["basis"] == "unit" and found["unit"] == "€"
    assert found["min_sales"] == 5 and found["surface_band"] is None
    assert found["change_pct"] == 20.0


def test_building_plots_answer_before_bare_land_even_from_further(dvf):
    for year in (2021, 2022, 2023):
        dvf.add(year, 4.0, terrain=600.0, n=10)
        dvf.add(year, 120.0 + year - 2021, terrain=600.0, nature="Vente terrain à bâtir",
                n=5, north_m=1500)
    found = M.price_trend(LAT, LNG, property_type="land", surface=600.0)
    assert found["scope"] == "terrain à bâtir" and found["radius_m"] == 2000
    assert found["unit"] == "€/m² de terrain"
    assert [(y["n"], y["median"]) for y in found["years"]] == [(5, 120.0), (5, 121.0), (5, 122.0)]


def test_bare_land_answers_when_building_plots_are_too_few(dvf):
    for year in (2021, 2022, 2023):
        dvf.add(year, 4.0, terrain=600.0, n=5)
        dvf.add(year, 120.0, terrain=600.0, nature="Vente terrain à bâtir", n=1)
    found = M.price_trend(LAT, LNG, property_type="land", surface=600.0)
    assert found["scope"] == "terrain nu, tous usages" and found["radius_m"] == 1000
    assert [(y["n"], y["median"]) for y in found["years"]] == [(6, 4.0)] * 3


# ------------------------------------------------------- the page's wiring

def test_the_listing_s_own_value_follows_the_basis(monkeypatch):
    seen = {}

    def price_trend(lat, lng, **kw):
        seen.update(kw, lat=lat, lng=lng)
        return {"basis": seen["basis"], "years": []}

    monkeypatch.setattr(M, "price_trend", price_trend)
    row = {"lat": 1.0, "lng": 2.0, "property_type": "house", "price": 200_000.0, "surface": 3.0}
    seen["basis"] = "built"
    assert data.neighbourhood_trend(row) == {
        "basis": "built", "years": [], "property_type": "house", "listing_value": 66666.67}
    assert seen == {"basis": "built", "lat": 1.0, "lng": 2.0, "property_type": "house",
                    "surface": 3.0}
    seen["basis"] = "land"
    assert data.neighbourhood_trend({**row, "surface": None})["listing_value"] is None
    assert data.neighbourhood_trend({**row, "price": None})["listing_value"] is None
    seen["basis"] = "unit"
    assert data.neighbourhood_trend({**row, "surface": None})["listing_value"] == 200_000.0
    assert data.neighbourhood_trend({**row, "price": None})["listing_value"] is None


def test_no_trend_no_block(monkeypatch):
    monkeypatch.setattr(M, "price_trend", lambda *a, **kw: None)
    assert data.neighbourhood_trend({"lat": 1.0, "lng": 2.0, "price": 1.0}) is None


def _older_sales(world_dir) -> None:
    """Three more years of flats at the world's block, cheaper the older."""
    con = duckdb.connect(str(world_dir / "dvf.duckdb"))
    for year, ppsqm in ((2021, 1700.0), (2022, 1800.0), (2023, 1900.0)):
        for k in range(8):
            con.execute(
                """INSERT INTO dvf (date_mutation, year, nature_mutation, valeur_fonciere,
                                    code_commune, nom_commune, adresse_nom_voie, adresse_numero,
                                    type_local, surface_reelle_bati, longitude, latitude,
                                    price_per_sqm)
                   VALUES (?, ?, 'Vente', ?, '54395', 'Nancy', 'RUE ANCIENNE', ?, 'Appartement',
                           65.0, ?, ?, ?)""",
                [f"{year}-03-01", year, ppsqm * 65.0, f"{year}-{k}", WORLD_LNG + 0.005,
                 WORLD_LAT + 0.005, ppsqm],
            )
    con.close()


def test_a_sale_ad_carries_its_trend_a_rental_and_a_car_do_not(world, cars_on):  # noqa: F811
    _older_sales(world)
    trend = data.listing("bargain")["trend"]
    assert trend["property_type"] == "apartment"
    assert trend["listing_value"] == 1000.0
    assert (trend["from_year"], trend["to_year"]) == (2021, 2024)
    assert [y["median"] for y in trend["years"][:3]] == [1700.0, 1800.0, 1900.0]
    rental = data.listing("rent-0")
    assert rental["sales"] and rental["rents"]["nearby"] and "trend" not in rental
    assert "trend" not in data.listing("c3-0")


def test_a_sale_ad_without_enough_years_has_no_trend(world):  # noqa: F811
    assert "trend" not in data.listing("bargain")
