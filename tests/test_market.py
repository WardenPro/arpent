"""Offline tests for the local-market query.

The SQL is exercised for real against an in-memory DuckDB holding a synthetic
`dvf` table — duckdb is already a dependency and needs no network, so the
multi-lot dedup, the sanity band and the k-nearest ranking are all covered
rather than mocked away.
"""
from __future__ import annotations

import math
import random

import duckdb
import pytest

from arpent import market as M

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

    import arpent.opendata as od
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


def test_tied_distances_keep_the_latest_sales_even_in_a_batch(dvf):
    a = cand()
    for day in range(1, 25):
        dvf.add(lat=a.lat, lng=a.lng, ppsqm=2000 + day, date=f"2025-01-{day:02d}")
    for batch in ([a], [cand("b", lat=a.lat + 0.001), a]):
        lm = M.local_markets_sync(batch, property_type="apartment", k=12)["a"]
        assert sorted(lm.sample) == list(range(2013, 2025))
        assert lm.median_ppsqm == 2018.5


# ------------------------------------------------------------------ geometry

def test_bbox_grows_with_radius():
    small, _ = M.bbox_degrees(48.69, 500)
    big, _ = M.bbox_degrees(48.69, 5000)
    assert big == pytest.approx(small * 10)


def test_longitude_box_is_wider_than_latitude_in_france():
    """A degree of longitude is shorter at 48°N, so the box must span more."""
    dlat, dlng = M.bbox_degrees(48.69, 1000)
    assert dlng > dlat


def test_bbox_does_not_explode_at_the_pole():
    _, dlng = M.bbox_degrees(90.0, 1000)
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


def test_selecting_a_single_market_preserves_the_full_batch_search_box(dvf):
    north = cand("north", lat=51)
    south = cand("south", lat=43)
    for c in (north, south):
        for p in range(2000, 2010):
            dvf.add(lat=c.lat, lng=c.lng, ppsqm=p)
    # Inside the box for the mean latitude (47°), outside a box computed from 43° alone.
    dvf.add(lat=south.lat, lng=south.lng + 0.038, ppsqm=2400)
    batch = [north, south]
    all_markets = M.local_markets_sync(batch, property_type="apartment")
    selected = M.local_markets_sync(batch, property_type="apartment", only_keys={"south"})
    assert set(selected) == {"south"}
    assert selected["south"].n == all_markets["south"].n == 11
    assert sorted(selected["south"].sample) == sorted(all_markets["south"].sample)
    assert M.local_markets_sync(batch, property_type="apartment", only_keys=set()) == {}


def test_the_sales_looked_at_first_never_reach_beyond_the_search_box(dvf):
    """The box is as wide as at the batch's mean latitude: further north it is
    narrower than the radius, and a sale it leaves out must not come back through
    the sales looked at first."""
    # The other one, further east, keeps the sale inside the box of the whole batch.
    north, south = cand("north", lat=51), cand("south", lat=43, lng=6.2)
    for _ in range(11):
        dvf.add(lat=north.lat, lng=north.lng, ppsqm=2000)
    # 480 m east: within the 500 m radius, beyond north's own box (461 m wide at 51°).
    east = 480 / (M.M_PER_DEG_LAT * math.cos(math.radians(north.lat)))
    dvf.add(lat=north.lat, lng=north.lng + east, ppsqm=3000)

    res = M.local_markets_sync([north, south], property_type="apartment", k=12, radius_m=500)

    assert res["north"].n == 11
    assert res["north"].sample == [2000.0] * 11


@pytest.mark.parametrize("basis", [M.BUILT, M.UNIT, M.LAND])
def test_second_ranking_is_reserved_for_building_plots(basis):
    sql = M._query([cand()], basis=basis, type_local=None, k=12).lower()
    assert sql.count("row_number()") == (2 if basis == M.LAND else 1)
    assert "where rn <= 12" in sql
    if basis == M.LAND:
        assert "or (flagged and rn_flag <= 12)" in sql
        assert sql.count("filter (where rn <= 12)") == 7
        assert sql.count("filter (where flagged and rn_flag <= 12)") == 7
    else:
        assert "rn_flag" not in sql and "filter (where" not in sql


def test_nearest_sales_win_when_k_is_reached(dvf):
    """k-nearest, not "everything in the box": the close cluster decides."""
    for _ in range(12):
        dvf.add(lat=48.6921, lng=6.1844, ppsqm=2000)
    for _ in range(200):
        dvf.add(lat=48.6921 + 20 * D500_LAT, lng=6.1844, ppsqm=8000)
    res = M.local_markets_sync([cand()], property_type="apartment", k=12)
    assert res["a"].median_ppsqm == pytest.approx(2000)


@pytest.mark.parametrize("plots, expected", [(4, 3.0), (5, 120.0), (7, 120.0)])
def test_building_plots_have_their_own_nearest_five_even_beyond_the_fields(dvf, plots, expected):
    c = cand(surface=700)
    for i in range(5 + plots):
        price = 3 if i < 5 else 120
        dvf.add(lat=c.lat + i * 0.0001, lng=c.lng, type_local=None, surface=None,
                ppsqm=None, price=price * c.surface)
    dvf.execute("ALTER TABLE dvf ADD COLUMN surface_terrain DOUBLE DEFAULT 700")
    dvf.execute("UPDATE dvf SET nature_mutation = 'Vente terrain à bâtir' WHERE valeur_fonciere > 2100")
    lm = M.local_markets_sync([c], property_type="land", k=5)[c.key]
    assert lm.sample == [expected] * 5
    assert lm.surfaces == [700] * 5
    assert lm.scope == ("terrain à bâtir" if plots >= 5 else "terrain nu, tous usages")


def test_nearest_sixty_use_the_full_coordinates_and_surface(dvf):
    c = cand(lat=48.692123456789, lng=6.184498765432, surface=65.432198765)
    upper = M.surface_bounds(c.surface)[1]
    for i in range(1, 62):
        dvf.add(lat=c.lat + i * 0.00001, lng=c.lng, ppsqm=2000 + i, surface=upper - 1e-8)
    # Even a sale at the exact address must stay outside the surface band.
    dvf.add(lat=c.lat, lng=c.lng, ppsqm=9000, surface=upper + 1e-8)
    lm = M.local_markets_sync([c], property_type="apartment")[c.key]
    assert sorted(lm.sample) == list(range(2001, 2061))
    assert lm.radius_m == pytest.approx(60 * 0.00001 * M.M_PER_DEG_LAT, abs=1e-7)


def _nearest_by_hand(sales, candidates, *, basis, k):
    """What the query must answer, read sale by sale: the k nearest comparables of
    each candidate in its search box, and for land the k nearest building plots."""
    lat = sum(c.lat for c in candidates) / len(candidates)
    dlat, dlng = M.bbox_degrees(lat, M.DEFAULT_MAX_RADIUS_M)
    out = {}
    for c in candidates:
        found = []
        for s in sales:
            if abs(s["lat"] - c.lat) > dlat or abs(s["lng"] - c.lng) > dlng:
                continue
            if basis != M.UNIT and not c.surface * 0.6 <= s["dim"] <= c.surface * 1.4:
                continue
            metres = math.hypot((s["lat"] - c.lat) * M.M_PER_DEG_LAT,
                                (s["lng"] - c.lng) * M.M_PER_DEG_LAT * math.cos(math.radians(c.lat)))
            found.append((metres, -s["day"], s["lat"], s["lng"], s["dim"] or 0, s["value"], s["plot"]))
        found.sort()
        cohort = found[:k]
        plots = [f for f in found if f[-1]][:k]
        if basis == M.LAND and len(plots) >= M.MIN_SALES_BY_BASIS[M.LAND]:
            cohort = plots
        if len(cohort) >= M.MIN_SALES_BY_BASIS[basis]:
            out[c.key] = (len(cohort), sorted(f[5] for f in cohort), round(max(f[0] for f in cohort), 3))
    return out


@pytest.mark.parametrize("basis, property_type", [
    (M.BUILT, "apartment"), (M.LAND, "land"), (M.UNIT, "parking"),
])
@pytest.mark.parametrize("k", [12, 30])
def test_the_nearest_sales_are_the_same_in_town_and_in_the_country(dvf, basis, property_type, k):
    """The query looks close by first and searches the whole box only for a candidate
    that found too few there: neither way may change which sales are kept."""
    dvf.execute("ALTER TABLE dvf ADD COLUMN surface_terrain DOUBLE")
    rng = random.Random(k)
    sales = []

    def sell(lat, lng, plot):
        day = rng.randint(1, 3)  # few days: many ties on the date
        surface = rng.choice([50.0, 65.0, 80.0, 200.0])
        value = float(rng.randrange(2_000, 2_400))
        type_local = {M.BUILT: "Appartement", M.UNIT: "Dépendance", M.LAND: None}[basis]
        dvf.execute(
            "INSERT INTO dvf VALUES (?,2025,?,?,'54395','Nancy','Rue Test',?,?,?,?,?,?,?)",
            [f"2025-01-0{day}", "Vente terrain à bâtir" if plot else "Vente",
             value * surface if basis != M.UNIT else value, str(len(sales)), type_local,
             surface if basis == M.BUILT else None, lng, lat,
             value if basis == M.BUILT else None, surface if basis == M.LAND else None])
        sales.append({"day": day, "lat": lat, "lng": lng, "plot": plot,
                      "dim": surface if basis != M.UNIT else None, "value": value})

    # A dense town, then a few sales spread over 20 km; rare building plots.
    for _ in range(400):
        sell(48.69 + rng.gauss(0, 0.004), 6.18 + rng.gauss(0, 0.006), rng.random() < 0.05)
    for _ in range(250):
        sell(48.69 + rng.uniform(-0.09, 0.09), 6.18 + rng.uniform(-0.13, 0.13), rng.random() < 0.2)
    candidates = [cand(f"town{i}", lat=48.69 + rng.gauss(0, 0.004), lng=6.18 + rng.gauss(0, 0.006))
                  for i in range(15)]
    candidates += [cand(f"country{i}", lat=48.69 + rng.uniform(-0.08, 0.08),
                        lng=6.18 + rng.uniform(-0.12, 0.12)) for i in range(15)]

    got = M.local_markets_sync(candidates, property_type=property_type, k=k)

    expected = _nearest_by_hand(sales, candidates, basis=basis, k=k)
    assert {key.rstrip("0123456789") for key in expected} == {"town", "country"}
    values = {key: (lm.n, sorted(lm.sample), round(lm.radius_m, 3)) for key, lm in got.items()}
    if basis == M.LAND:  # a plot is priced per m² of terrain
        assert values.keys() == expected.keys()
        for key, (n, sample, radius) in values.items():
            assert (n, radius) == (expected[key][0], expected[key][2])
            assert sample == pytest.approx(expected[key][1])
    else:
        assert values == expected


def test_a_sale_just_within_the_first_radius_is_not_lost_to_the_grid(dvf):
    """The sales looked at first come through a grid: one a step narrower than the
    radius would miss a sale two cells away."""
    narrow = M.GRID_M / 1.001 / M.M_PER_DEG_LAT
    # 20 cm under the top of a cell of that narrow grid.
    lat = (math.floor(48.69 / narrow) + 1) * narrow - 0.2 / M.M_PER_DEG_LAT
    for _ in range(8):
        dvf.add(lat=lat - 499.95 / M.M_PER_DEG_LAT, lng=6.1844, ppsqm=2000)
    dvf.add(lat=lat + 499.9 / M.M_PER_DEG_LAT, lng=6.1844, ppsqm=3000)

    res = M.local_markets_sync([cand(lat=lat)], property_type="apartment", k=8)

    assert sorted(res["a"].sample) == [2000.0] * 7 + [3000.0]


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

    monkeypatch.setattr("arpent.opendata._open_duckdb", boom)
    assert await M.local_markets([cand()], property_type="apartment") == {}


def test_the_detector_and_the_dossier_share_one_surface_band():
    import inspect

    from arpent.detect import immo

    default = inspect.signature(M.local_markets_sync).parameters["surface_band"].default
    assert default == M.DEFAULT_SURFACE_BAND == 0.4
    assert immo.SURFACE_BAND == (0.6, 1.4)


def test_commune_and_cache_keep_the_same_surface_endpoints():
    from arpent.detect import immo
    from arpent.opendata import DVFSale

    surfaces = [59, 60, 140, 141]
    sales = [DVFSale(surface_reelle_bati=s, price_per_sqm=2000) for s in surfaces]
    ads = [{"id": str(s), "surface": s, "price": 2000 * s, "last_seen_at": 1}
           for s in surfaces]
    commune = immo._commune_cohort(sales, surface=100, property_type="apartment", k=10)
    cache = immo._cache_cohort(ads, surface=100, self_id="other", k=10)
    assert commune.surfaces == cache.surfaces == [60, 140]
    assert commune.values == cache.values == [2000, 2000]


# ------------------------------------------------- zone_prices, surface band

LAT, LNG = 48.6921, 6.1844


def test_zone_prices_bounds_built_sales_to_the_asked_surface(dvf):
    """A studio's €/m² is not a family flat's. Asked about 120 m², the answer
    prices only the sales between 72 and 168 m²."""
    for _ in range(12):
        dvf.add(lat=LAT, lng=LNG, ppsqm=4000, surface=40)      # studios
    for _ in range(12):
        dvf.add(lat=LAT, lng=LNG, ppsqm=2000, surface=120)     # family flats
    free = M.zone_prices(LAT, LNG, property_type="apartment", radius_m=500)
    bound = M.zone_prices(LAT, LNG, property_type="apartment", radius_m=500,
                          surface=120)

    assert free["median"] == pytest.approx(3000)               # both sizes mixed
    assert bound["median"] == pytest.approx(2000)
    assert bound["median_surface"] == pytest.approx(120)
    assert bound["n_sales"] == 12 and bound["n_sales_unbanded"] == 24
    assert bound["surface_filtered"] is True
    assert bound["surface_target"] == 120.0
    assert bound["surface_band"] == [72.0, 168.0]


def test_a_thin_band_gives_way_to_all_sizes_and_says_so(dvf):
    for _ in range(12):
        dvf.add(lat=LAT, lng=LNG, ppsqm=4000, surface=40)
    for _ in range(3):                                         # too few at 120 m²
        dvf.add(lat=LAT, lng=LNG, ppsqm=2000, surface=120)
    z = M.zone_prices(LAT, LNG, property_type="apartment", radius_m=500, surface=120)

    assert z["surface_filtered"] is False and z["surface_band"] is None
    assert z["n_sales"] == z["n_sales_unbanded"] == 15
    assert z["median"] == pytest.approx(4000)                  # all sizes
    assert z["surface_target"] == 120.0                        # what was asked


def test_without_a_surface_nothing_is_bounded(dvf):
    for _ in range(12):
        dvf.add(lat=LAT, lng=LNG, ppsqm=4000, surface=40)
    for _ in range(12):
        dvf.add(lat=LAT, lng=LNG, ppsqm=2000, surface=120)
    plain = M.zone_prices(LAT, LNG, property_type="apartment", radius_m=500)

    assert plain == M.zone_prices(LAT, LNG, property_type="apartment",
                                  radius_m=500, surface=None)
    assert plain == M.zone_prices(LAT, LNG, property_type="apartment",
                                  radius_m=500, surface=0)
    assert plain["surface_filtered"] is False and plain["surface_target"] is None
    assert plain["n_sales"] == plain["n_sales_unbanded"] == 24


def test_a_parking_is_priced_whole_whatever_surface_is_asked(dvf):
    for price in (14_000, 14_500, 15_000, 15_500, 16_000, 16_500):
        dvf.add(lat=LAT, lng=LNG, ppsqm=None, price=price,
                type_local="Dépendance", surface=None)
    z = M.zone_prices(LAT, LNG, property_type="parking", radius_m=500, surface=12)

    assert z["basis"] == "unit" and z["usable"]
    assert z["surface_target"] is None and z["surface_filtered"] is False
    assert z["n_sales"] == z["n_sales_unbanded"] == 6
    assert z["median"] == pytest.approx(15_250)


@pytest.mark.parametrize("r, banded, expected", [
    # Building plots inside the band are enough: they answer, banded.
    ({"n": 40, "n_fb": 6, "n_f": 9, "n_b": 30}, True, ("_fb", "terrain à bâtir", True)),
    # Too few of them in the band: the unbanded plots answer, not the fields.
    ({"n": 40, "n_fb": 2, "n_f": 9, "n_b": 30}, True, ("_f", "terrain à bâtir", False)),
    # No building plot to speak of: the fields inside the band, if there are enough.
    ({"n": 40, "n_fb": 0, "n_f": 1, "n_b": 12}, True, ("_b", "terrain nu, tous usages", True)),
    # Too few of everything: the widest cohort, unbanded, whatever its size.
    ({"n": 3, "n_fb": 0, "n_f": 0, "n_b": 1}, True, ("", "terrain nu, tous usages", False)),
    # Without a surface the band is not a candidate at all.
    ({"n": 40, "n_fb": 6, "n_f": 9, "n_b": 30}, False, ("_f", "terrain à bâtir", False)),
])
def test_land_keeps_the_building_plot_split_ahead_of_the_surface(r, banded, expected):
    assert M._choose_cohort(r, M.LAND, banded) == expected


def test_built_falls_back_to_all_sizes_below_the_sale_floor():
    assert M._choose_cohort({"n": 40, "n_b": 9}, M.BUILT, True) == ("_b", None, True)
    assert M._choose_cohort({"n": 40, "n_b": 7}, M.BUILT, True) == ("", None, False)
